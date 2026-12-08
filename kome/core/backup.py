"""Surgical transactional baseline store & explicit manual snapshots."""

from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
from datetime import datetime
from pathlib import Path

from kome.config import BACKUPS_DIR, BASELINE_DIR, RESCUED_DIR, USER_CONFIG_DIR
from kome.core.state import BackupRecord, GuardedRecord
from kome.utils import logger

# Top-level ~/.config/ entries excluded from manual snapshots (heavy caches/IPC sockets).
_SNAPSHOT_EXCLUDES: frozenset[str] = frozenset({
    "Antigravity IDE",
    "BraveSoftware",
    "chromium",
    "discord",
    "zen",
    "GitHub Desktop",
    "google-chrome",
    "spotify",
    "torbrowser",
    "Code",
    "Slack",
})


def _compute_fingerprint(path: Path) -> str:
    """Compute a deterministic hash for a file, symlink, or directory tree."""
    if not path.exists() and not path.is_symlink():
        return ""

    h = hashlib.sha256()
    if path.is_symlink():
        h.update(b"symlink:")
        h.update(os.readlink(path).encode("utf-8", errors="surrogateescape"))
        return h.hexdigest()

    if path.is_file():
        h.update(b"file:")
        h.update(path.read_bytes())
        return h.hexdigest()

    if path.is_dir():
        h.update(b"dir:")
        for entry in sorted(path.rglob("*")):
            rel = entry.relative_to(path).as_posix().encode("utf-8", errors="surrogateescape")
            h.update(b"\0" + rel + b":")
            if entry.is_symlink():
                h.update(b"L:" + os.readlink(entry).encode("utf-8", errors="surrogateescape"))
            elif entry.is_dir():
                h.update(b"D")
            elif entry.is_file():
                h.update(b"F:" + hashlib.sha256(entry.read_bytes()).digest())
        return h.hexdigest()

    return ""


class BaselineStore:
    """Stores and restores ONLY the exact paths touched or guarded by a rice transaction."""

    def __init__(
        self,
        baseline_dir: Path | None = None,
        rescued_dir: Path | None = None,
    ) -> None:
        self.baseline_dir = baseline_dir or BASELINE_DIR
        self.rescued_dir = rescued_dir or RESCUED_DIR

    def begin_transaction(self, rice_name: str) -> str:
        """Allocate a unique transaction id and directory for pre-rice originals."""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        safe_name = rice_name.replace("/", "_")
        tx_id = f"{timestamp}_{safe_name}"
        (self.baseline_dir / tx_id).mkdir(parents=True, exist_ok=True)
        return tx_id

    def capture(self, tx_id: str, dest: Path, index: int) -> BackupRecord:
        """Move an existing file or directory into the isolated baseline store."""
        tx_dir = self.baseline_dir / tx_id
        tx_dir.mkdir(parents=True, exist_ok=True)

        slot_path = tx_dir / f"{index:03d}_{dest.name}"
        shutil.move(str(dest), str(slot_path))
        logger.warning(f"Backed up original: {dest} → {slot_path}")

        return BackupRecord(
            original=str(dest),
            backup=str(slot_path),
            existed=True,
            kind="baseline",
        )

    @staticmethod
    def record_nonexistent(dest: Path) -> BackupRecord:
        """Record that dest did not exist before applying the rice."""
        return BackupRecord(
            original=str(dest),
            backup="",
            existed=False,
            kind="none",
        )

    def snapshot_guarded(self, tx_id: str, paths: list[Path]) -> list[GuardedRecord]:
        """Copy non-symlinked paths into baseline/guarded/ without moving the originals."""
        guarded_dir = self.baseline_dir / tx_id / "guarded"
        guarded_dir.mkdir(parents=True, exist_ok=True)

        records: list[GuardedRecord] = []
        for idx, path in enumerate(paths):
            if not path.exists() and not path.is_symlink():
                records.append(
                    GuardedRecord(
                        original=str(path),
                        snapshot="",
                        existed=False,
                        is_dir=False,
                        fingerprint="",
                    )
                )
                continue

            if path.is_symlink():
                continue

            fp = _compute_fingerprint(path)
            dest = guarded_dir / f"{idx:03d}_{path.name}"
            is_dir = path.is_dir()
            if is_dir:
                shutil.copytree(str(path), str(dest), symlinks=True)
            else:
                shutil.copy2(str(path), str(dest))

            records.append(
                GuardedRecord(
                    original=str(path),
                    snapshot=str(dest),
                    existed=True,
                    is_dir=is_dir,
                    fingerprint=fp,
                )
            )

        return records

    def restore_guarded(
        self, records: list[GuardedRecord], *, dry_run: bool = False
    ) -> list[Path]:
        """Revert only guarded paths that were modified externally during the session."""
        reverted: list[Path] = []
        guarded_dirs: set[Path] = set()

        for rec in records:
            orig = Path(rec.original)
            if rec.snapshot:
                guarded_dirs.add(Path(rec.snapshot).parent)

            current_fp = _compute_fingerprint(orig)
            if current_fp == rec.fingerprint:
                if not dry_run and rec.snapshot:
                    snap = Path(rec.snapshot)
                    if snap.is_dir() and not snap.is_symlink():
                        shutil.rmtree(str(snap))
                    elif snap.exists() or snap.is_symlink():
                        snap.unlink()
                continue

            if dry_run:
                logger.info(
                    f"[dry-run] Guarded DE config changed externally — would revert: {orig}"
                )
                reverted.append(orig)
                continue

            if not rec.existed:
                if orig.is_dir() and not orig.is_symlink():
                    shutil.rmtree(str(orig))
                elif orig.exists() or orig.is_symlink():
                    orig.unlink()
                logger.info(f"Removed runtime-created DE path: {orig}")
                reverted.append(orig)
                continue

            snap = Path(rec.snapshot)
            if not snap.exists() and not snap.is_symlink():
                logger.warning(f"Guarded snapshot missing, cannot revert: {snap}")
                continue

            if orig.is_dir() and not orig.is_symlink():
                shutil.rmtree(str(orig))
            elif orig.exists() or orig.is_symlink():
                orig.unlink()

            orig.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(snap), str(orig))
            logger.info(f"Reverted external runtime change: {orig}")
            reverted.append(orig)

        if not dry_run:
            for gdir in guarded_dirs:
                if gdir.is_dir() and not any(gdir.iterdir()):
                    gdir.rmdir()

        return reverted

    def rescue_modified_path(self, path: Path, label: str | None = None) -> Path:
        """Move an externally overwritten path to rescued/ so restoration can proceed."""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        safe_label = (label or "external").replace("/", "_")
        dest_dir = self.rescued_dir / f"{timestamp}_{safe_label}"
        dest_dir.mkdir(parents=True, exist_ok=True)

        target = dest_dir / path.name
        counter = 1
        while target.exists() or target.is_symlink():
            target = dest_dir / f"{path.name}.{counter}"
            counter += 1

        shutil.move(str(path), str(target))
        return target

    def restore_record(self, record: BackupRecord) -> bool:
        """Restore a single BackupRecord back to its original path."""
        orig = Path(record.original)

        if not record.existed or not record.backup or record.kind == "none":
            if orig.is_symlink():
                orig.unlink()
            return True

        src = Path(record.backup)
        if not src.exists() and not src.is_symlink():
            logger.warning(f"Baseline entry missing, cannot restore: {src}")
            return False

        if orig.is_symlink():
            orig.unlink()
        elif orig.exists():
            rescued = self.rescue_modified_path(orig, label="conflict")
            logger.warning(
                f"External file blocked restoration at '{orig}' (e.g. atomic save by app/DE). "
                f"Rescued modified file to '{rescued}'."
            )

        orig.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(orig))
        logger.info(f"Restored original: {orig}")
        return True

    def cleanup_transaction(self, tx_id: str | None) -> None:
        """Remove empty guarded/ and transaction directories after restore/rollback."""
        if not tx_id:
            return
        tx_dir = self.baseline_dir / tx_id
        guarded_dir = tx_dir / "guarded"
        if guarded_dir.is_dir() and not any(guarded_dir.iterdir()):
            guarded_dir.rmdir()
        if tx_dir.is_dir() and not any(tx_dir.iterdir()):
            tx_dir.rmdir()


