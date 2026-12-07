"""Dependency checking — verifies explicit and implicit rice dependencies."""

from __future__ import annotations

import os
import re
import shlex
import shutil
from dataclasses import dataclass
from pathlib import Path

from kome.config import USER_CONFIG_DIR

PACKAGE_HINTS: dict[str, str] = {
    "qs": (
        "Install 'quickshell' (or 'quickshell-git' from AUR). Note: custom shells "
        "like Caelestia also need their QML shell built/installed in ~/.config/quickshell/."
    ),
    "quickshell": "Install 'quickshell' (or 'quickshell-git' from AUR).",
    "caelestia": "Install 'caelestia-cli' / 'caelestia-shell' (AUR).",
    "matugen": "Install 'matugen' (Material You color generator).",
    "niri": "Install 'niri' (Wayland scrollable-tiling compositor).",
    "hyprctl": "Install 'hyprland'.",
    "Hyprland": "Install 'hyprland'.",
    "hyprpaper": "Install 'hyprpaper'.",
    "hyprlock": "Install 'hyprlock'.",
    "hypridle": "Install 'hypridle'.",
    "waybar": "Install 'waybar'.",
    "polybar": "Install 'polybar'.",
    "swww": "Install 'swww' (or 'swww-git').",
    "swaybg": "Install 'swaybg'.",
    "fuzzel": "Install 'fuzzel'.",
    "rofi": "Install 'rofi' (or 'rofi-wayland').",
    "wofi": "Install 'wofi'.",
    "dunst": "Install 'dunst'.",
    "mako": "Install 'mako'.",
    "swaync": "Install 'swaync'.",
    "kitty": "Install 'kitty'.",
    "alacritty": "Install 'alacritty'.",
    "foot": "Install 'foot'.",
    "wl-paste": "Install 'wl-clipboard' (provides wl-copy / wl-paste).",
    "wl-copy": "Install 'wl-clipboard' (provides wl-copy / wl-paste).",
    "cliphist": "Install 'cliphist'.",
    "grim": "Install 'grim'.",
    "slurp": "Install 'slurp'.",
    "swappy": "Install 'swappy'.",
    "wpctl": "Install 'wireplumber' (provides wpctl).",
    "brightnessctl": "Install 'brightnessctl'.",
    "fish": "Install 'fish'.",
    "starship": "Install 'starship'.",
    "tmux": "Install 'tmux'.",
    "btop": "Install 'btop'.",
    "kbuildsycoca6": "Install 'kservice' (KDE Frameworks 6).",
}

_SHELL_IGNORES: frozenset[str] = frozenset({
    "bash", "sh", "zsh", "fish", "dash", "cd", "sleep", "true", "false",
    "export", "env", "exec", "eval", "source", ".", "if", "then", "else",
    "elif", "fi", "for", "while", "do", "done", "case", "esac", "test", "[",
    "[[", "killall", "pkill", "kill", "pgrep", "systemctl",
    "dbus-update-activation-environment", "echo", "printf", "mkdir", "rm",
    "cp", "mv", "ln", "cat", "grep", "rg", "sed", "awk", "nohup", "setsid",
    "wait", "exit", "return", "unset", "set", "local", "command", "which",
    "app2unit", "uwsm",
})

_NIRI_SPAWN_RE = re.compile(r'^\s*spawn-at-startup\s+"([^"]+)"')
_NIRI_SPAWN_SH_RE = re.compile(r'^\s*spawn-sh-at-startup\s+"([^"]+)"')
_HYPR_EXEC_RE = re.compile(r"^\s*exec(?:-once)?\s*=\s*(.+)$")
_I3_EXEC_RE = re.compile(r"^\s*exec(?:_always)?\s+(?:--no-startup-id\s+)?(.+)$")
_QS_CONFIG_RE = re.compile(r"\b(?:qs|quickshell)\b[^\n]*?\s(?:-c|--config)\s+([^\s\"';&|]+)")


@dataclass(frozen=True)
class DependencyIssue:
    """Represents a missing dependency or runtime component and how to fix it."""

    binary: str
    source: str
    hint: str


def get_dependency_hint(binary: str) -> str:
    """Return a human-friendly installation/resolution hint for a binary."""
    return PACKAGE_HINTS.get(
        binary,
        f"Install the package providing '{binary}' and make sure it is in your PATH.",
    )


