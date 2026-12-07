"""KOME Rice Manager — main orchestrator tying all subsystems together."""

from __future__ import annotations

import os
import shutil
import tarfile
import zipfile
from pathlib import Path

from kome.config import (
    BACKUPS_DIR,
    BASELINE_DIR,
    RESCUED_DIR,
    RICES_DIR,
    TILING_WMS,
    USER_CONFIG_DIR,
    ensure_dirs,
)
from kome.core.backup import BaselineStore, SnapshotManager
from kome.core.rice import Rice
from kome.core.state import StateManager
from kome.core.symlinker import Symlinker
from kome.utils import logger
from kome.utils.process import is_process_running, run_reload_script

_PLASMA_PROCESSES: frozenset[str] = frozenset({"plasmashell", "kwin_wayland", "kwin_x11"})


class RiceManager:
    """High-level orchestrator — each public method maps to a CLI command."""

    def __init__(
        self,
        *,
        rices_dir: Path | None = None,
        config_dir: Path | None = None,
        state_file: Path | None = None,
        baseline_dir: Path | None = None,
        rescued_dir: Path | None = None,
        backups_dir: Path | None = None,
    ) -> None:
        if all(
            p is None
            for p in (rices_dir, config_dir, state_file, baseline_dir, rescued_dir, backups_dir)
        ):
            ensure_dirs()

        self.rices_dir = rices_dir or RICES_DIR
        self.config_dir = config_dir or USER_CONFIG_DIR
        self.state_mgr = StateManager(state_file)
        self.baseline_store = BaselineStore(
            baseline_dir=baseline_dir or BASELINE_DIR,
            rescued_dir=rescued_dir or RESCUED_DIR,
        )
        self.symlinker = Symlinker(
            target_dir=self.config_dir,
            baseline_store=self.baseline_store,
        )
        self.snapshot_mgr = SnapshotManager(
            config_dir=self.config_dir,
            backups_dir=backups_dir or BACKUPS_DIR,
        )

    def list_rices(self) -> list[Rice]:
        """Return all valid rices in the rices directory."""
        rices: list[Rice] = []

        if not self.rices_dir.is_dir():
            return rices

        for entry in sorted(self.rices_dir.iterdir()):
            if not entry.is_dir():
                continue
            try:
                rices.append(Rice.from_directory(entry))
            except ValueError as exc:
                logger.warning(f"Skipping '{entry.name}': {exc}")

        return rices

    def apply(
        self,
        name: str,
        *,
        force: bool = False,
        no_reload: bool = False,
        include_shared: bool = False,
        dry_run: bool = False,
    ) -> bool:
        """Apply a rice: deps check → DE isolation → unlink old → baseline & symlink → reload."""
        rice_path = self.rices_dir / name
        if not rice_path.is_dir():
            logger.error(f"Stopping apply: rice '{name}' not found in {self.rices_dir}.")
            available = [r.name for r in self.list_rices()]
            if available:
                logger.info(f"Available rices: {', '.join(available)}")
            else:
                logger.info("No rices installed yet. Add one with `kome add <path>`.")
            return False

        try:
            rice = Rice.from_directory(rice_path)
        except ValueError as exc:
            logger.error(f"Stopping apply: invalid rice '{name}': {exc}")
            logger.info(
                "A rice must contain a '.config/' directory (mirroring ~/.config/) "
                "or a 'mapping.json' file."
            )
            return False

        for w in rice.validate():
            logger.warning(w)

        state = self.state_mgr.load()

        if state.active_rice == name and not force and not dry_run:
            logger.info(
                f"Rice '{name}' is already active. Use --force to reapply."
            )
            return True

        # 1. Dependency checks (explicit deps.txt + implicit startup commands)
        issues = rice.get_dependency_issues(user_config_dir=self.config_dir)
        if issues:
            if not force:
                logger.error(
                    f"Stopping apply: rice '{name}' requires {len(issues)} "
                    "missing dependency/component(s):"
                )
                for issue in issues:
                    logger.error(f"  • {issue.binary}  (required by {issue.source})")
                    logger.info(f"      ↳ Fix: {issue.hint}")
                logger.info("How to proceed:")
                logger.info(
                    f"  1. Install/configure the missing items above and re-run `kome apply {name}`."
                )
                logger.info(
                    f"  2. Or run `kome apply {name} --force` to apply symlinks anyway."
                )
                return False
            else:
                missing_names = ", ".join(i.binary for i in issues)
                logger.warning(
                    f"Bypassing {len(issues)} missing dependency check(s) due to --force: "
                    f"{missing_names}"
                )
        elif rice.has_deps:
            logger.success("All dependencies satisfied.")

        # 2. DE / KDE Plasma shared configuration protection
        excluded_entries: set[str] = set()
        target_wms = rice.detect_target_wms()
        has_plasma, plasma_reason = _is_plasma_environment(self.config_dir)
        shared_conflicts = rice.get_shared_de_entries()

        if target_wms and has_plasma and shared_conflicts:
            wm_label = ", ".join(sorted(target_wms))
            if not include_shared:
                excluded_entries = set(shared_conflicts)
                logger.warning(
                    f"Protection active: rice '{name}' targets {wm_label}, "
                    f"and {plasma_reason}."
                )
                logger.warning(
                    f"Skipping {len(shared_conflicts)} shared DE/KDE entry(ies) "
                    "to protect your Plasma desktop, apps, and portals:"
                )
                for item in shared_conflicts:
                    logger.info(f"  • {item} (protected)")
                logger.info(
                    f"To link these shared files anyway, re-run with: "
                    f"`kome apply {name} --include-shared`"
                    + (" --force" if state.active_rice == name else "")
                )
            else:
                logger.warning(
                    f"Including {len(shared_conflicts)} shared DE/KDE entry(ies) "
                    f"(--include-shared): {', '.join(shared_conflicts)}"
                )
                logger.info(
                    "Your originals will be saved in BaselineStore and restored on `kome restore`."
                )

        remaining_entries = [
            e for e in rice.get_config_entries() if e.name not in excluded_entries
        ]
        if not remaining_entries and not rice.extra_mappings:
            logger.error(
                f"Stopping apply: after protecting shared DE configs, rice '{name}' "
                "has no remaining entries to link."
            )
            logger.info(
                f"Re-run with `kome apply {name} --include-shared` if you intentionally want "
                "to apply those shared configs."
            )
            return False

        # 3. Revert active rice back to clean user baseline before applying new rice
        if state.active_rice and (state.symlinks or state.backup_files):
            header_title = (
                f"[dry-run] Would revert active rice: {state.active_rice}"
                if dry_run
                else f"Reverting active rice: {state.active_rice}"
            )
            logger.header(header_title)
            self.symlinker.unlink_current(state, dry_run=dry_run)
            if not dry_run:
                self.state_mgr.clear()

        # 4. Create new baseline snapshots + symlinks transactionally
        apply_header = (
            f"[dry-run] Previewing rice: {name}"
            if dry_run
            else f"Applying rice: {name}"
        )
        logger.header(apply_header)

        try:
            symlink_records, backup_records = self.symlinker.create_links(
                rice,
                exclude_config_names=excluded_entries,
                dry_run=dry_run,
            )
        except Exception as exc:
            logger.error(f"Apply aborted cleanly (no changes kept): {exc}")
            return False

        if not symlink_records:
            logger.warning("No symlinks were created — the rice might be empty.")

        if dry_run:
            if not no_reload and rice.has_reload:
                if _check_wm_compatibility(rice.path, self.config_dir):
                    logger.info("[dry-run] Would run reload.sh after applying.")
                else:
                    logger.info("[dry-run] Would skip reload.sh due to WM mismatch.")
            logger.header("Dry-run complete")
            logger.success(
                f"[dry-run] Would apply '{name}' with {len(symlink_records)} symlink(s) "
                f"and {len(excluded_entries)} protected entry(ies). No files were modified."
            )
            return True

        # 5. Persist state
        self.state_mgr.register_apply(
            name,
            symlink_records,
            backup_records,
            tx_id=self.symlinker.last_tx_id,
            excluded_entries=sorted(excluded_entries),
        )

        # 6. Reload
        if not no_reload and rice.has_reload:
            logger.header("Reloading environment")
            if not _check_wm_compatibility(rice.path, self.config_dir):
                logger.warning(
                    "Skipping reload.sh to protect your current desktop session. "
                    "Log out and choose the target session at your login screen."
                )
            else:
                run_reload_script(rice.path)
        elif not rice.has_reload:
            logger.info("No reload.sh — you may need to restart processes manually.")

        # Summary
        backed_up_count = sum(1 for b in backup_records if b.existed)
        logger.header("Done")
        logger.success(
            f"Rice '{name}' applied with {len(symlink_records)} symlink(s)."
        )
        if backed_up_count:
            logger.info(
                f"{backed_up_count} original entry(ies) saved safely in BaselineStore "
                "(unrelated ~/.config/ files were not touched)."
            )
        if excluded_entries:
            logger.info(
                f"{len(excluded_entries)} shared DE/KDE entry(ies) stayed protected."
            )

        return True

    def restore(self, *, dry_run: bool = False) -> bool:
        """Remove active rice symlinks and restore ONLY the managed originals."""
        state = self.state_mgr.load()

        if not state.active_rice and not state.symlinks and not state.backup_files:
            logger.info(
                "Nothing to restore — no rice is currently active. "
                "Your configuration is already in its original state."
            )
            return True

        header = (
            f"[dry-run] Would restore from rice: {state.active_rice or 'unknown'}"
            if dry_run
            else f"Restoring from rice: {state.active_rice or 'unknown'}"
        )
        logger.header(header)

        self.symlinker.unlink_current(state, dry_run=dry_run)

        if dry_run:
            logger.success("[dry-run] Dry-run complete. No files were modified.")
            return True

        self.state_mgr.clear()
        logger.success(
            "Managed rice links removed and originals restored "
            "(all unrelated ~/.config/ files remained untouched)."
        )
        return True

    def status(self) -> dict:
        """Return current status dict for display."""
        state = self.state_mgr.load()

        result: dict = {
            "active_rice": state.active_rice,
            "applied_at": state.applied_at,
            "tx_id": state.tx_id,
            "symlinks_total": len(state.symlinks),
            "valid": [],
            "broken": [],
            "replaced": [],
            "excluded_entries": state.excluded_entries,
            "snapshots_count": len(self.snapshot_mgr.list_snapshots()),
        }

        if state.symlinks:
            valid, broken = self.symlinker.verify_links(state)
            really_broken: list[str] = []
            replaced: list[str] = []
            for path_str in broken:
                p = Path(path_str)
                if p.exists() and not p.is_symlink():
                    replaced.append(path_str)
                else:
                    really_broken.append(path_str)
            result["valid"] = valid
            result["broken"] = really_broken
            result["replaced"] = replaced

        return result

    def create_snapshot(self, label: str | None = None) -> bool:
        """Create an explicit manual .tar.gz snapshot of ~/.config/."""
        logger.header("Manual Snapshot")
        snap = self.snapshot_mgr.create_snapshot(label=label)
        return snap is not None

    def list_snapshots(self) -> list[Path]:
        """Return manual snapshots sorted newest-first."""
        return self.snapshot_mgr.list_snapshots()

    def add(self, source: str) -> bool:
        """Import a rice from a directory, .zip, or .tar.gz."""
        source_path = Path(source).resolve()

        if not source_path.exists():
            logger.error(f"Stopping add: source path not found: {source_path}")
            return False

        if source_path.is_file():
            return self._add_from_archive(source_path)

        if source_path.is_dir():
            return self._add_from_directory(source_path)

        logger.error(f"Stopping add: unsupported source type: {source_path}")
        return False

    def _add_from_directory(self, source: Path) -> bool:
        dest = self.rices_dir / source.name

        if dest.exists():
            logger.error(
                f"Stopping add: a rice named '{source.name}' already exists in {self.rices_dir}."
            )
            logger.info(f"Remove it first with `kome remove {source.name}`.")
            return False

        try:
            Rice.from_directory(source)
        except ValueError as exc:
            logger.error(f"Stopping add: invalid rice structure — {exc}")
            logger.info(
                "How to fix: ensure the folder contains a '.config/' subdirectory "
                "(mirroring ~/.config/) or a 'mapping.json' file."
            )
            return False

        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(str(source), str(dest), symlinks=True)
        logger.success(f"Added rice '{source.name}' → {dest}")
        return True

    def _add_from_archive(self, archive: Path) -> bool:
        name = archive.stem
        if name.endswith(".tar"):
            name = name[:-4]

        dest = self.rices_dir / name

        if dest.exists():
            logger.error(
                f"Stopping add: a rice named '{name}' already exists in {self.rices_dir}."
            )
            logger.info(f"Remove it first with `kome remove {name}`.")
            return False

        logger.info(f"Extracting '{archive.name}'…")
        dest.parent.mkdir(parents=True, exist_ok=True)

        try:
            if archive.suffix == ".zip":
                with zipfile.ZipFile(archive, "r") as zf:
                    zf.extractall(str(dest))
            elif archive.name.endswith((".tar.gz", ".tgz")):
                with tarfile.open(archive, "r:gz") as tf:
                    tf.extractall(str(dest), filter="data")
            elif archive.name.endswith(".tar"):
                with tarfile.open(archive, "r:") as tf:
                    tf.extractall(str(dest), filter="data")
            else:
                logger.error(
                    f"Stopping add: unsupported archive format '{archive.suffix}'. "
                    "Use .zip, .tar.gz, .tgz, or .tar."
                )
                return False
        except (zipfile.BadZipFile, tarfile.TarError, OSError) as exc:
            logger.error(f"Stopping add: extraction failed ({exc}).")
            if dest.exists():
                shutil.rmtree(str(dest))
            return False

        # Flatten single top-level directory from archive
        contents = list(dest.iterdir())
        if len(contents) == 1 and contents[0].is_dir():
            inner = contents[0]
            for child in inner.iterdir():
                child.rename(dest / child.name)
            inner.rmdir()

        try:
            rice = Rice.from_directory(dest)
            logger.success(f"Added rice '{rice.name}' from archive.")
            return True
        except ValueError as exc:
            logger.error(f"Stopping add: extracted archive is not a valid KOME rice — {exc}")
            logger.info(
                "Note: full shell repositories (like Caelestia or Noctalia source zips) "
                "need a '.config/' directory structure (or build/install steps) before importing."
            )
            shutil.rmtree(str(dest))
            return False

    def remove(self, name: str) -> bool:
        """Remove a rice. Blocks if it's currently active."""
        rice_path = self.rices_dir / name

        if not rice_path.is_dir():
            logger.error(f"Stopping remove: rice '{name}' not found in {self.rices_dir}.")
            return False

        state = self.state_mgr.load()
        if state.active_rice == name:
            logger.error(
                f"Stopping remove: cannot delete '{name}' because it is currently active."
            )
            logger.info(
                "Deleting an active rice would leave broken symlinks in ~/.config/."
            )
            logger.info(
                "Run `kome restore` or `kome apply <other-rice>` first, then retry."
            )
            return False

        shutil.rmtree(str(rice_path))
        logger.success(f"Removed rice '{name}'.")
        return True


