"""Rice data model — represents a single rice directory."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from kome.config import (
    RICE_CONFIG_SUBDIR,
    RICE_DEPS_FILE,
    RICE_MAPPING_FILE,
    RICE_PREVIEW_FILE,
    RICE_RELOAD_SCRIPT,
    SHARED_DE_CONFIGS,
    TILING_WMS,
    USER_CONFIG_DIR,
)
from kome.utils.deps import DependencyIssue, diagnose_dependencies, parse_deps_file


@dataclass
class MappingEntry:
    """A single extra link declared in mapping.json."""

    source: str  # Relative path inside the rice directory
    target: str  # Absolute destination (~ expanded)

    def resolve(self, rice_path: Path) -> tuple[Path, Path]:
        """Return (source_abs, target_abs) with all paths resolved."""
        src = (rice_path / self.source).resolve()
        tgt = Path(self.target).expanduser().resolve()
        return src, tgt


@dataclass
class Rice:
    """Represents a rice stored in the KOME rices directory."""

    name: str
    path: Path
    config_path: Path
    has_reload: bool = False
    has_preview: bool = False
    has_deps: bool = False
    has_mapping: bool = False
    dependencies: list[str] = field(default_factory=list)
    extra_mappings: list[MappingEntry] = field(default_factory=list)

    @classmethod
    def from_directory(cls, path: Path) -> "Rice":
        """Build a Rice from a directory. Raises ValueError if invalid."""
        path = path.resolve()
        if not path.is_dir():
            raise ValueError(f"Not a directory: {path}")

        config_path = path / RICE_CONFIG_SUBDIR
        mapping_path = path / RICE_MAPPING_FILE
        has_mapping = mapping_path.is_file()

        if not config_path.is_dir() and not has_mapping:
            raise ValueError(
                f"Rice '{path.name}' is missing '{RICE_CONFIG_SUBDIR}/' "
                f"and has no '{RICE_MAPPING_FILE}'."
            )

        deps_path = path / RICE_DEPS_FILE
        has_deps = deps_path.is_file()
        dependencies = parse_deps_file(deps_path) if has_deps else []

        extra_mappings: list[MappingEntry] = []
        if has_mapping:
            extra_mappings = _parse_mapping_file(mapping_path)

        return cls(
            name=path.name,
            path=path,
            config_path=config_path,
            has_reload=(path / RICE_RELOAD_SCRIPT).is_file(),
            has_preview=(path / RICE_PREVIEW_FILE).is_file(),
            has_deps=has_deps,
            has_mapping=has_mapping,
            dependencies=dependencies,
            extra_mappings=extra_mappings,
        )

    def get_config_entries(self) -> list[Path]:
        """Return top-level entries inside the rice's .config/ directory."""
        if not self.config_path.is_dir():
            return []
        return sorted(self.config_path.iterdir())

    def get_dependency_issues(
        self, user_config_dir: Path | None = None
    ) -> list[DependencyIssue]:
        """Return detailed missing dependency/component issues (explicit + implicit)."""
        return diagnose_dependencies(
            self.path,
            self.dependencies,
            user_config_dir=user_config_dir or USER_CONFIG_DIR,
        )

    def get_missing_deps(self, user_config_dir: Path | None = None) -> list[str]:
        """Return names of dependencies not installed or missing runtime components."""
        return [issue.binary for issue in self.get_dependency_issues(user_config_dir)]

    def detect_target_wms(self) -> set[str]:
        """Detect which tiling window managers/compositors this rice configures."""
        detected: set[str] = set()
        for entry in self.get_config_entries():
            name = entry.name.lower()
            if name in TILING_WMS:
                detected.add("hyprland" if name == "hypr" else name)

        reload_script = self.path / RICE_RELOAD_SCRIPT
        if reload_script.is_file():
            content = reload_script.read_text(encoding="utf-8", errors="ignore").lower()
            for wm in TILING_WMS:
                if wm in content:
                    detected.add("hyprland" if wm == "hypr" else wm)
        return detected

    def get_shared_de_entries(self) -> list[str]:
        """Return .config/ entry names that overlap with full DE/KDE/GTK settings."""
        return [
            entry.name
            for entry in self.get_config_entries()
            if entry.name in SHARED_DE_CONFIGS
        ]

    def validate(self) -> list[str]:
        """Validate structure, return list of warnings (empty = valid)."""
        warnings: list[str] = []

        if not self.config_path.is_dir() and not self.extra_mappings:
            warnings.append(
                f"Missing '{RICE_CONFIG_SUBDIR}/' directory and no extra mappings."
            )

        if self.config_path.is_dir() and not list(self.config_path.iterdir()):
            warnings.append(f"'{RICE_CONFIG_SUBDIR}/' directory is empty.")

        for m in self.extra_mappings:
            src = self.path / m.source
            if not src.exists():
                warnings.append(
                    f"mapping.json references '{m.source}' but it doesn't exist."
                )

        return warnings


def _parse_mapping_file(path: Path) -> list[MappingEntry]:
    """Parse mapping.json → list of MappingEntry."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise ValueError(f"Invalid mapping.json: {exc}") from exc

    entries: list[MappingEntry] = []
    for item in data.get("extra_links", []):
        if "source" not in item or "target" not in item:
            raise ValueError(
                "Each entry in 'extra_links' must have 'source' and 'target' keys."
            )
        entries.append(MappingEntry(source=item["source"], target=item["target"]))

    return entries
