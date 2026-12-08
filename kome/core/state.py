"""State management — tracks active rice, transaction baseline, and symlinks."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from kome.config import STATE_FILE


@dataclass
class SymlinkRecord:
    """A single symlink created by KOME."""

    link: str    # Where the symlink lives (e.g. ~/.config/i3)
    target: str  # What the symlink points to (inside the rice)


@dataclass
class BackupRecord:
    """Tracks the pre-rice state of a destination path managed by KOME."""

    original: str          # Original path in ~/.config/ or mapping target
    backup: str = ""       # Path in BaselineStore (or legacy .bak path)
    existed: bool = True   # Whether original existed before applying the rice
    kind: str = "baseline" # "baseline", "legacy_bak", or "none"


@dataclass
class GuardedRecord:
    """Snapshot of a non-symlinked DE path guarded against runtime mutations."""

    original: str
    snapshot: str = ""
    existed: bool = True
    is_dir: bool = False
    fingerprint: str = ""


@dataclass
class KomeState:
    """Full application state, serialised directly to/from JSON."""

    active_rice: str | None = None
    applied_at: str | None = None
    tx_id: str | None = None
    symlinks: list[SymlinkRecord] = field(default_factory=list)
    backup_files: list[BackupRecord] = field(default_factory=list)
    excluded_entries: list[str] = field(default_factory=list)
    guarded_files: list[GuardedRecord] = field(default_factory=list)


class StateManager:
    """Reads/writes state.json with atomic writes (tmp + rename)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or STATE_FILE

    def load(self) -> KomeState:
        """Load state from disk. Returns fresh state if file is missing."""
        if not self.path.is_file():
            return KomeState()

        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return KomeState()

        allowed_backup_keys = {"original", "backup", "existed", "kind"}
        backups = [
            BackupRecord(**{k: v for k, v in b.items() if k in allowed_backup_keys})
            for b in raw.get("backup_files", [])
        ]

        allowed_guarded_keys = {"original", "snapshot", "existed", "is_dir", "fingerprint"}
        guarded = [
            GuardedRecord(**{k: v for k, v in g.items() if k in allowed_guarded_keys})
            for g in raw.get("guarded_files", [])
        ]

        return KomeState(
            active_rice=raw.get("active_rice"),
            applied_at=raw.get("applied_at"),
            tx_id=raw.get("tx_id"),
            symlinks=[SymlinkRecord(**s) for s in raw.get("symlinks", [])],
            backup_files=backups,
            excluded_entries=list(raw.get("excluded_entries", [])),
            guarded_files=guarded,
        )

    def save(self, state: KomeState) -> None:
        """Write state atomically (write to .tmp, then rename)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)

        tmp_path = self.path.with_suffix(".tmp")
        data = json.dumps(asdict(state), indent=2, ensure_ascii=False)
        tmp_path.write_text(data + "\n", encoding="utf-8")
        tmp_path.replace(self.path)

    def get_active_rice(self) -> str | None:
        return self.load().active_rice

    def get_symlinks(self) -> list[SymlinkRecord]:
        return self.load().symlinks

    def register_apply(
        self,
        rice_name: str,
        symlinks: list[SymlinkRecord],
        backups: list[BackupRecord],
        *,
        tx_id: str | None = None,
        excluded_entries: list[str] | None = None,
        guarded_files: list[GuardedRecord] | None = None,
    ) -> None:
        """Record a new rice application."""
        state = self.load()
        state.active_rice = rice_name
        state.applied_at = datetime.now(timezone.utc).isoformat()
        state.tx_id = tx_id
        state.symlinks = symlinks
        state.backup_files = backups
        state.excluded_entries = list(excluded_entries or [])
        state.guarded_files = list(guarded_files or [])
        self.save(state)

    def clear(self) -> None:
        """Reset state to empty."""
        self.save(KomeState())
