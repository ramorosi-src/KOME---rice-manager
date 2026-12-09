<div align="center">

# KOME 🍚

```
.-. .-')               _   .-')       ('-.   
\  ( OO )             ( '.( OO )_   _(  OO)  
,--. ,--.  .-'),-----. ,--.   ,--.)(,------. 
|  .'   / ( OO'  .-.  '|   `.'   |  |  .---' 
|      /, /   |  | |  ||         |  |  |     
|     ' _)\_) |  |\|  ||  |'.'|  | (|  '--.  
|  .   \    \ |  | |  ||  |   |  |  |  .--'  
|  |\   \    `'  '-'  '|  |   |  |  |  `---. 
`--' '--'      `-----' `--'   `--'  `------' 
```

**🍚 Rice manager for Linux**

*Switch desktop themes with symlinks — fast, safe, reversible.*

[![License: GPLv3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9+-green.svg)](https://www.python.org/downloads/)

</div>

---

## What is KOME?

**KOME** (米) is a lightweight CLI tool that lets you switch between Linux desktop customizations (*rices*) cleanly using symbolic links.

Instead of copying dotfiles over your `~/.config/` and losing track of your original settings, KOME links only the configs belonging to the active rice. Everything else in your system — audio profiles, browser data, and unrelated app settings — stays completely untouched, and switching back is instant and reversible.

### Why symlinks?

| Approach | Risk | Cleanup |
|---|---|---|
| Copy & overwrite | Destroys original configs | Manual |
| **Symlinks (KOME)** | **Minimal — originals safely stored** | **Automatic** |

## Features

- **🔗 Symlink-based switching** — Config files live in your rice library and are linked into `~/.config/`
- **🩹 Per-rice backups** — Only the exact files/folders a rice replaces are backed up and restored; everything else in `~/.config/` stays untouched
- **🧱 Desktop environment protection** — Automatically protects shared KDE/GTK configs (and reverts runtime color overrides on `restore`) when testing tiling WM rices like Niri or Hyprland
- **🛡️ Safe conflict handling** — If an app overwrites a symlink during a session, KOME rescues the modified file before restoring your original
- **🔍 Dependency checks with fixes** — Inspects `deps.txt` and startup commands (`config.kdl`, `hyprland.conf`, `reload.sh`) and tells you what is missing and how to resolve it
- **🧪 Dry-run preview** — Simulate `apply` and `restore` with `--dry-run` before modifying any files
- **🔄 Hot reload** — Optional `reload.sh` per rice (with session checks so a tiling WM script won't crash an active KDE/GNOME session)
- **🗺️ Extra mappings** — Link files outside `~/.config/` (`.Xresources`, `.bashrc`, wallpapers, etc.) via `mapping.json`
- **📁 Archive import** — Import rices directly from folders, `.zip`, `.tar.gz`, or `.tar`
- **📸 Manual snapshots** — Take standalone `.tar.gz` backups of `~/.config/` on demand with `kome snapshot`
- **📊 Status & integrity** — Check active symlinks and verify none were broken or overwritten

## Installation

Choose whichever method fits your workflow best:

### Option 1: Quick installer (recommended if you only have Python 3)

Runs completely in user space (no `sudo` required): it sets up an isolated environment in `~/.local/share/kome/venv` and links `kome` into `~/.local/bin/kome`.

```bash
git clone https://github.com/agusking420/KOME---rice-manager.git
cd KOME---rice-manager
./install.sh

# Verify installation
kome --version
```

To uninstall later without deleting your rices or backups:

```bash
./install.sh --uninstall
```

> If `~/.local/bin` isn't in your `PATH` yet, the installer prints the exact one-liner to add it.

### Option 2: Install with `pipx`

If you already use [`pipx`](https://pipx.pypa.io/) to manage Python CLI tools, you can install KOME in one command:

```bash
pipx install git+https://github.com/agusking420/KOME---rice-manager.git
```

*(Or `pipx install .` from a local clone. Uninstall anytime with `pipx uninstall kome`.)*

## Guide: Your First Rice

> [!NOTE]
> **Before you start:** KOME manages **configuration files (dotfiles)** — it does not install system packages. Make sure the programs your rice uses (for example `hyprland`, `niri`, `waybar`, `kitty`, `dunst`, or `quickshell`) are already installed on your system. Before applying, KOME checks for missing programs and tells you what needs to be installed.

*(Optional)* For extra peace of mind before trying rices, you can save a standalone manual snapshot of your current `~/.config/`:

```bash
kome snapshot create --label initial
```

### Step 1: Get a rice

Download a rice from GitHub, r/unixporn, or assemble your own:

```bash
git clone https://github.com/someone/hyprland-catppuccin.git ~/Downloads/hyprland-catppuccin
```

### Step 2: Check the `.config/` mirror structure

KOME expects a `.config/` directory inside your rice that **mirrors your real `~/.config/`**. Every file or folder you place inside `my-rice/.config/` gets linked directly into `~/.config/` with the exact same name:

```text
my-rice/.config/hypr/   ──▶  ~/.config/hypr/
my-rice/.config/waybar/ ──▶  ~/.config/waybar/
my-rice/.config/kitty/  ──▶  ~/.config/kitty/
```

Many repositories on GitHub put folders like `hypr/`, `waybar/`, and `kitty/` at the repository root instead of inside a `.config/` subfolder. If that's the case, move them into `.config/` before importing:

```bash
cd ~/Downloads/hyprland-catppuccin

