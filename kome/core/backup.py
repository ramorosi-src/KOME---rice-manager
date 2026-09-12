"""Backup management — tar.gz of ~/.config/ for safe rollback."""

from __future__ import annotations

import tarfile
from datetime import datetime
from pathlib import Path

from kome.config import BACKUPS_DIR, USER_CONFIG_DIR
from kome.utils import logger

# Top-level ~/.config/ entries excluded from backup.
# These contain Electron caches, browser profiles, or files with absolute
# symlinks that cause tarfile's path-safety check to raise on restore,
# which would abort the entire extraction and leave ~/.config/ inconsistent.
_BACKUP_EXCLUDES: frozenset[str] = frozenset({
    "Antigravity IDE",
    "BraveSoftware",
    "discord",
    "zen",
    "GitHub Desktop",
    "spotify",
    "torbrowser",
})


class BackupManager:
    """Creates and restores full backups of ~/.config/."""

    def __init__(
        self,
        config_dir: Path | None = None,
        backups_dir: Path | None = None,
    ) -> None:
        self.config_dir = config_dir or USER_CONFIG_DIR
        self.backups_dir = backups_dir or BACKUPS_DIR

    def create_initial_backup(self) -> str | None:
        """Create a .tar.gz of ~/.config/ if no backup exists yet. Returns path or None."""
        self.backups_dir.mkdir(parents=True, exist_ok=True)

        existing = list(self.backups_dir.glob("config_backup_*.tar.gz"))
        if existing:
            logger.info("Initial backup already exists — skipping.")
            return str(existing[0])

        if not self.config_dir.is_dir():
            logger.warning(f"{self.config_dir} does not exist — nothing to backup.")
            return None

        timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        backup_path = self.backups_dir / f"config_backup_{timestamp}.tar.gz"

        logger.info(f"Creating initial backup of {self.config_dir}…")

        skipped: list[str] = []
        try:
            with tarfile.open(backup_path, "w:gz") as tar:
                for item in self.config_dir.iterdir():
                    if item.is_symlink():
                        continue  # Skip KOME-managed or broken symlinks
                    if item.name in _BACKUP_EXCLUDES:
                        skipped.append(item.name)
                        continue
                    tar.add(
                        str(item),
                        arcname=item.relative_to(self.config_dir.parent),
                    )

            if skipped:
                logger.info(
                    f"Excluded {len(skipped)} dir(s) from backup: {', '.join(skipped)}"
                )

            size_mb = backup_path.stat().st_size / (1024 * 1024)
            logger.success(f"Backup created: {backup_path} ({size_mb:.1f} MB)")
            return str(backup_path)

        except OSError as exc:
            logger.error(f"Failed to create backup: {exc}")
            return None

    def restore_full_backup(self, backup_path: str | None = None) -> bool:
        """Extract the full backup tarball entry-by-entry for resilience.

        Skips individual entries that resolve outside the destination (e.g.
        Electron app symlinks) instead of aborting the entire restore, which
        would leave ~/.config/ in a broken, inconsistent state.
        """
        if backup_path:
            tar_path = Path(backup_path)
        else:
            backups = sorted(self.backups_dir.glob("config_backup_*.tar.gz"))
            if not backups:
                logger.error("No backup found — cannot restore.")
                return False
            tar_path = backups[-1]

        if not tar_path.is_file():
            logger.error(f"Backup file not found: {tar_path}")
            return False

        logger.info(f"Restoring from: {tar_path}")

        extract_dir = self.config_dir.parent
        failed: list[str] = []
        restored = 0

        try:
            with tarfile.open(tar_path, "r:gz") as tar:
                for member in tar.getmembers():
                    # Reject paths that escape the destination directory
                    dest = (extract_dir / member.name).resolve()
                    try:
                        dest.relative_to(extract_dir.resolve())
                    except ValueError:
                        failed.append(member.name)
                        continue

                    try:
                        tar.extract(member, path=str(extract_dir), set_attrs=True)
                    except TypeError:
                        tar.extract(member, path=str(extract_dir))
                    except Exception as exc:
                        failed.append(f"{member.name} ({exc})")
                        continue

                    restored += 1

        except (tarfile.TarError, OSError) as exc:
            logger.error(f"Restore failed: {exc}")
            return False

        logger.success(f"Full backup restored successfully. ({restored} entries)")

        if failed:
            logger.warning(
                f"Skipped {len(failed)} entry(ies) with unsafe paths "
                "(browser/app caches — expected):"
            )
            for name in failed[:10]:
                logger.info(f"  ↳ {name}")
            if len(failed) > 10:
                logger.info(f"  … and {len(failed) - 10} more.")

        return True
