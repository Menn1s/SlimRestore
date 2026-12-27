"""USB iOS device discovery, encrypted backup setup, full backup, and selective restore via pymobiledevice3."""

from __future__ import annotations

import plistlib
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Optional

from packaging.version import InvalidVersion, Version
from pymobiledevice3 import usbmux
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.afc import AfcService
from pymobiledevice3.services.mobilebackup2 import Mobilebackup2Service
from pymobiledevice3.services.notification_proxy import NotificationProxyService

from .crypto import open_decrypted_manifest_db

# Human-readable marketing names for recent iPhone models
PRODUCT_TYPE_NAMES: dict[str, str] = {
    "iPhone14,2": "iPhone 13 Pro",
    "iPhone14,3": "iPhone 13 Pro Max",
    "iPhone14,4": "iPhone 13 mini",
    "iPhone14,5": "iPhone 13",
    "iPhone14,6": "iPhone SE (3rd gen)",
    "iPhone14,7": "iPhone 14",
    "iPhone14,8": "iPhone 14 Plus",
    "iPhone15,2": "iPhone 14 Pro",
    "iPhone15,3": "iPhone 14 Pro Max",
    "iPhone15,4": "iPhone 15",
    "iPhone15,5": "iPhone 15 Plus",
    "iPhone16,1": "iPhone 15 Pro",
    "iPhone16,2": "iPhone 15 Pro Max",
    "iPhone17,1": "iPhone 16 Pro",
    "iPhone17,2": "iPhone 16 Pro Max",
    "iPhone17,3": "iPhone 16",
    "iPhone17,4": "iPhone 16 Plus",
    "iPhone17,5": "iPhone 16e",
    "iPhone18,1": "iPhone 17 Pro",
    "iPhone18,2": "iPhone 17 Pro Max",
    "iPhone18,3": "iPhone 17",
    "iPhone18,4": "iPhone 17 Air",
}


def friendly_model_name(product_type: str) -> str:
    return PRODUCT_TYPE_NAMES.get(product_type, product_type)


async def list_connected_devices() -> list[dict[str, Any]]:
    """Return metadata, storage usage, and backup encryption state for all USB-connected iOS devices."""
    mux_devices = await usbmux.list_devices()
    # Prefer USB connections and deduplicate by serial
    usb_first = sorted(mux_devices, key=lambda d: 0 if d.connection_type == "USB" else 1)
    seen_serials: set[str] = set()
    results: list[dict[str, Any]] = []

    for dev in usb_first:
        if dev.serial in seen_serials:
            continue
        seen_serials.add(dev.serial)
        try:
            async with await create_using_usbmux(
                serial=dev.serial,
                connection_type=dev.connection_type,
                autopair=True,
            ) as lockdown:
                vals = lockdown.all_values or {}
                product_type = str(vals.get("ProductType") or "Unknown")

                disk_usage: dict[str, Any] = {}
                try:
                    raw_disk = await lockdown.get_value("com.apple.disk_usage")
                    if isinstance(raw_disk, dict):
                        disk_usage = raw_disk
                except Exception:
                    pass

                will_encrypt = False
                try:
                    will_encrypt = bool(
                        await lockdown.get_value("com.apple.mobile.backup", "WillEncrypt")
                    )
                except Exception:
                    pass

                find_my_enabled: Optional[bool] = None
                try:
                    fmip = await lockdown.get_value("com.apple.fmip", "IsAssociated")
                    if fmip is not None:
                        find_my_enabled = bool(fmip)
                except Exception:
                    pass

                total_data = int(disk_usage.get("TotalDataCapacity") or 0)
                # AmountDataAvailable reflects actual non-purgeable free space on modern iOS;
                # TotalDataAvailable often over-reports by tens of GB due to APFS purgeable/System Data.
                if "AmountDataAvailable" in disk_usage and disk_usage.get("AmountDataAvailable") is not None:
                    avail_data = int(disk_usage.get("AmountDataAvailable") or 0)
                else:
                    avail_data = int(disk_usage.get("TotalDataAvailable") or 0)
                used_data = max(0, total_data - avail_data)

                activation_state = str(vals.get("ActivationState") or "Unknown")
                try:
                    mac_free_bytes = int(shutil.disk_usage(Path.home()).free)
                except OSError:
                    mac_free_bytes = 0

                results.append({
                    "udid": str(lockdown.udid or dev.serial),
                    "connection_type": str(dev.connection_type),
                    "device_name": str(vals.get("DeviceName") or "iPhone"),
                    "product_type": product_type,
                    "model_name": friendly_model_name(product_type),
                    "product_version": str(vals.get("ProductVersion") or "Unknown"),
                    "build_version": str(vals.get("BuildVersion") or ""),
                    "serial_number": str(vals.get("SerialNumber") or ""),
                    "total_data_bytes": total_data,
                    "available_data_bytes": avail_data,
                    "used_data_bytes": used_data,
                    "will_encrypt": will_encrypt,
                    "find_my_enabled": find_my_enabled,
                    "activation_state": activation_state,
                    "mac_free_bytes": mac_free_bytes,
                })
        except Exception as exc:
            results.append({
                "udid": str(dev.serial),
                "connection_type": str(dev.connection_type),
                "device_name": "Locked / Untrusted iPhone",
                "product_type": "Unknown",
                "model_name": "Unlock & Tap Trust on iPhone",
                "product_version": "Unknown",
                "build_version": "",
                "serial_number": "",
                "total_data_bytes": 0,
                "available_data_bytes": 0,
                "used_data_bytes": 0,
                "will_encrypt": False,
                "find_my_enabled": None,
                "activation_state": "Locked",
                "mac_free_bytes": 0,
                "error": str(exc),
            })

    return results