class SnapshotManager:
    """Creates and lists explicit manual .tar.gz snapshots (never auto-extracted on restore)."""

    def __init__(
        self,
        config_dir: Path | None = None,
        backups_dir: Path | None = None,
    ) -> None:
        self.config_dir = config_dir or USER_CONFIG_DIR
        self.backups_dir = backups_dir or BACKUPS_DIR

    def create_snapshot(self, label: str | None = None) -> Path | None:
        """Create an explicit manual .tar.gz snapshot of ~/.config/."""
        self.backups_dir.mkdir(parents=True, exist_ok=True)

        if not self.config_dir.is_dir():
            logger.warning(f"{self.config_dir} does not exist — nothing to snapshot.")
            return None

        timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        suffix = f"_{label.strip().replace(' ', '_')}" if label else ""
        snap_path = self.backups_dir / f"snapshot_{timestamp}{suffix}.tar.gz"

        logger.info(f"Creating manual snapshot of {self.config_dir}…")
        skipped_dirs: list[str] = []
        skipped_special = 0

        config_root = self.config_dir.resolve()

        def _tar_filter(tarinfo: tarfile.TarInfo) -> tarfile.TarInfo | None:
            nonlocal skipped_special
            if not (tarinfo.isreg() or tarinfo.isdir() or tarinfo.issym() or tarinfo.islnk()):
                skipped_special += 1
                return None
            if tarinfo.issym():
                link_target = Path(tarinfo.linkname)
                if link_target.is_absolute():
                    try:
                        link_target.resolve().relative_to(config_root.parent)
                    except ValueError:
                        skipped_special += 1
                        return None
            return tarinfo

        try:
            with tarfile.open(snap_path, "w:gz") as tar:
                for item in sorted(self.config_dir.iterdir()):
                    if item.is_symlink():
                        continue  # Skip KOME-managed or broken symlinks
                    if item.name in _SNAPSHOT_EXCLUDES:
                        skipped_dirs.append(item.name)
                        continue
                    tar.add(
                        str(item),
                        arcname=item.relative_to(self.config_dir.parent),
                        filter=_tar_filter,
                    )

            if skipped_dirs:
                logger.info(
                    f"Excluded {len(skipped_dirs)} cache/app dir(s): {', '.join(skipped_dirs)}"
                )
            if skipped_special:
                logger.info(f"Skipped {skipped_special} socket/external-symlink entry(ies).")

            size_mb = snap_path.stat().st_size / (1024 * 1024)
            logger.success(f"Snapshot created: {snap_path} ({size_mb:.1f} MB)")
            return snap_path

        except OSError as exc:
            logger.error(f"Failed to create snapshot: {exc}")
            if snap_path.exists():
                snap_path.unlink(missing_ok=True)
            return None

    def list_snapshots(self) -> list[Path]:
        """Return all snapshot/archive files sorted newest-first."""
        if not self.backups_dir.is_dir():
            return []
        return sorted(
            self.backups_dir.glob("*.tar.gz"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