def _is_plasma_environment(config_dir: Path | None = None) -> tuple[bool, str]:
    """Detect if KDE Plasma is running or configured on this system."""
    if any(is_process_running(p) for p in _PLASMA_PROCESSES):
        return True, "KDE Plasma is currently running"

    current_wm = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    if "kde" in current_wm or "plasma" in current_wm:
        return True, f"XDG_CURRENT_DESKTOP is '{os.environ.get('XDG_CURRENT_DESKTOP')}'"

    cfg = config_dir or USER_CONFIG_DIR
    if (cfg / "plasmashellrc").is_file() or (cfg / "kwinrc").is_file():
        return True, "KDE Plasma configuration exists in ~/.config/"

    return False, ""


def _check_wm_compatibility(rice_path: Path, config_dir: Path | None = None) -> bool:
    """Warn if reload.sh targets a different WM than what is currently running.

    Returns True if it's safe to proceed, False if KOME should skip reload.sh.
    """
    reload_script = rice_path / "reload.sh"
    if not reload_script.is_file():
        return True

    content = reload_script.read_text(encoding="utf-8", errors="ignore").lower()

    matched_tiling = sorted(wm for wm in TILING_WMS if wm in content and wm != "hypr")
    rice_targets_plasma = "plasmashell" in content or "kwin" in content

    plasma_running = any(is_process_running(p) for p in _PLASMA_PROCESSES)
    current_wm = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    in_plasma_session = plasma_running or "kde" in current_wm or "plasma" in current_wm

    if matched_tiling and in_plasma_session:
        logger.warning(
            f"reload.sh targets tiling WM ({', '.join(matched_tiling)}), "
            "but you are currently inside a KDE Plasma session."
        )
        logger.warning(
            "Running reload.sh here could kill desktop components or cause a grey screen."
        )
        return False

    if rice_targets_plasma and not plasma_running:
        logger.warning(
            "reload.sh targets KDE Plasma, but Plasma does not appear to be running."
        )
        return False

    return True
