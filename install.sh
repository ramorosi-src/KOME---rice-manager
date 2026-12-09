#!/usr/bin/env bash
# install.sh — Install or uninstall KOME in user space (no sudo required).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
XDG_DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
VENV_DIR="${XDG_DATA_HOME}/kome/venv"
BIN_DIR="${HOME}/.local/bin"
BIN_LINK="${BIN_DIR}/kome"
ENVD_FILE="${XDG_CONFIG_HOME}/environment.d/kome.conf"

usage() {
    cat <<EOF
Usage: ./install.sh [--uninstall | --help]

Installs KOME into an isolated virtual environment at:
  ${VENV_DIR}
and exposes the 'kome' command at:
  ${BIN_LINK}

Options:
  --uninstall   Remove KOME executable and virtual environment (keeps rices & backups)
  -h, --help    Show this help message
EOF
}

uninstall_kome() {
    echo "Uninstalling KOME..."
    if [[ -L "$BIN_LINK" || -e "$BIN_LINK" ]]; then
        rm -f "$BIN_LINK"
        echo "  Removed: $BIN_LINK"
    fi
    if [[ -d "$VENV_DIR" ]]; then
        rm -rf "$VENV_DIR"
        echo "  Removed: $VENV_DIR"
    fi
    if [[ -f "$ENVD_FILE" ]]; then
        rm -f "$ENVD_FILE"
        echo "  Removed: $ENVD_FILE"
    fi
    echo "Done. Your rices, backups, and state in ~/.local/share/kome and ~/.local/state/kome were kept intact."
}

case "${1:-}" in
    --uninstall)
        uninstall_kome
        exit 0
        ;;
    -h|--help)
        usage
        exit 0
        ;;
    "")
        ;;
    *)
        echo "Unknown option: $1" >&2
        usage >&2
        exit 1
        ;;
esac

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is required (version 3.9 or newer)." >&2
    exit 1
fi

if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)'; then
    echo "Error: KOME requires Python 3.9 or newer (found $(python3 --version))." >&2
    exit 1
fi

echo "Installing KOME (no sudo required)..."
echo "  Venv:       $VENV_DIR"
echo "  Executable: $BIN_LINK"
echo "  Env file:   $ENVD_FILE"

mkdir -p "$(dirname "$VENV_DIR")" "$BIN_DIR" "$(dirname "$ENVD_FILE")"
python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/pip" install --quiet "$SCRIPT_DIR"
ln -sf "$VENV_DIR/bin/kome" "$BIN_LINK"
printf 'PATH=%s:${PATH}\n' "$BIN_DIR" > "$ENVD_FILE"

echo "Installed: $("$BIN_LINK" --version)"

if [[ ":${PATH}:" != *":${BIN_DIR}:"* ]]; then
    echo ""
    echo "Note: '$BIN_DIR' is not currently in your PATH."
    echo "Add it to use 'kome' from any directory:"
    echo "  Bash/Zsh:  echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.bashrc"
    echo "  Fish:      fish_add_path ~/.local/bin"
fi
