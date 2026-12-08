"""KOME CLI — exposes list, apply, restore, status, snapshot, add, remove."""

from __future__ import annotations

import argparse
import sys

from kome import __version__
from kome.core.manager import RiceManager
from kome.utils import logger


def _cmd_list(manager: RiceManager, _args: argparse.Namespace) -> int:
    rices = manager.list_rices()

    if not rices:
        logger.info("No rices found. Add one with `kome add <path>`.")
        return 0

    state = manager.state_mgr.load()
    active = state.active_rice

    logger.header("Available rices")

    for rice in rices:
        missing = rice.get_missing_deps(user_config_dir=manager.config_dir)
        card = logger.rice_card(
            rice.name,
            is_active=(rice.name == active),
            has_preview=rice.has_preview,
            has_reload=rice.has_reload,
            has_deps=rice.has_deps,
            has_mapping=rice.has_mapping,
            missing_deps=missing if missing else None,
        )
        print(card)
        print()

    logger.info(f"{len(rices)} rice(s) available.")
    return 0


def _cmd_apply(manager: RiceManager, args: argparse.Namespace) -> int:
    ok = manager.apply(
        args.name,
        force=args.force,
        no_reload=args.no_reload,
        include_shared=args.include_shared,
        dry_run=args.dry_run,
    )
    return 0 if ok else 1


def _cmd_restore(manager: RiceManager, args: argparse.Namespace) -> int:
    return 0 if manager.restore(dry_run=args.dry_run) else 1


def _cmd_status(manager: RiceManager, _args: argparse.Namespace) -> int:
    status = manager.status()

    logger.header("KOME Status")

    if status["active_rice"]:
        logger.info(f"Active rice: {logger.accent(status['active_rice'])}")
        logger.info(f"Applied at:  {status['applied_at']}")
        if status["tx_id"]:
            logger.info(f"Transaction: {logger.dim(status['tx_id'])}")
        logger.info(f"Symlinks:    {status['symlinks_total']}")

        valid = status["valid"]
        broken = status["broken"]
        replaced = status["replaced"]

        if valid:
            logger.success(f"{len(valid)} symlink(s) OK")
        if replaced:
            logger.warning(
                f"{len(replaced)} link(s) replaced externally by a real file "
                "(e.g. atomic save by KDE/app — `kome restore` will rescue & restore safely):"
            )
            for r in replaced:
                logger.warning(f"  → {r}")
        if broken:
            logger.error(f"{len(broken)} broken/missing symlink(s):")
            for b in broken:
                logger.error(f"  → {b}")

        if status["excluded_entries"]:
            logger.info(
                "Protected shared DE entries (skipped): "
                + ", ".join(status["excluded_entries"])
            )
        if status.get("guarded_count"):
            logger.info(
                f"Guarded DE theme paths: {status['guarded_count']} "
                "(auto-reverted on restore)"
            )
    else:
        logger.info("No rice is currently active.")

    logger.info(f"Manual snapshots: {status['snapshots_count']}")
    return 0


def _cmd_snapshot(manager: RiceManager, args: argparse.Namespace) -> int:
    action = getattr(args, "snapshot_action", None) or "create"
    if action == "list":
        snaps = manager.list_snapshots()
        logger.header("Manual Snapshots")
        if not snaps:
            logger.info("No manual snapshots found. Create one with `kome snapshot create`.")
            return 0
        for snap in snaps:
            size_mb = snap.stat().st_size / (1024 * 1024)
            logger.info(f"{snap.name}  ({size_mb:.1f} MB)")
        return 0

    label = getattr(args, "label", None)
    return 0 if manager.create_snapshot(label=label) else 1


def _cmd_add(manager: RiceManager, args: argparse.Namespace) -> int:
    return 0 if manager.add(args.path) else 1


def _cmd_remove(manager: RiceManager, args: argparse.Namespace) -> int:
    return 0 if manager.remove(args.name) else 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kome",
        description="🍚 KOME — Rice manager for Linux",
        epilog="https://github.com/agusdev/kome",
    )
    parser.add_argument(
        "-v", "--version",
        action="version",
        version=f"kome {__version__}",
    )

    sub = parser.add_subparsers(dest="command", metavar="command")

    sub.add_parser("list", aliases=["ls"], help="List available rices")

    apply_p = sub.add_parser("apply", aliases=["switch"], help="Apply a rice")
    apply_p.add_argument("name", help="Name of the rice to apply")
    apply_p.add_argument(
        "--force", "-f", action="store_true",
        help="Skip dependency checks and reapply even if already active",
    )
    apply_p.add_argument(
        "--no-reload", action="store_true",
        help="Don't run reload.sh after applying",
    )
    apply_p.add_argument(
        "--include-shared", action="store_true",
        help="Also link shared DE/KDE/GTK files when applying a tiling WM rice",
    )
    apply_p.add_argument(
        "--dry-run", "-n", action="store_true",
        help="Preview changes and protections without modifying any files",
    )

    restore_p = sub.add_parser(
        "restore", help="Revert managed rice links and restore originals"
    )
    restore_p.add_argument(
        "--dry-run", "-n", action="store_true",
        help="Preview restore actions without modifying any files",
    )

    sub.add_parser("status", help="Show current rice status and symlink integrity")

    snap_p = sub.add_parser(
        "snapshot", help="Create or list manual ~/.config/ backup snapshots"
    )
    snap_sub = snap_p.add_subparsers(dest="snapshot_action", metavar="action")
    snap_create = snap_sub.add_parser("create", help="Create a manual .tar.gz snapshot")
    snap_create.add_argument(
        "--label", "-l", default=None, help="Optional label for the snapshot filename"
    )
    snap_sub.add_parser("list", help="List existing manual snapshots")

    add_p = sub.add_parser("add", help="Import a rice from a directory or archive")
    add_p.add_argument("path", help="Path to a rice directory or archive file")

    rm_p = sub.add_parser("remove", aliases=["rm"], help="Remove a rice from the library")
    rm_p.add_argument("name", help="Name of the rice to remove")

    return parser


def main(argv: list[str] | None = None) -> None:
    """Main CLI entry point."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    if not args.command:
        logger.banner()
        parser.print_help()
        sys.exit(0)

    manager = RiceManager()

    handlers = {
        "list": _cmd_list, "ls": _cmd_list,
        "apply": _cmd_apply, "switch": _cmd_apply,
        "restore": _cmd_restore,
        "status": _cmd_status,
        "snapshot": _cmd_snapshot,
        "add": _cmd_add,
        "remove": _cmd_remove, "rm": _cmd_remove,
    }

    handler = handlers.get(args.command)
    if handler is None:
        parser.print_help()
        sys.exit(1)

    try:
        sys.exit(handler(manager, args))
    except KeyboardInterrupt:
        print()
        logger.info("Interrupted.")
        sys.exit(130)
    except Exception as exc:
        logger.error(f"Unexpected error: {exc}")
        sys.exit(1)
