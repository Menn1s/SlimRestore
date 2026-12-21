"""JSON/NDJSON CLI entrypoint for iPhone Backup Slicer (drives both CLI usage and SwiftUI GUI)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any, Optional

from .crypto import BackupCryptoError, PasswordRequiredError, WrongBackupPasswordError
from .device import (
    create_device_backup,
    list_connected_devices,
    restore_pruned_backup,
    set_backup_encryption,
)
from .manifest import DEFAULT_MACOS_BACKUP_ROOT, analyze_backup, discover_local_backups
from .messages_cleaner import MessageCleanOptions
from .pruner import build_in_place_imessage_shrink, prune_backup, verify_backup


def emit_event(event_type: str, **payload: Any) -> None:
    record = {"type": event_type, **payload}
    sys.stdout.write(json.dumps(record, default=str) + "\n")
    sys.stdout.flush()


def _read_password(arg_password: Optional[str], env_var: str = "SLICER_BACKUP_PASSWORD") -> str:
    if arg_password is not None:
        return arg_password
    return os.environ.get(env_var, "")


def cmd_devices(_args: argparse.Namespace) -> int:
    devices = asyncio.run(list_connected_devices())
    emit_event("result", data={"devices": devices})
    return 0


def cmd_discover(args: argparse.Namespace) -> int:
    extra = [Path(p).expanduser() for p in (args.extra_root or [])]
    backups = discover_local_backups(extra_roots=extra)
    emit_event(
        "result",
        data={
            "default_root": str(DEFAULT_MACOS_BACKUP_ROOT),
            "backups": backups,
        },
    )
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    password = _read_password(args.password)
    report = analyze_backup(
        Path(args.backup_dir).expanduser(),
        password=password or None,
        include_photo_thumbnails=args.include_thumbnails,
    )
    emit_event("result", data=report)
    return 0


def cmd_prune(args: argparse.Namespace) -> int:
    password = _read_password(args.password)
    slices = [s.strip() for s in (args.slices or "").split(",") if s.strip()]
    apps = [a.strip() for a in (args.apps or "").split(",") if a.strip()]

    msg_clean = MessageCleanOptions(
        strip_images=args.strip_imessage_images,
        strip_videos=args.strip_imessage_videos,
        preserve_stickers=args.preserve_stickers,
        delete_empty_media_messages=args.delete_empty_media_messages,
    )

    if args.in_place_shrink:
        result = build_in_place_imessage_shrink(
            source_dir=Path(args.source_dir).expanduser(),
            output_dir=Path(args.output_dir).expanduser(),
            message_clean=msg_clean,
            password=password or None,
            overwrite=args.overwrite,
            preserve_layout_settings=args.preserve_layout_settings,
            progress_callback=lambda pct, msg: emit_event("progress", percent=round(pct, 1), message=msg),
        )
    else:
        result = prune_backup(
            source_dir=Path(args.source_dir).expanduser(),
            output_dir=Path(args.output_dir).expanduser(),
            selected_slices=slices,
            selected_apps=apps,
            password=password or None,
            include_photo_thumbnails=args.include_thumbnails,
            overwrite=args.overwrite,
            progress_callback=lambda pct, msg: emit_event("progress", percent=round(pct, 1), message=msg),
            message_clean=msg_clean if msg_clean.enabled else None,
        )
    emit_event("result", data=result.to_dict())
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    password = _read_password(args.password)
    report = verify_backup(Path(args.backup_dir).expanduser(), password=password or None)
    emit_event("result", data=report)
    return 0 if report.get("passed") else 2


def cmd_enable_encryption(args: argparse.Namespace) -> int:
    new_pw = _read_password(args.new_password, env_var="SLICER_NEW_PASSWORD")
    old_pw = _read_password(args.old_password, env_var="SLICER_OLD_PASSWORD")
    res = asyncio.run(
        set_backup_encryption(
            udid=args.udid,
            new_password=new_pw,
            old_password=old_pw,
            status_callback=lambda msg: emit_event("progress", percent=0.0, message=msg),
        )
    )
    emit_event("result", data=res)
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    backup_root = Path(args.backup_root).expanduser()
    res = asyncio.run(
        create_device_backup(
            udid=args.udid,
            backup_root=backup_root,
            full=args.full,
            progress_callback=lambda pct, msg: emit_event("progress", percent=round(pct, 1), message=msg),
        )
    )
    emit_event("result", data=res)
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    password = _read_password(args.password)
    system_flag: Optional[bool] = None
    if args.system == "true":
        system_flag = True
    elif args.system == "false":
        system_flag = False

    skip_apps_flag: Optional[bool] = None
    if args.skip_apps == "true":
        skip_apps_flag = True
    elif args.skip_apps == "false":
        skip_apps_flag = False

    preserve_camera_roll_flag: Optional[bool] = None
    if args.preserve_camera_roll == "true":
        preserve_camera_roll_flag = True
    elif args.preserve_camera_roll == "false":
        preserve_camera_roll_flag = False

    res = asyncio.run(
        restore_pruned_backup(
            udid=args.udid,
            backup_dir=Path(args.backup_dir).expanduser(),
            password=password,
            system=system_flag,
            settings=args.preserve_settings,
            remove=args.remove_missing,
            copy=args.copy_backup,
            reboot=args.reboot,
            skip_apps=skip_apps_flag,
            preserve_camera_roll=preserve_camera_roll_flag,
            progress_callback=lambda pct, msg: emit_event("progress", percent=round(pct, 1), message=msg),
        )
    )
    emit_event("result", data=res)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="slicer",
        description="iPhone Backup Slicer — selective iOS backup creation, pruning, and restore",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_dev = sub.add_parser("devices", help="List USB-connected iPhones")
    p_dev.set_defaults(func=cmd_devices)

    p_disc = sub.add_parser("discover", help="Discover local iOS backups on this Mac")
    p_disc.add_argument("--extra-root", action="append", help="Additional root folder to scan")
    p_disc.set_defaults(func=cmd_discover)

    p_an = sub.add_parser("analyze", help="Analyze backup storage by slice and app")
    p_an.add_argument("backup_dir", help="Path to backup directory (containing Manifest.db)")
    p_an.add_argument("--password", default=None, help="Backup password (or SLICER_BACKUP_PASSWORD env)")
    p_an.add_argument("--include-thumbnails", action="store_true", help="Include regenerable photo thumbnails")
    p_an.set_defaults(func=cmd_analyze)

    p_pr = sub.add_parser("prune", help="Build a non-destructive pruned backup using APFS clones")
    p_pr.add_argument("source_dir", help="Path to full source backup directory")
    p_pr.add_argument("output_dir", help="Destination path for pruned backup directory")
    p_pr.add_argument("--slices", default="", help="Comma-separated slice IDs (e.g. photos,messages,keychain,wifi_bluetooth)")
    p_pr.add_argument("--apps", default="", help="Comma-separated third-party bundle IDs to include")
    p_pr.add_argument("--password", default=None, help="Backup password (or SLICER_BACKUP_PASSWORD env)")
    p_pr.add_argument("--include-thumbnails", action="store_true", help="Include regenerable photo thumbnails")
    p_pr.add_argument("--in-place-shrink", action="store_true", help="Build a no-wipe in-place iMessage shrink backup (0-byte overwrites + cleaned sms.db only)")
    p_pr.add_argument("--preserve-layout-settings", action=argparse.BooleanOptionalAction, default=True, help="Keep Home Screen icon layout, widgets, and iOS settings during in-place shrink")
    p_pr.add_argument("--strip-imessage-images", action="store_true", help="Delete all non-sticker images from iMessage (sms.db + Attachments)")
    p_pr.add_argument("--strip-imessage-videos", action="store_true", help="Delete all videos from iMessage (sms.db + Attachments)")
    p_pr.add_argument("--preserve-stickers", action=argparse.BooleanOptionalAction, default=True, help="Preserve stickers (is_sticker, sticker_user_info, placed stickers)")
    p_pr.add_argument("--delete-empty-media-messages", action=argparse.BooleanOptionalAction, default=True, help="Delete empty image/video-only message bubbles while keeping all texts")
    p_pr.add_argument("--overwrite", action="store_true", help="Overwrite output_dir if it already exists")
    p_pr.set_defaults(func=cmd_prune)

    p_ver = sub.add_parser("verify", help="Verify integrity of a backup directory")
    p_ver.add_argument("backup_dir", help="Path to backup directory")
    p_ver.add_argument("--password", default=None, help="Backup password (or SLICER_BACKUP_PASSWORD env)")
    p_ver.set_defaults(func=cmd_verify)

    p_enc = sub.add_parser("enable-encryption", help="Enable or change encrypted backup password on iPhone")
    p_enc.add_argument("--udid", required=True, help="Target iPhone UDID")
    p_enc.add_argument("--new-password", default=None, help="New backup password (or SLICER_NEW_PASSWORD env)")
    p_enc.add_argument("--old-password", default=None, help="Old backup password if changing (or SLICER_OLD_PASSWORD env)")
    p_enc.set_defaults(func=cmd_enable_encryption)

    p_bk = sub.add_parser("backup", help="Take a full local MobileBackup2 backup from connected iPhone")
    p_bk.add_argument("--udid", required=True, help="Target iPhone UDID")
    p_bk.add_argument(
        "--backup-root",
        default=str(DEFAULT_MACOS_BACKUP_ROOT),
        help="Root directory where <udid>/ backup will be created",
    )
    p_bk.add_argument("--incremental", dest="full", action="store_false", default=True)
    p_bk.set_defaults(func=cmd_backup)

    p_rs = sub.add_parser("restore", help="Restore a pruned backup to connected iPhone via MobileBackup2")
    p_rs.add_argument("--udid", required=True, help="Target iPhone UDID")
    p_rs.add_argument("backup_dir", help="Path to pruned backup directory")
    p_rs.add_argument("--password", default=None, help="Backup password (or SLICER_BACKUP_PASSWORD env)")
    p_rs.add_argument("--system", choices=["auto", "true", "false"], default="auto")
    p_rs.add_argument("--skip-apps", choices=["auto", "true", "false"], default="auto")
    p_rs.add_argument("--preserve-camera-roll", choices=["auto", "true", "false"], default="auto")
    p_rs.add_argument("--preserve-settings", action=argparse.BooleanOptionalAction, default=True)
    p_rs.add_argument("--remove-missing", action=argparse.BooleanOptionalAction, default=False)
    p_rs.add_argument("--copy-backup", action=argparse.BooleanOptionalAction, default=False)
    p_rs.add_argument("--reboot", action=argparse.BooleanOptionalAction, default=True)
    p_rs.set_defaults(func=cmd_restore)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except PasswordRequiredError as exc:
        emit_event("error", code="password_required", message=str(exc))
        return 10
    except WrongBackupPasswordError as exc:
        emit_event("error", code="wrong_password", message=str(exc))
        return 11
    except BackupCryptoError as exc:
        emit_event("error", code="crypto_error", message=str(exc))
        return 12
    except Exception as exc:
        emit_event(
            "error",
            code=type(exc).__name__,
            message=str(exc),
            traceback=traceback.format_exc(),
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