async def set_backup_encryption(
    udid: str,
    new_password: str,
    old_password: str = "",
    status_callback: Optional[Callable[[str], None]] = None,
) -> dict[str, Any]:
    """Enable, change, or disable encrypted local backups on the connected iPhone.

    On iOS 13+, the iPhone prompts for the device passcode on screen to authorize
    enabling or changing backup encryption.
    """
    if status_callback:
        status_callback(
            "Connecting to iPhone — please unlock your iPhone and enter your device passcode if prompted..."
        )
    async with await create_using_usbmux(serial=udid, autopair=True) as lockdown:
        async with Mobilebackup2Service(lockdown) as mb2:
            with tempfile.TemporaryDirectory(prefix="slicer-pw-") as tmpdir:
                await mb2.change_password(
                    backup_directory=Path(tmpdir),
                    old=old_password,
                    new=new_password,
                )
            will_encrypt = await mb2.get_will_encrypt()
            return {"udid": str(lockdown.udid), "will_encrypt": will_encrypt}


async def create_device_backup(
    udid: str,
    backup_root: Path,
    full: bool = True,
    progress_callback: Optional[Callable[[float, str], None]] = None,
) -> dict[str, Any]:
    """Create a complete local MobileBackup2 backup under ``backup_root/<udid>``."""
    backup_root = backup_root.resolve()
    backup_root.mkdir(parents=True, exist_ok=True)

    if progress_callback:
        progress_callback(
            0.0,
            "Connecting to iPhone... Unlock your iPhone and enter your passcode on screen if prompted.",
        )

    last_reported = -1.0

    def on_progress(pct: Any) -> None:
        nonlocal last_reported
        try:
            val = float(pct)
        except (TypeError, ValueError):
            return
        if val - last_reported >= 0.5 or val >= 100.0:
            last_reported = val
            if progress_callback:
                progress_callback(val, f"Backing up iPhone ({val:.1f}%)...")

    async with await create_using_usbmux(serial=udid, autopair=True) as lockdown:
        async with Mobilebackup2Service(lockdown) as mb2:
            will_encrypt = await mb2.get_will_encrypt()
            await mb2.backup(
                full=full,
                backup_directory=backup_root,
                progress_callback=on_progress,
            )
            device_dir = backup_root / str(lockdown.udid)
            if progress_callback:
                progress_callback(100.0, f"Backup complete: {device_dir}")
            return {
                "udid": str(lockdown.udid),
                "backup_dir": str(device_dir),
                "is_encrypted": will_encrypt,
            }


