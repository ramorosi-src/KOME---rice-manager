"""
Tests for KOME: Rice model, StateManager, BaselineStore, Symlinker,
SnapshotManager, RiceManager isolation, and regression safety suites.

All tests operate inside temporary directories to avoid touching the real filesystem.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kome.core.backup import BaselineStore, SnapshotManager
from kome.core.manager import RiceManager
from kome.core.rice import Rice
from kome.core.state import BackupRecord, KomeState, StateManager, SymlinkRecord
from kome.core.symlinker import Symlinker


# =====================================================================
# Fixtures
# =====================================================================


@pytest.fixture
def workspace(tmp_path: Path):
    """Create a self-contained workspace mirroring ~/.config and KOME XDG dirs."""
    config_dir = tmp_path / ".config"
    config_dir.mkdir()

    rices_dir = tmp_path / "rices"
    rices_dir.mkdir()

    backups_dir = tmp_path / "backups"
    backups_dir.mkdir()

    baseline_dir = tmp_path / "baseline"
    baseline_dir.mkdir()

    rescued_dir = tmp_path / "rescued"
    rescued_dir.mkdir()

    data_home = tmp_path / ".local" / "share"
    data_home.mkdir(parents=True)

    state_file = tmp_path / "state.json"

    return {
        "root": tmp_path,
        "config_dir": config_dir,
        "rices_dir": rices_dir,
        "backups_dir": backups_dir,
        "baseline_dir": baseline_dir,
        "rescued_dir": rescued_dir,
        "data_home": data_home,
        "state_file": state_file,
    }


def _make_manager(workspace) -> RiceManager:
    return RiceManager(
        rices_dir=workspace["rices_dir"],
        config_dir=workspace["config_dir"],
        state_file=workspace["state_file"],
        baseline_dir=workspace["baseline_dir"],
        rescued_dir=workspace["rescued_dir"],
        backups_dir=workspace["backups_dir"],
        data_home=workspace["data_home"],
    )


@pytest.fixture
def sample_rice(workspace) -> Rice:
    """Create a sample rice directory and return a Rice object."""
    rice_dir = workspace["rices_dir"] / "test-rice"
    rice_dir.mkdir()

    config = rice_dir / ".config"
    config.mkdir()

    i3 = config / "i3"
    i3.mkdir()
    (i3 / "config").write_text("# i3 config from test-rice\n")

    kitty = config / "kitty"
    kitty.mkdir()
    (kitty / "kitty.conf").write_text("# kitty config\n")

    (config / "starship.toml").write_text("# starship config\n")

    (rice_dir / "deps.txt").write_text("bash\npython3\n# comment\n\nls\n")

    (rice_dir / "reload.sh").write_text("#!/bin/bash\necho 'reloaded'\n")
    (rice_dir / "reload.sh").chmod(0o755)

    return Rice.from_directory(rice_dir)


@pytest.fixture
def rice_with_mapping(workspace) -> Rice:
    """Create a rice with mapping.json for extra links."""
    rice_dir = workspace["rices_dir"] / "mapped-rice"
    rice_dir.mkdir()

    config = rice_dir / ".config"
    config.mkdir()
    rofi = config / "rofi"
    rofi.mkdir()
    (rofi / "config.rasi").write_text("/* rofi */\n")

    (rice_dir / ".Xresources").write_text("! Xresources\n")
    (rice_dir / ".bashrc_extra").write_text("# bashrc additions\n")

    mapping = {
        "extra_links": [
            {"source": ".Xresources", "target": str(workspace["root"] / ".Xresources")},
            {"source": ".bashrc_extra", "target": str(workspace["root"] / ".bashrc_extra")},
        ]
    }
    (rice_dir / "mapping.json").write_text(json.dumps(mapping))

    return Rice.from_directory(rice_dir)


# =====================================================================
# Rice model tests
# =====================================================================


class TestRice:
    def test_from_directory(self, sample_rice: Rice):
        assert sample_rice.name == "test-rice"
        assert sample_rice.has_reload is True
        assert sample_rice.has_deps is True
        assert sample_rice.dependencies == ["bash", "python3", "ls"]

    def test_get_config_entries(self, sample_rice: Rice):
        entries = sample_rice.get_config_entries()
        names = [e.name for e in entries]
        assert "i3" in names
        assert "kitty" in names
        assert "starship.toml" in names

    def test_missing_deps(self, sample_rice: Rice):
        missing = sample_rice.get_missing_deps()
        assert missing == [], f"Unexpectedly missing: {missing}"

    def test_invalid_rice(self, workspace):
        empty_dir = workspace["rices_dir"] / "empty"
        empty_dir.mkdir()
        with pytest.raises(ValueError, match="missing"):
            Rice.from_directory(empty_dir)

    def test_rice_with_mapping(self, rice_with_mapping: Rice):
        assert rice_with_mapping.has_mapping is True
        assert len(rice_with_mapping.extra_mappings) == 2
        assert rice_with_mapping.extra_mappings[0].source == ".Xresources"

    def test_validate_ok(self, sample_rice: Rice):
        warnings = sample_rice.validate()
        assert warnings == []


# =====================================================================
# State manager tests
# =====================================================================


class TestStateManager:
    def test_fresh_state(self, workspace):
        sm = StateManager(workspace["state_file"])
        state = sm.load()
        assert state.active_rice is None
        assert state.symlinks == []

    def test_save_and_load(self, workspace):
        sm = StateManager(workspace["state_file"])

        sm.register_apply(
            "test-rice",
            [SymlinkRecord(link="/a/b", target="/c/d")],
            [BackupRecord(original="/a/b", backup="/baseline/tx/000_b")],
            tx_id="tx_1",
            excluded_entries=["kdeglobals"],
        )

        state = sm.load()
        assert state.active_rice == "test-rice"
        assert state.tx_id == "tx_1"
        assert state.excluded_entries == ["kdeglobals"]
        assert len(state.symlinks) == 1
        assert state.symlinks[0].link == "/a/b"
        assert len(state.backup_files) == 1

    def test_load_ignores_legacy_first_run_backup(self, workspace):
        workspace["state_file"].write_text(
            json.dumps({
                "active_rice": None,
                "first_run_backup": "/tmp/old_bomb.tar.gz",
                "symlinks": [],
                "backup_files": [],
            })
        )
        sm = StateManager(workspace["state_file"])
        state = sm.load()
        assert state.active_rice is None

    def test_clear(self, workspace):
        sm = StateManager(workspace["state_file"])
        sm.register_apply("x", [], [])
        sm.clear()

        state = sm.load()
        assert state.active_rice is None

    def test_atomic_write(self, workspace):
        sm = StateManager(workspace["state_file"])
        sm.save(KomeState(active_rice="test"))

        tmp = workspace["state_file"].with_suffix(".tmp")
        assert not tmp.exists(), ".tmp file should be cleaned up"
        assert workspace["state_file"].is_file()


# =====================================================================
# Symlinker & BaselineStore tests
# =====================================================================


class TestSymlinker:
    def test_create_links(self, workspace, sample_rice: Rice):
        symlinker = Symlinker(target_dir=workspace["config_dir"])
        symlinks, backups = symlinker.create_links(sample_rice)

        assert len(symlinks) == 3  # i3, kitty, starship.toml
        assert all(not b.existed for b in backups)

        for record in symlinks:
            link = Path(record.link)
            assert link.is_symlink()
            assert link.resolve() == Path(record.target).resolve()

    def test_backup_existing_files_in_baseline(self, workspace, sample_rice: Rice):
        existing_i3 = workspace["config_dir"] / "i3"
        existing_i3.mkdir()
        (existing_i3 / "old_config").write_text("user's original config\n")

        store = BaselineStore(
            baseline_dir=workspace["baseline_dir"],
            rescued_dir=workspace["rescued_dir"],
        )
        symlinker = Symlinker(target_dir=workspace["config_dir"], baseline_store=store)
        symlinks, backups = symlinker.create_links(sample_rice)

        existed = [b for b in backups if b.existed]
        assert len(existed) == 1
        assert existed[0].original == str(existing_i3)
        bak_path = Path(existed[0].backup)
        assert bak_path.is_dir()
        assert str(bak_path).startswith(str(workspace["baseline_dir"]))
        assert (bak_path / "old_config").read_text() == "user's original config\n"
        # No .bak clutter left in ~/.config/
        assert not (workspace["config_dir"] / "i3.bak").exists()

    def test_unlink_current(self, workspace, sample_rice: Rice):
        symlinker = Symlinker(target_dir=workspace["config_dir"])
        symlinks, backups = symlinker.create_links(sample_rice)

        state = KomeState(
            active_rice="test-rice",
            tx_id=symlinker.last_tx_id,
            symlinks=symlinks,
            backup_files=backups,
        )

        removed = symlinker.unlink_current(state)
        assert removed == 3

        for record in symlinks:
            assert not Path(record.link).is_symlink()

    def test_restore_baseline_on_unlink(self, workspace, sample_rice: Rice):
        existing = workspace["config_dir"] / "kitty"
        existing.mkdir()
        (existing / "user.conf").write_text("original\n")

        symlinker = Symlinker(target_dir=workspace["config_dir"])
        symlinks, backups = symlinker.create_links(sample_rice)

        state = KomeState(
            active_rice="test-rice",
            tx_id=symlinker.last_tx_id,
            symlinks=symlinks,
            backup_files=backups,
        )

        symlinker.unlink_current(state)

        restored = workspace["config_dir"] / "kitty"
        assert restored.is_dir()
        assert not restored.is_symlink()
        assert (restored / "user.conf").read_text() == "original\n"

    def test_verify_links(self, workspace, sample_rice: Rice):
        symlinker = Symlinker(target_dir=workspace["config_dir"])
        symlinks, _ = symlinker.create_links(sample_rice)

        state = KomeState(symlinks=symlinks)
        valid, broken = symlinker.verify_links(state)
        assert len(valid) == 3
        assert len(broken) == 0

    def test_mapping_links(self, workspace, rice_with_mapping: Rice):
        symlinker = Symlinker(target_dir=workspace["config_dir"])
        symlinks, _ = symlinker.create_links(rice_with_mapping)

        assert len(symlinks) == 3
        xres = workspace["root"] / ".Xresources"
        assert xres.is_symlink()
        assert xres.resolve().name == ".Xresources"

    def test_partial_apply_failure_rolls_back(self, workspace, sample_rice: Rice, monkeypatch):
        """If linking fails partway through, all created symlinks and originals roll back."""
        orig_i3 = workspace["config_dir"] / "i3"
        orig_i3.mkdir()
        (orig_i3 / "orig.conf").write_text("keep-me\n")

        store = BaselineStore(
            baseline_dir=workspace["baseline_dir"],
            rescued_dir=workspace["rescued_dir"],
        )
        symlinker = Symlinker(target_dir=workspace["config_dir"], baseline_store=store)

        calls = 0
        real_make = Symlinker._make_symlink

        def failing_make(target: Path, link: Path) -> None:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("Simulated disk failure on 2nd symlink")
            real_make(target, link)

        monkeypatch.setattr(Symlinker, "_make_symlink", staticmethod(failing_make))

        with pytest.raises(OSError, match="Simulated disk failure"):
            symlinker.create_links(sample_rice)

        assert orig_i3.is_dir() and not orig_i3.is_symlink()
        assert (orig_i3 / "orig.conf").read_text() == "keep-me\n"
        assert not (workspace["config_dir"] / "kitty").exists()


# =====================================================================
# Manual Snapshot tests
# =====================================================================


class TestSnapshotManager:
    def test_create_and_list_snapshot(self, workspace):
        (workspace["config_dir"] / "something.conf").write_text("data\n")

        sm = SnapshotManager(
            config_dir=workspace["config_dir"],
            backups_dir=workspace["backups_dir"],
        )

        path = sm.create_snapshot(label="kde")
        assert path is not None
        assert path.is_file()
        assert path.name.endswith("_kde.tar.gz")

        snaps = sm.list_snapshots()
        assert snaps == [path]


# =====================================================================
# RiceManager regression safety tests
# =====================================================================


class TestRiceManagerSafety:
    def test_unrelated_configs_never_touched(self, workspace):
        """Audio/KDE configs not managed by rices must stay 100% intact across apply & restore."""
        cfg = workspace["config_dir"]
        (cfg / "plasmaparc").write_text("vol=50\n")
        easyeffects = cfg / "easyeffects"
        easyeffects.mkdir()
        (easyeffects / "mic.json").write_text('{"preset": "initial"}\n')
        kitty = cfg / "kitty"
        kitty.mkdir()
        (kitty / "kitty.conf").write_text("font original\n")

        # Rice A: kitty + i3
        rice_a = workspace["rices_dir"] / "rice-a"
        (rice_a / ".config" / "kitty").mkdir(parents=True)
        (rice_a / ".config" / "kitty" / "kitty.conf").write_text("font rice-a\n")
        (rice_a / ".config" / "i3").mkdir(parents=True)
        (rice_a / ".config" / "i3" / "config").write_text("# i3\n")

        # Rice B: kitty + rofi
        rice_b = workspace["rices_dir"] / "rice-b"
        (rice_b / ".config" / "kitty").mkdir(parents=True)
        (rice_b / ".config" / "kitty" / "kitty.conf").write_text("font rice-b\n")
        (rice_b / ".config" / "rofi").mkdir(parents=True)
        (rice_b / ".config" / "rofi" / "config.rasi").write_text("/* rofi */\n")

        mgr = _make_manager(workspace)
        assert mgr.apply("rice-a", no_reload=True)

        # User tweaks audio profiles while rice-a is active
        (cfg / "plasmaparc").write_text("vol=85\n")
        (easyeffects / "mic.json").write_text('{"preset": "podcast-updated"}\n')

        assert mgr.apply("rice-b", no_reload=True)
        assert (cfg / "kitty" / "kitty.conf").read_text() == "font rice-b\n"
        assert not (cfg / "i3").exists()

        assert mgr.restore()
        # Original kitty is restored, rice dirs gone, and new audio tweaks preserved!
        assert (cfg / "kitty" / "kitty.conf").read_text() == "font original\n"
        assert not (cfg / "kitty").is_symlink()
        assert not (cfg / "rofi").exists()
        assert (cfg / "plasmaparc").read_text() == "vol=85\n"
        assert (easyeffects / "mic.json").read_text() == '{"preset": "podcast-updated"}\n'

    def test_kconfig_atomic_overwrite_rescued_and_restored(self, workspace):
        """If an app replaces a symlink with a real file, restore rescues it and restores original."""
        cfg = workspace["config_dir"]
        (cfg / "kdeglobals").write_text("[General]\nColorScheme=BreezeDark\n")

        rice = workspace["rices_dir"] / "theme-rice"
        (rice / ".config").mkdir(parents=True)
        (rice / ".config" / "kdeglobals").write_text("[General]\nColorScheme=Catppuccin\n")

        mgr = _make_manager(workspace)
        assert mgr.apply("theme-rice", no_reload=True, include_shared=True)
        assert (cfg / "kdeglobals").is_symlink()

        # Simulate KDE KConfig atomic rename overwriting the symlink with a real file
        (cfg / "kdeglobals").unlink()
        (cfg / "kdeglobals").write_text("[General]\nColorScheme=CorruptedMix\n")

        status = mgr.status()
        assert len(status["replaced"]) == 1

        assert mgr.restore()
        assert not (cfg / "kdeglobals").is_symlink()
        assert (cfg / "kdeglobals").read_text() == "[General]\nColorScheme=BreezeDark\n"

        rescued_files = list(workspace["rescued_dir"].rglob("kdeglobals"))
        assert len(rescued_files) == 1
        assert rescued_files[0].read_text() == "[General]\nColorScheme=CorruptedMix\n"

    def test_plasma_isolation_protects_shared_configs(self, workspace):
        """A tiling WM rice skips KDE shared files unless --include-shared is passed."""
        cfg = workspace["config_dir"]
        (cfg / "plasmashellrc").write_text("[Plasma]\npanel=1\n")
        (cfg / "kdeglobals").write_text("plasma-original\n")
        (cfg / "dolphinrc").write_text("dolphin-original\n")

        rice = workspace["rices_dir"] / "niri-rice"
        (rice / ".config" / "niri").mkdir(parents=True)
        (rice / ".config" / "niri" / "config.kdl").write_text("// niri\n")
        (rice / ".config" / "kitty").mkdir(parents=True)
        (rice / ".config" / "kitty" / "kitty.conf").write_text("# kitty\n")
        (rice / ".config" / "kdeglobals").write_text("rice-kdeglobals\n")
        (rice / ".config" / "dolphinrc").write_text("rice-dolphinrc\n")

        mgr = _make_manager(workspace)
        assert mgr.apply("niri-rice", no_reload=True)

        assert (cfg / "niri").is_symlink()
        assert (cfg / "kitty").is_symlink()
        assert not (cfg / "kdeglobals").is_symlink()
        assert (cfg / "kdeglobals").read_text() == "plasma-original\n"
        assert not (cfg / "dolphinrc").is_symlink()
        assert (cfg / "dolphinrc").read_text() == "dolphin-original\n"

        assert mgr.status()["excluded_entries"] == ["dolphinrc", "kdeglobals"]

        # With include_shared=True + force=True, shared entries are linked & restorable
        assert mgr.apply("niri-rice", force=True, no_reload=True, include_shared=True)
        assert (cfg / "kdeglobals").is_symlink()
        assert (cfg / "kdeglobals").read_text() == "rice-kdeglobals\n"

        assert mgr.restore()
        assert not (cfg / "kdeglobals").is_symlink()
        assert (cfg / "kdeglobals").read_text() == "plasma-original\n"

    def test_implicit_niri_quickshell_dependency_blocks_with_hint(self, workspace, capsys):
        """Missing startup binaries in config.kdl block apply and print actionable fix hints."""
        rice = workspace["rices_dir"] / "caelestia-like"
        niri_sub = rice / ".config" / "niri" / "niri"
        niri_sub.mkdir(parents=True)
        (rice / ".config" / "niri" / "config.kdl").write_text('include "niri/caelestia.kdl"\n')
        (niri_sub / "caelestia.kdl").write_text(
            'spawn-sh-at-startup "nonexistent_qs_bin -c niri-caelestia-shell"\n'
        )

        mgr = _make_manager(workspace)
        ok = mgr.apply("caelestia-like", no_reload=True)
        assert ok is False
        assert not (workspace["config_dir"] / "niri").exists()

        captured = capsys.readouterr()
        assert "nonexistent_qs_bin" in captured.err
        assert "caelestia.kdl" in captured.err
        assert "Fix:" in captured.out

    def test_dry_run_modifies_nothing(self, workspace):
        cfg = workspace["config_dir"]
        (cfg / "kitty").mkdir()
        (cfg / "kitty" / "kitty.conf").write_text("original\n")

        rice = workspace["rices_dir"] / "dry-rice"
        (rice / ".config" / "kitty").mkdir(parents=True)
        (rice / ".config" / "kitty" / "kitty.conf").write_text("new\n")

        mgr = _make_manager(workspace)
        assert mgr.apply("dry-rice", dry_run=True)

        assert not (cfg / "kitty").is_symlink()
        assert (cfg / "kitty" / "kitty.conf").read_text() == "original\n"
        assert not workspace["state_file"].exists()
        assert list(workspace["baseline_dir"].iterdir()) == []

    def test_guarded_runtime_snapshot_reverts_external_color_changes(self, workspace):
        """External runtime theme mutations (e.g. Caelestia MaterialYou) revert on restore."""
        cfg = workspace["config_dir"]
        data = workspace["data_home"]
        (cfg / "plasmashellrc").write_text("[Plasma]\npanel=1\n")
        (cfg / "kdeglobals").write_text("[General]\nColorScheme=Nordic\n")
        (cfg / "konsolerc").write_text("[General]\nConfigVersion=1\n")

        (data / "konsole").mkdir()
        (data / "color-schemes").mkdir()
        (data / "color-schemes" / "Nordic.colors").write_text("[General]\nName=Nordic\n")

        rice = workspace["rices_dir"] / "caelestia-rice"
        (rice / ".config" / "niri").mkdir(parents=True)
        (rice / ".config" / "niri" / "config.kdl").write_text("// niri\n")

        mgr = _make_manager(workspace)
        assert mgr.apply("caelestia-rice", no_reload=True)
        assert mgr.status()["guarded_count"] == 4

        # Simulate Caelestia's runtime theming scripts mutating Plasma & Konsole
        (cfg / "kdeglobals").write_text("[General]\nColorScheme=MaterialYouDark\n")
        (cfg / "konsolerc").write_text(
            "[General]\nConfigVersion=1\n\n[Desktop Entry]\nDefaultProfile=Profile 1.profile\n"
        )
        (data / "konsole" / "MaterialYou.colorscheme").write_text("[General]\nPink=1\n")
        (data / "color-schemes" / "MaterialYouDark.colors").write_text("[General]\nPink=1\n")

        assert mgr.restore()

        assert (cfg / "kdeglobals").read_text() == "[General]\nColorScheme=Nordic\n"
        assert (cfg / "konsolerc").read_text() == "[General]\nConfigVersion=1\n"
        assert not (data / "konsole" / "MaterialYou.colorscheme").exists()
        assert not (data / "color-schemes" / "MaterialYouDark.colors").exists()
        assert (data / "color-schemes" / "Nordic.colors").is_file()
        assert list(workspace["baseline_dir"].iterdir()) == []

    def test_guarded_runtime_snapshot_skips_unchanged_files(self, workspace):
        """Unmodified guarded files are left completely untouched (same inode) on restore."""
        cfg = workspace["config_dir"]
        data = workspace["data_home"]
        (cfg / "plasmashellrc").write_text("[Plasma]\npanel=1\n")
        kdeglobals = cfg / "kdeglobals"
        kdeglobals.write_text("[General]\nColorScheme=Nordic\n")
        orig_ino = kdeglobals.stat().st_ino

        rice = workspace["rices_dir"] / "niri-clean"
        (rice / ".config" / "niri").mkdir(parents=True)
        (rice / ".config" / "niri" / "config.kdl").write_text("// niri\n")

        mgr = _make_manager(workspace)
        assert mgr.apply("niri-clean", no_reload=True)
        assert mgr.restore()

        assert kdeglobals.stat().st_ino == orig_ino
        assert list(workspace["baseline_dir"].iterdir()) == []

    def test_snapshot_tip_shown_only_when_no_snapshots_exist(self, workspace, capsys):
        """`apply` reminds users about `kome snapshot create` until one exists."""
        rice = workspace["rices_dir"] / "tip-rice"
        (rice / ".config" / "kitty").mkdir(parents=True)
        (rice / ".config" / "kitty" / "kitty.conf").write_text("# kitty\n")

        mgr = _make_manager(workspace)
        assert mgr.apply("tip-rice", dry_run=True)
        out_first = capsys.readouterr().out
        assert "kome snapshot create" in out_first

        (workspace["config_dir"] / "sample.conf").write_text("x=1\n")
        assert mgr.create_snapshot(label="init")

        assert mgr.apply("tip-rice", dry_run=True)
        out_second = capsys.readouterr().out
        assert "kome snapshot create" not in out_second
