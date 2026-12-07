"""Symlink engine — transactional symlink lifecycle with atomic-save rescue."""

from __future__ import annotations

import os
from pathlib import Path

from kome.config import USER_CONFIG_DIR
from kome.core.backup import BaselineStore
from kome.core.rice import Rice
from kome.core.state import BackupRecord, KomeState, SymlinkRecord
from kome.utils import logger


class Symlinker:
    """Manages transactional creation, verification, and safe removal of rice symlinks."""

    def __init__(
        self,
        target_dir: Path | None = None,
        baseline_store: BaselineStore | None = None,
    ) -> None:
        self.target_dir = target_dir or USER_CONFIG_DIR
        if baseline_store is not None:
            self.baseline = baseline_store
        elif target_dir is not None:
            # Keep custom/test target_dir isolated from real ~/.local/share/kome
            root = target_dir.parent / ".kome_data"
            self.baseline = BaselineStore(
                baseline_dir=root / "baseline",
                rescued_dir=root / "rescued",
            )
        else:
            self.baseline = BaselineStore()

        self.last_tx_id: str | None = None

    def unlink_current(self, state: KomeState, *, dry_run: bool = False) -> int:
        """Remove active symlinks, rescue overwritten files, and restore originals."""
        removed = 0

        for record in state.symlinks:
            link_path = Path(record.link)

            if link_path.is_symlink():
                if dry_run:
                    logger.info(f"[dry-run] Would remove symlink: {link_path}")
                else:
                    link_path.unlink()
                    logger.info(f"Removed symlink: {link_path}")
                removed += 1
            elif link_path.exists():
                if dry_run:
                    logger.warning(
                        f"[dry-run] '{link_path}' is a real file (replaced externally, e.g. by KConfig); "
                        "would rescue it before restoring original."
                    )
                else:
                    rescued = self.baseline.rescue_modified_path(
                        link_path, label=state.active_rice or "modified"
                    )
                    logger.warning(
                        f"'{link_path}' was replaced by a real file while '{state.active_rice}' "
                        "was active (likely an atomic save by KDE/Qt or an app)."
                    )
                    logger.info(f"  ↳ Saved modified file safely to: {rescued}")
                removed += 1
            else:
                logger.info(f"Symlink already gone: {link_path}")
                removed += 1

        restored = 0
        for rec in reversed(state.backup_files):
            if not rec.existed or not rec.backup or rec.kind == "none":
                continue
            if dry_run:
                logger.info(f"[dry-run] Would restore original: {rec.original}")
                restored += 1
            else:
                if self.baseline.restore_record(rec):
                    restored += 1

        if restored:
            action = "Would restore" if dry_run else "Restored"
            logger.success(f"{action} {restored} original file(s)/folder(s).")

        if not dry_run:
            self.baseline.cleanup_transaction(state.tx_id)

        return removed

    def create_links(
        self,
        rice: Rice,
        *,
        exclude_config_names: set[str] | None = None,
        tx_id: str | None = None,
        dry_run: bool = False,
    ) -> tuple[list[SymlinkRecord], list[BackupRecord]]:
        """Create symlinks transactionally for a rice, rolling back on failure."""
        excluded = exclude_config_names or set()
        symlinks: list[SymlinkRecord] = []
        backups: list[BackupRecord] = []

        planned: list[tuple[Path, Path]] = []
        for entry in rice.get_config_entries():
            if entry.name in excluded:
                continue
            planned.append((entry.resolve(), self.target_dir / entry.name))

        for mapping in rice.extra_mappings:
            source_abs, target_abs = mapping.resolve(rice.path)
            if not source_abs.exists():
                logger.warning(
                    f"Skipping mapping: source '{mapping.source}' not found."
                )
                continue
            planned.append((source_abs, target_abs))

        if dry_run:
            self.last_tx_id = None
            for target_path, link_path in planned:
                if link_path.exists() and not link_path.is_symlink():
                    logger.info(f"[dry-run] Would back up original: {link_path}")
                    backups.append(
                        BackupRecord(
                            original=str(link_path),
                            backup="<baseline>",
                            existed=True,
                            kind="baseline",
                        )
                    )
                else:
                    backups.append(self.baseline.record_nonexistent(link_path))
                logger.info(f"[dry-run] Would link: {link_path} → {target_path}")
                symlinks.append(SymlinkRecord(link=str(link_path), target=str(target_path)))
            return symlinks, backups

        if not planned:
            self.last_tx_id = None
            return symlinks, backups

        active_tx = tx_id or self.baseline.begin_transaction(rice.name)
        self.last_tx_id = active_tx

        created_links: list[Path] = []
        try:
            for idx, (target_path, link_path) in enumerate(planned):
                link_path.parent.mkdir(parents=True, exist_ok=True)
                bak = self._prepare_destination(active_tx, link_path, idx)
                backups.append(bak)

                self._make_symlink(target_path, link_path)
                created_links.append(link_path)
                symlinks.append(
                    SymlinkRecord(link=str(link_path), target=str(target_path))
                )
        except Exception as exc:
            logger.error(
                f"Apply failed while linking ({exc}). Rolling back partial changes…"
            )
            for link in reversed(created_links):
                if link.is_symlink():
                    link.unlink()
            for rec in reversed(backups):
                if rec.existed and rec.backup:
                    self.baseline.restore_record(rec)
            self.baseline.cleanup_transaction(active_tx)
            self.last_tx_id = None
            raise

        return symlinks, backups

    def verify_links(self, state: KomeState) -> tuple[list[str], list[str]]:
        """Verify symlink integrity. Returns (valid, broken) path lists."""
        valid: list[str] = []
        broken: list[str] = []

        for record in state.symlinks:
            link_path = Path(record.link)

            if not link_path.exists() and not link_path.is_symlink():
                broken.append(record.link)
            elif link_path.is_symlink():
                real_target = link_path.resolve()
                expected_target = Path(record.target).resolve()
                if real_target == expected_target:
                    valid.append(record.link)
                else:
                    broken.append(record.link)
            else:
                broken.append(record.link)

        return valid, broken

    def _prepare_destination(
        self, tx_id: str, dest: Path, index: int
    ) -> BackupRecord:
        """Remove stale symlinks or move real originals safely to BaselineStore."""
        if dest.is_symlink():
            dest.unlink()
            logger.info(f"Removed old symlink: {dest}")
            return self.baseline.record_nonexistent(dest)

        if dest.exists():
            return self.baseline.capture(tx_id, dest, index)

        return self.baseline.record_nonexistent(dest)

    @staticmethod
    def _make_symlink(target: Path, link: Path) -> None:
        """Create a symlink at link pointing to target."""
        link.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(str(target), str(link))
        logger.success(f"Linked: {link} → {target}")