class SlicerMobilebackup2Service(Mobilebackup2Service):
    """Mobilebackup2Service subclass that explicitly passes RestorePreserveCameraRoll.

    pymobiledevice3's stock restore() omits RestorePreserveCameraRoll from the MobileBackup2
    options dictionary, causing BackupAgent2 on iOS to wipe /Media/DCIM whenever a partial
    backup does not contain CameraRollDomain.
    """

    async def restore_with_camera_roll_option(
        self,
        backup_directory: Path,
        source: str,
        system: bool = False,
        reboot: bool = True,
        copy: bool = False,
        settings: bool = True,
        remove: bool = False,
        preserve_camera_roll: bool = True,
        password: str = "",
        progress_callback: Callable[[Any], None] = lambda x: None,
        skip_apps: bool = False,
    ) -> None:
        self._assert_backup_exists(backup_directory, source)
        async with (
            self.device_link(backup_directory) as dl,
            NotificationProxyService(self.lockdown) as notification_proxy,
            AfcService(self.lockdown) as afc,
            self._backup_lock(afc, notification_proxy),
        ):
            manifest_plist_path = backup_directory / source / "Manifest.plist"
            manifest = plistlib.loads(manifest_plist_path.read_bytes())
            is_encrypted = bool(manifest.get("IsEncrypted", False))
            options: dict[str, Any] = {
                "RestoreShouldReboot": reboot,
                "RestoreDontCopyBackup": not copy,
                "RestorePreserveSettings": settings,
                "RestoreSystemFiles": system,
                "RemoveItemsNotRestored": remove,
                "RestorePreserveCameraRoll": preserve_camera_roll,
            }
            if is_encrypted:
                if not password:
                    raise ValueError("Backup is encrypted; backup password is required for restore.")
                options["Password"] = password
            await dl.send_process_message({
                "MessageName": "Restore",
                "TargetIdentifier": self.lockdown.udid,
                "SourceIdentifier": source,
                "Options": options,
            })

            applications = None
            if not skip_apps:
                info_plist_path = backup_directory / source / "Info.plist"
                applications = plistlib.loads(info_plist_path.read_bytes()).get("Applications")
            await self._request_app_reinstall(afc, applications)

            await dl.dl_loop(progress_callback)


def _backup_contains_camera_roll(backup_dir: Path, password: str) -> bool:
    """Return True if the backup's Manifest.db contains any CameraRollDomain files."""
    try:
        with open_decrypted_manifest_db(backup_dir, password=password or None) as (sqlite_path, _, _):
            with closing(sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)) as conn:
                row = conn.execute(
                    "SELECT 1 FROM Files WHERE domain = 'CameraRollDomain' AND flags = 1 LIMIT 1"
                ).fetchone()
                return row is not None
    except Exception:
        return False


def _detect_restore_flags(backup_dir: Path) -> tuple[bool, bool]:
    """Inspect backup metadata to choose safe defaults for ``(system, skip_apps)``.

    Returns:
      - ``system``: True when encrypted or when SystemPreferences/Keychain are likely present
      - ``skip_apps``: True when Info.plist has no selected Applications to reinstall
    """
    skip_apps = True
    info_path = backup_dir / "Info.plist"
    if info_path.is_file():
        try:
            info = plistlib.loads(info_path.read_bytes())
            apps = info.get("Applications")
            if isinstance(apps, dict) and len(apps) > 0:
                skip_apps = False
        except Exception:
            pass

    is_encrypted = False
    manifest_path = backup_dir / "Manifest.plist"
    if manifest_path.is_file():
        try:
            manifest = plistlib.loads(manifest_path.read_bytes())
            is_encrypted = bool(manifest.get("IsEncrypted", False))
        except Exception:
            pass

    return is_encrypted, skip_apps