mkdir -p .config
mv hypr/   .config/hypr/
mv waybar/ .config/waybar/
mv kitty/  .config/kitty/
```

The final rice directory should look like this:

```
hyprland-catppuccin/
├── .config/
│   ├── hypr/
│   │   └── hyprland.conf
│   ├── waybar/
│   │   ├── config.jsonc
│   │   └── style.css
│   └── kitty/
│       └── kitty.conf
├── reload.sh          ← optional
└── deps.txt           ← optional
```

### Step 3: Add a reload script (optional)

Create a `reload.sh` so KOME can restart bars or shells when switching rices inside a compatible session:

```bash
#!/usr/bin/env bash
killall -q waybar dunst
sleep 0.4
setsid -f waybar >/dev/null 2>&1 </dev/null
setsid -f dunst  >/dev/null 2>&1 </dev/null
hyprctl reload
```

> Use `setsid -f ... >/dev/null 2>&1 </dev/null` for background apps so `reload.sh` returns immediately instead of timing out.

### Step 4: Add a `deps.txt` file (optional)

List the programs your rice requires, one per line:

```
hyprland
waybar
kitty
dunst
```

KOME also scans startup directives in Niri (`.kdl`), Hyprland (`.conf`), i3/Sway configs, and `reload.sh` automatically, even if `deps.txt` is omitted.

### Step 5: Import it into KOME

```bash
kome add ~/Downloads/hyprland-catppuccin
```

This copies the rice into `~/.local/share/kome/rices/`. You can also pass a `.zip` or `.tar.gz` archive directly.

### Step 6: Preview and apply

```bash
# Optional: preview every link and check without changing any files
kome apply hyprland-catppuccin --dry-run

# Apply the rice
kome apply hyprland-catppuccin
```

When you run `kome apply`, KOME:
1. Verifies required programs and prints actionable hints if anything is missing
2. Protects shared desktop environment files (like `kdeglobals` or `dolphinrc`) if you are applying a tiling WM rice on a KDE Plasma system
3. Moves conflicting originals (only for the entries the rice touches) into safe storage
4. Creates symlinks from `~/.config/` to the rice
5. Runs `reload.sh` if it matches your currently running session

### Switching and going back

```bash
# List available rices
kome list

# Switch directly to another rice (no need to restore manually first)
kome apply another-rice

# Revert all rice links and restore your original configuration
kome restore
```

## Commands

| Command | Description |
|---|---|
| `kome list` | List all available rices and any missing dependencies |
| `kome apply <name>` | Apply a rice (creates symlinks and runs `reload.sh`) |
| `kome restore` | Remove active rice links and restore your original files |
| `kome status` | Show active rice, protected paths, and symlink health |
| `kome snapshot [create\|list]` | Create or list manual `.tar.gz` backups of `~/.config/` |
| `kome add <path>` | Import a rice from a directory or archive |
| `kome remove <name>` | Remove an inactive rice from the library |

### Flags

| Flag | Command | Description |
|---|---|---|
| `--dry-run`, `-n` | `apply`, `restore` | Preview every action and protection without touching disk |
| `--force`, `-f` | `apply` | Bypass missing dependency checks or reapply the active rice |
| `--no-reload` | `apply` | Create symlinks without running `reload.sh` |
| `--include-shared` | `apply` | Allow a tiling WM rice to also link shared KDE/GTK configs |
| `--label`, `-l` | `snapshot create` | Append a custom label to the snapshot archive name |

### Aliases

- `kome ls` → `kome list`
- `kome switch` → `kome apply`
- `kome rm` → `kome remove`

## Rice Structure Reference

```
my-rice/
├── .config/              # [REQUIRED*] Mirrors ~/.config/
│   ├── niri/
│   ├── waybar/
│   └── ...
├── reload.sh             # [OPTIONAL] Script to restart session components
├── deps.txt              # [OPTIONAL] Required commands (one per line, # comments allowed)
├── mapping.json          # [OPTIONAL] Extra links outside ~/.config/
├── preview.jpg           # [OPTIONAL] Rice screenshot
└── README.md             # [OPTIONAL] Rice documentation
```

> *`.config/` is required unless `mapping.json` is present.*

### `mapping.json`

Use `mapping.json` for files outside `~/.config/` (such as `~/.Xresources` or `~/.bashrc`):

```json
{
  "extra_links": [
    { "source": ".Xresources", "target": "~/.Xresources" },
    { "source": "wallpapers",  "target": "~/Pictures/wallpapers" }
  ]
}
```

- `source`: Path relative to the rice directory
- `target`: Destination path (`~` is expanded automatically)

## Desktop Environment Protection

If you use a full desktop environment like **KDE Plasma** and want to experiment with tiling window managers like **Niri** or **Hyprland**:

- **Shared configs stay safe:** Entries like `kdeglobals`, `dolphinrc`, `konsolerc`, `Kvantum`, `gtk-3.0`, `gtk-4.0`, and `xdg-desktop-portal` are skipped automatically unless you pass `--include-shared`.
- **Runtime theme changes are reverted:** If a shell dynamically modifies Plasma or Konsole theme files while active (for example, wallpaper-driven color scripts), KOME keeps a snapshot while the rice is active and reverts those files automatically on `kome restore`.
- **Safe reload:** If `reload.sh` targets a different compositor than your running session, KOME skips running it and reminds you to switch sessions at your login manager.

## File Locations

KOME follows the [XDG Base Directory Specification](https://specifications.freedesktop.org/basedir-spec/latest/):

| Path | Purpose |
|---|---|
| `~/.local/share/kome/rices/` | Installed rices |
| `~/.local/share/kome/baseline/` | Temporary backups of original files replaced by the active rice |
| `~/.local/share/kome/rescued/` | Copies of links modified externally during a session |
| `~/.local/share/kome/backups/` | Manual snapshots created with `kome snapshot` |
| `~/.local/state/kome/state.json` | Active rice and symlink state |

## Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

# Run test suite
pytest -v
```

## License

[GPLv3](LICENSE)