def parse_deps_file(path: Path) -> list[str]:
    """Parse deps.txt: one program name per line, # comments ignored."""
    if not path.is_file():
        return []

    deps: list[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#"):
            deps.append(line)
    return deps


def _binary_exists(binary: str) -> bool:
    """Check if a command exists in PATH or as an executable absolute path."""
    if binary.startswith("/"):
        p = Path(binary)
        return p.is_file() and os.access(p, os.X_OK)
    return shutil.which(binary) is not None


def check_dependencies(deps: list[str]) -> tuple[list[str], list[str]]:
    """Return (found, missing) lists for the given program names."""
    found: list[str] = []
    missing: list[str] = []

    for dep in deps:
        if _binary_exists(dep):
            found.append(dep)
        else:
            missing.append(dep)

    return found, missing


def _extract_command_binaries(cmd_str: str) -> list[str]:
    """Extract candidate executable names from a shell command string."""
    binaries: list[str] = []
    # Split on simple command separators outside quotes best-effort via shlex
    try:
        tokens = shlex.split(cmd_str, comments=True)
    except ValueError:
        tokens = cmd_str.split()

    expect_cmd = True
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in {"&&", "||", ";", "|", "&"}:
            expect_cmd = True
            i += 1
            continue

        if expect_cmd:
            # Skip env assignments like FOO=bar
            if "=" in tok and not tok.startswith(("/", ".")):
                i += 1
                continue
            # Unwrap `bash -c "..."` / `sh -c "..."`
            if tok in {"bash", "sh"} and i + 2 < len(tokens) and tokens[i + 1] in {"-c", "-lc"}:
                binaries.extend(_extract_command_binaries(tokens[i + 2]))
                i += 3
                expect_cmd = False
                continue
            if tok in {"env", "nohup", "setsid", "app2unit"}:
                i += 1
                continue
            if tok.startswith(("$", "-", ">", "<", "2>", "&>")):
                expect_cmd = False
                i += 1
                continue
            if tok not in _SHELL_IGNORES and not tok.startswith("./"):
                binaries.append(tok)
            expect_cmd = False
        i += 1

    return binaries


def scan_implicit_dependencies(
    rice_path: Path,
    user_config_dir: Path | None = None,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Scan startup scripts/configs in a rice for implicit dependencies.

    Returns (command_refs, quickshell_configs) where:
      - command_refs: [(binary, source_desc), ...]
      - quickshell_configs: [(shell_name, source_desc), ...]
    """
    commands: list[tuple[str, str]] = []
    qs_configs: list[tuple[str, str]] = []
    seen_cmds: set[str] = set()
    seen_qs: set[str] = set()

    def _add_cmd(binary: str, source: str) -> None:
        if binary and binary not in seen_cmds:
            seen_cmds.add(binary)
            commands.append((binary, source))

    def _check_qs(text: str, source: str) -> None:
        for match in _QS_CONFIG_RE.finditer(text):
            shell_name = match.group(1).strip("\"'")
            if shell_name and shell_name not in seen_qs:
                seen_qs.add(shell_name)
                qs_configs.append((shell_name, source))

    # 1. Niri configs (.config/niri/**/*.kdl)
    niri_dir = rice_path / ".config" / "niri"
    if niri_dir.is_dir():
        for kdl in sorted(niri_dir.rglob("*.kdl")):
            rel = str(kdl.relative_to(rice_path))
            for raw_line in kdl.read_text(encoding="utf-8", errors="ignore").splitlines():
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("//"):
                    continue
                m_direct = _NIRI_SPAWN_RE.match(stripped)
                if m_direct:
                    cmd = m_direct.group(1).strip()
                    if cmd not in _SHELL_IGNORES:
                        _add_cmd(cmd, f"{rel} (spawn-at-startup)")
                    # Handle `spawn-at-startup "bash" "-c" "..."`
                    if cmd in {"bash", "sh"} and '"' in stripped:
                        parts = re.findall(r'"([^"]+)"', stripped)
                        if len(parts) >= 3 and parts[1] in {"-c", "-lc"}:
                            for sub_bin in _extract_command_binaries(parts[2]):
                                _add_cmd(sub_bin, f"{rel} (spawn-at-startup)")
                            _check_qs(parts[2], rel)
                    continue

                m_sh = _NIRI_SPAWN_SH_RE.match(stripped)
                if m_sh:
                    sh_cmd = m_sh.group(1)
                    for sub_bin in _extract_command_binaries(sh_cmd):
                        _add_cmd(sub_bin, f"{rel} (spawn-sh-at-startup)")
                    _check_qs(sh_cmd, rel)

    # 2. Hyprland configs (.config/hypr/**/*.conf)
    hypr_dir = rice_path / ".config" / "hypr"
    if hypr_dir.is_dir():
        for conf in sorted(hypr_dir.rglob("*.conf")):
            rel = str(conf.relative_to(rice_path))
            for raw_line in conf.read_text(encoding="utf-8", errors="ignore").splitlines():
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                m_exec = _HYPR_EXEC_RE.match(stripped)
                if m_exec:
                    cmd = m_exec.group(1).strip()
                    for sub_bin in _extract_command_binaries(cmd):
                        _add_cmd(sub_bin, f"{rel} (exec-once)")
                    _check_qs(cmd, rel)

    # 3. i3 / Sway configs
    for wm in ("i3", "sway"):
        cfg = rice_path / ".config" / wm / "config"
        if cfg.is_file():
            rel = str(cfg.relative_to(rice_path))
            for raw_line in cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                m_exec = _I3_EXEC_RE.match(stripped)
                if m_exec:
                    cmd = m_exec.group(1).strip()
                    for sub_bin in _extract_command_binaries(cmd):
                        _add_cmd(sub_bin, f"{rel} (exec)")
                    _check_qs(cmd, rel)

    # 4. reload.sh
    reload_script = rice_path / "reload.sh"
    if reload_script.is_file():
        for raw_line in reload_script.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#") or stripped.startswith("sleep "):
                continue
            for sub_bin in _extract_command_binaries(stripped):
                _add_cmd(sub_bin, "reload.sh")
            _check_qs(stripped, "reload.sh")

    return commands, qs_configs


def diagnose_dependencies(
    rice_path: Path,
    declared_deps: list[str],
    user_config_dir: Path | None = None,
) -> list[DependencyIssue]:
    """Check explicit (deps.txt) and implicit startup dependencies.

    Returns a list of DependencyIssue objects describing what is missing,
    where it is required, and how to resolve it.
    """
    issues: list[DependencyIssue] = []
    seen_binaries: set[str] = set()
    cfg_dir = user_config_dir or USER_CONFIG_DIR

    implicit_cmds, qs_configs = scan_implicit_dependencies(rice_path, cfg_dir)

    missing_qs_shells: list[tuple[str, str]] = []
    for shell_name, source in qs_configs:
        in_rice = (rice_path / ".config" / "quickshell" / shell_name).exists()
        in_user = (cfg_dir / "quickshell" / shell_name).exists()
        in_sys = Path(f"/etc/xdg/quickshell/{shell_name}").exists()
        if not (in_rice or in_user or in_sys):
            missing_qs_shells.append((shell_name, source))

    candidates: list[tuple[str, str]] = [(d, "deps.txt") for d in declared_deps]
    candidates.extend(implicit_cmds)

    for binary, source in candidates:
        if binary in seen_binaries:
            continue
        seen_binaries.add(binary)

        if not _binary_exists(binary):
            hint = get_dependency_hint(binary)
            if binary in {"qs", "quickshell"} and missing_qs_shells:
                shell_names = ", ".join(s for s, _ in missing_qs_shells)
                hint = (
                    f"Install 'quickshell' (or 'quickshell-git' from AUR) AND build/install "
                    f"the shell '{shell_names}' into ~/.config/quickshell/{shell_names}."
                )
            issues.append(DependencyIssue(binary=binary, source=source, hint=hint))

    # If qs/quickshell IS installed, still flag missing quickshell shell config dir
    if ("qs" not in {i.binary for i in issues} and "quickshell" not in {i.binary for i in issues}):
        for shell_name, source in missing_qs_shells:
            issues.append(
                DependencyIssue(
                    binary=f"quickshell:{shell_name}",
                    source=source,
                    hint=(
                        f"Quickshell shell '{shell_name}' was not found in "
                        f"~/.config/quickshell/{shell_name} or inside the rice. "
                        f"Build/install '{shell_name}' before applying."
                    ),
                )
            )

    return issues