async def restore_pruned_backup(
    udid: str,
    backup_dir: Path,
    password: str = "",
    system: Optional[bool] = None,
    settings: bool = True,
    remove: bool = False,
    copy: bool = False,
    reboot: bool = True,
    skip_apps: Optional[bool] = None,
    preserve_camera_roll: Optional[bool] = None,
    progress_callback: Optional[Callable[[float, str], None]] = None,
) -> dict[str, Any]:
    """Push a pruned (or full) backup to the connected iPhone via MobileBackup2.

    For a clean-slate pruned restore onto a freshly erased iPhone:
      - ``copy=False`` sets ``RestoreDontCopyBackup=True`` (streams directly without staging a duplicate).
      - ``remove=False`` sets ``RemoveItemsNotRestored=False`` (additive partial restore).
      - ``preserve_camera_roll=True`` (auto-enabled when CameraRollDomain is NOT in the backup)
        prevents BackupAgent2 from wiping /Media/DCIM during partial restores.
      - ``system=True`` allows KeychainDomain & SystemPreferencesDomain (Wi-Fi/Bluetooth) to apply.
      - ``skip_apps=True`` (when 0 third-party apps were selected) prevents unwanted App Store re-downloads.
    """
    backup_dir = backup_dir.resolve()
    if not (backup_dir / "Manifest.plist").is_file() or not (backup_dir / "Manifest.db").is_file():
        raise FileNotFoundError(f"Not a valid backup directory: {backup_dir}")

    detected_system, detected_skip_apps = _detect_restore_flags(backup_dir)
    use_system = detected_system if system is None else system
    use_skip_apps = detected_skip_apps if skip_apps is None else skip_apps
    if preserve_camera_roll is None:
        use_preserve_camera_roll = not _backup_contains_camera_roll(backup_dir, password)
    else:
        use_preserve_camera_roll = preserve_camera_roll

    parent_dir = backup_dir.parent
    source_folder_name = backup_dir.name

    if progress_callback:
        progress_callback(
            0.0,
            f"Starting MobileBackup2 restore (system={use_system}, preserve_settings={settings}, "
            f"preserve_camera_roll={use_preserve_camera_roll}, remove={remove}, copy={copy}, skip_apps={use_skip_apps})...",
        )

    last_reported = -1.0

    def on_progress(pct: Any) -> None:
        nonlocal last_reported
        try:
            val = float(pct)
        except (TypeError, ValueError):
            return
        if val - last_reported >= 0.5 or val >= 100.0:
            last_reported = val
            if progress_callback:
                progress_callback(val, f"Restoring selected data to iPhone ({val:.1f}%)...")

    async with await create_using_usbmux(serial=udid, autopair=True) as lockdown:
        vals = lockdown.all_values or {}
        activation_state = str(vals.get("ActivationState") or "")
        if activation_state == "Unactivated":
            raise RuntimeError(
                "Your iPhone is currently on the Setup/Activation screen or locked after restart. "
                "Finish tapping through to the unlocked Home Screen, replug USB-C, and tap Trust before restoring."
            )

        device_ios = str(vals.get("ProductVersion") or "")
        try:
            manifest_data = plistlib.loads((backup_dir / "Manifest.plist").read_bytes())
            backup_ios = str(manifest_data.get("Lockdown", {}).get("ProductVersion") or "")
            if device_ios and backup_ios and Version(device_ios) < Version(backup_ios):
                raise RuntimeError(
                    f"iOS version mismatch: this backup is from iOS {backup_ios}, which cannot be restored "
                    f"onto an older iOS {device_ios} device. Update your iPhone to iOS {backup_ios}+ first."
                )
        except InvalidVersion:
            pass

        try:
            fmip = await lockdown.get_value("com.apple.fmip", "IsAssociated")
            if fmip is True:
                raise RuntimeError(
                    "Find My iPhone is currently ON. Turn off Find My iPhone in Settings → [Your Name] → Find My "
                    "(disable Stolen Device Protection under Face ID & Passcode first if prompted), then retry."
                )
        except RuntimeError:
            raise
        except Exception:
            pass

        async with SlicerMobilebackup2Service(lockdown) as mb2:
            await mb2.restore_with_camera_roll_option(
                backup_directory=parent_dir,
                source=source_folder_name,
                system=use_system,
                reboot=reboot,
                copy=copy,
                settings=settings,
                remove=remove,
                preserve_camera_roll=use_preserve_camera_roll,
                password=password,
                progress_callback=on_progress,
                skip_apps=use_skip_apps,
            )

    if progress_callback:
        progress_callback(
            100.0,
            "Restore stream complete! Your iPhone will reboot. If prompted with Partial Setup, tap 'Continue with Partial Setup'.",
        )

    return {
        "udid": udid,
        "backup_dir": str(backup_dir),
        "options": {
            "system": use_system,
            "settings": settings,
            "preserve_camera_roll": use_preserve_camera_roll,
            "remove": remove,
            "copy": copy,
            "reboot": reboot,
            "skip_apps": use_skip_apps,
        },
    }
