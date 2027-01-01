"""iOS backup Manifest.db / Manifest.plist analyzer and selective slice definitions."""

from __future__ import annotations

import plistlib
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from .crypto import open_decrypted_manifest_with_keybag
from .messages_cleaner import analyze_imessage_media

# Apple's default local Finder/iTunes backup directory on macOS
DEFAULT_MACOS_BACKUP_ROOT = Path.home() / "Library" / "Application Support" / "MobileSync" / "Backup"


@dataclass(frozen=True)
class SliceDefinition:
    """A high-level user-selectable slice of an iOS backup."""

    id: str
    title: str
    subtitle: str
    icon: str
    default_selected: bool
    requires_encryption: bool
    matcher: Callable[[str, str], bool]
    notes: str = ""
    recommended_with: tuple[str, ...] = ()


def _path_is_or_under(relative_path: str, prefix: str) -> bool:
    clean = prefix.rstrip("/")
    return relative_path == clean or relative_path.startswith(f"{clean}/")


def _match_photos(domain: str, rel: str, include_thumbnails: bool = False) -> bool:
    if domain != "CameraRollDomain":
        return False
    if not rel:
        return True
    if _path_is_or_under(rel, "Media/DCIM"):
        return True
    if _path_is_or_under(rel, "Media/PhotoData/Photos.sqlite") or rel in (
        "Media/PhotoData/Photos.sqlite",
        "Media/PhotoData/Photos.sqlite-wal",
        "Media/PhotoData/Photos.sqlite-shm",
        "Media/PhotoData/Photos.sqlite-journal",
        "Media/PhotoData/PhotosAux.sqlite",
        "Media/PhotoData/PhotosAux.sqlite-wal",
        "Media/PhotoData/PhotosAux.sqlite-shm",
        "Media/PhotoData/misc/DCIM_APPLE.plist",
    ):
        return True
    for keep_dir in (
        "Media/PhotoData/Mutations",
        "Media/PhotoData/Metadata",
        "Media/PhotoData/CPLAssets",
        "Media/PhotoData/AlbumsMetadata",
        "Media/PhotoData/Memories",
        "Media/PhotoData/Sync",
        "Media/PhotoData/misc",
        "Media/PhotoData/Private",
    ):
        if _path_is_or_under(rel, keep_dir):
            return True
    if include_thumbnails and _path_is_or_under(rel, "Media/PhotoData/Thumbnails"):
        return True
    return False


def _match_messages(domain: str, rel: str) -> bool:
    if domain == "HomeDomain" and _path_is_or_under(rel, "Library/SMS"):
        return True
    if domain == "MediaDomain" and _path_is_or_under(rel, "Library/SMS"):
        return True
    if domain == "AppDomain-com.apple.MobileSMS":
        return True
    if domain.startswith("AppDomainGroup-group.com.apple.messages") or domain.startswith(
        "SysSharedContainerDomain-systemgroup.com.apple.messages"
    ):
        return True
    return False


def _match_keychain(domain: str, rel: str) -> bool:
    return domain == "KeychainDomain"


def _match_wifi_bluetooth(domain: str, rel: str) -> bool:
    if domain == "SystemPreferencesDomain":
        lower = rel.lower()
        return any(
            token in lower
            for token in (
                "com.apple.wifi",
                "com.apple.network",
                "com.apple.mobilebluetooth",
                "com.apple.bluetooth",
                "preferences.plist",
            )
        )
    if domain == "HomeDomain":
        lower = rel.lower()
        return (
            _path_is_or_under(rel, "Library/Preferences")
            and any(token in lower for token in ("com.apple.wifi", "com.apple.bluetooth"))
        )
    return False


def _match_contacts(domain: str, rel: str) -> bool:
    if domain == "HomeDomain" and _path_is_or_under(rel, "Library/AddressBook"):
        return True
    if domain.startswith("AppDomainGroup-group.com.apple.contacts"):
        return True
    return False


def _match_call_history(domain: str, rel: str) -> bool:
    return domain == "HomeDomain" and (
        _path_is_or_under(rel, "Library/CallHistoryDB")
        or _path_is_or_under(rel, "Library/Voicemail")
    )


def _match_health(domain: str, rel: str) -> bool:
    return domain == "HealthDomain" or (
        domain == "HomeDomain" and _path_is_or_under(rel, "Library/Health")
    )


def _match_calendars_reminders(domain: str, rel: str) -> bool:
    if domain == "HomeDomain" and (
        _path_is_or_under(rel, "Library/Calendar")
        or _path_is_or_under(rel, "Library/Reminders")
    ):
        return True
    if domain.startswith("AppDomainGroup-group.com.apple.reminders") or domain.startswith(
        "AppDomainGroup-group.com.apple.calendar"
    ):
        return True
    return False


def _match_notes(domain: str, rel: str) -> bool:
    if domain == "HomeDomain" and _path_is_or_under(rel, "Library/Notes"):
        return True
    if domain.startswith("AppDomainGroup-group.com.apple.notes") or domain == "AppDomain-com.apple.mobilenotes":
        return True
    return False


def _match_voice_memos(domain: str, rel: str) -> bool:
    if domain == "MediaDomain" and _path_is_or_under(rel, "Media/Recordings"):
        return True
    if domain.startswith("AppDomainGroup-group.com.apple.VoiceMemos") or domain == "AppDomain-com.apple.VoiceMemos":
        return True
    return False


def _match_safari(domain: str, rel: str) -> bool:
    if domain == "HomeDomain" and _path_is_or_under(rel, "Library/Safari"):
        return True
    if domain == "AppDomain-com.apple.mobilesafari":
        return True
    return False


def _match_wallet(domain: str, rel: str) -> bool:
    return domain == "HomeDomain" and _path_is_or_under(rel, "Library/Passes")


def _match_layout_settings(domain: str, rel: str) -> bool:
    low_rel = rel.lower()
    # Never carry over PosterBoard / PaperBoard / wallpaper / Focus state — partial restores of
    # those files can deadlock PRBPosterExtensionDataStore and freeze Add New Wallpaper.
    if any(tok in low_rel for tok in ("posterboard", "paperboard", "wallpaper", "lockbackground", "donotdisturb", "focus")):
        return False

    if domain == "HomeDomain":
        if _path_is_or_under(rel, "Library/SpringBoard"):
            return "iconstate" in low_rel
        for prefix in (
            "Library/Preferences",
            "Library/BulletinBoard",
            "Library/UserNotifications",
            "Library/ControlCenter",
            "Library/Keyboard",
            "Library/ConfigurationProfiles",
        ):
            if _path_is_or_under(rel, prefix):
                return True
        return False
    if domain == "SystemPreferencesDomain":
        return True
    return False


SLICE_DEFINITIONS: tuple[SliceDefinition, ...] = (
    SliceDefinition(
        id="photos",
        title="Photos & Videos",
        subtitle="Camera Roll (DCIM), Photos.sqlite database, non-destructive edits, albums & metadata",
        icon="photo.on.rectangle.angled",
        default_selected=True,
        requires_encryption=False,
        matcher=lambda d, r: _match_photos(d, r, include_thumbnails=False),
        notes="Excludes regenerable PhotoData/Thumbnails caches by default so iOS rebuilds clean thumbnails.",
    ),
    SliceDefinition(
        id="messages",
        title="Messages (SMS & iMessage)",
        subtitle="Full sms.db conversation history, attachments, stickers & drafts",
        icon="message.fill",
        default_selected=True,
        requires_encryption=False,
        matcher=_match_messages,
    ),
    SliceDefinition(
        id="keychain",
        title="Keychain & Saved Passwords",
        subtitle="Apple Passwords / Keychain, Wi-Fi passkeys, mail & app credentials",
        icon="key.fill",
        default_selected=True,
        requires_encryption=True,
        matcher=_match_keychain,
        notes="Requires an encrypted local backup. Hardware-bound ThisDeviceOnly items stay tied to the same iPhone.",
        recommended_with=("wifi_bluetooth",),
    ),
    SliceDefinition(
        id="wifi_bluetooth",
        title="Wi-Fi Networks & Bluetooth",
        subtitle="Saved Wi-Fi SSIDs, known-network preferences & Bluetooth pairings",
        icon="wifi",
        default_selected=True,
        requires_encryption=False,
        matcher=_match_wifi_bluetooth,
        notes="Keep Keychain enabled alongside this slice so saved Wi-Fi passwords transfer too.",
        recommended_with=("keychain",),
    ),
    SliceDefinition(
        id="contacts",
        title="Contacts",
        subtitle="Local AddressBook database (skip if all contacts sync via iCloud)",
        icon="person.crop.circle.fill",
        default_selected=True,
        requires_encryption=False,
        matcher=_match_contacts,
    ),
    SliceDefinition(
        id="call_history",
        title="Call History & Voicemail",
        subtitle="Recent calls log and downloaded visual voicemails",
        icon="phone.fill",
        default_selected=False,
        requires_encryption=False,
        matcher=_match_call_history,
    ),
    SliceDefinition(
        id="health",
        title="Health & Fitness",
        subtitle="Apple Health & Activity history (encrypted backups only)",
        icon="heart.fill",
        default_selected=False,
        requires_encryption=True,
        matcher=_match_health,
    ),
    SliceDefinition(
        id="calendars_reminders",
        title="Calendars & Reminders",
        subtitle="Local calendar events and reminders",
        icon="calendar",
        default_selected=False,
        requires_encryption=False,
        matcher=_match_calendars_reminders,
    ),
    SliceDefinition(
        id="notes",
        title="Notes (Local)",
        subtitle="On-My-iPhone notes (skip if your Notes sync via iCloud)",
        icon="note.text",
        default_selected=False,
        requires_encryption=False,
        matcher=_match_notes,
    ),
    SliceDefinition(
        id="voice_memos",
        title="Voice Memos",
        subtitle="Audio recordings stored locally",
        icon="waveform",
        default_selected=False,
        requires_encryption=False,
        matcher=_match_voice_memos,
    ),
    SliceDefinition(
        id="safari",
        title="Safari Bookmarks & Tabs",
        subtitle="Bookmarks, Reading List, and open Safari tabs",
        icon="safari.fill",
        default_selected=False,
        requires_encryption=False,
        matcher=_match_safari,
    ),
    SliceDefinition(
        id="wallet",
        title="Wallet Passes",
        subtitle="Boarding passes, tickets, and loyalty cards (payment cards re-verify via Apple Pay)",
        icon="wallet.pass.fill",
        default_selected=False,
        requires_encryption=False,
        matcher=_match_wallet,
    ),
    SliceDefinition(
        id="layout_settings",
        title="Home Screen Layout, Widgets & iOS Settings",
        subtitle="App icon locations, folders, dock, widgets, Control Center & preferences (excludes PosterBoard wallpapers to avoid lockups)",
        icon="apps.iphone",
        default_selected=False,
        requires_encryption=False,
        matcher=_match_layout_settings,
        notes="Leave unchecked for a pure fresh start; check to preserve or restore your exact app layout and iOS settings.",
    ),
)

SLICE_BY_ID: dict[str, SliceDefinition] = {s.id: s for s in SLICE_DEFINITIONS}

# Built-in Apple apps that belong to core slices rather than the third-party app picker
CORE_APPLE_APP_PREFIXES = (
    "com.apple.MobileSMS",
    "com.apple.mobilenotes",
    "com.apple.mobilesafari",
    "com.apple.VoiceMemos",
)


def parse_mbfile_metadata(file_blob: Optional[bytes]) -> dict[str, Any]:
    """Decode the NSKeyedArchiver MBFile plist stored in Manifest.db's ``Files.file`` column."""
    if not file_blob:
        return {}
    try:
        archived = plistlib.loads(file_blob)
    except Exception:
        return {}

    objects = archived.get("$objects")
    top = archived.get("$top")
    if not isinstance(objects, list) or not isinstance(top, dict):
        return {}

    root_ref = top.get("root")
    if not isinstance(root_ref, plistlib.UID):
        return {}

    root_obj = objects[root_ref.data]
    if not isinstance(root_obj, dict):
        return {}

    def resolve(val: Any) -> Any:
        if isinstance(val, plistlib.UID):
            target = objects[val.data]
            if target == "$null":
                return None
            return target
        return val

    result: dict[str, Any] = {}
    for key in (
        "Size",
        "Mode",
        "LastModified",
        "Birth",
        "ProtectionClass",
        "RelativePath",
        "Flags",
        "UserID",
        "GroupID",
    ):
        if key in root_obj:
            result[key] = resolve(root_obj[key])
    return result


def extract_app_display_names(backup_dir: Path) -> dict[str, str]:
    """Read friendly display names for installed apps from Info.plist / Manifest.plist."""
    names: dict[str, str] = {}
    info_path = backup_dir / "Info.plist"
    if info_path.is_file():
        try:
            info = plistlib.loads(info_path.read_bytes())
            apps = info.get("Applications", {})
            if isinstance(apps, dict):
                for bundle_id, entry in apps.items():
                    if not isinstance(entry, dict):
                        continue
                    meta_blob = entry.get("iTunesMetadata")
                    if isinstance(meta_blob, bytes):
                        try:
                            meta = plistlib.loads(meta_blob)
                            name = (
                                meta.get("itemName")
                                or meta.get("playlistName")
                                or meta.get("bundleDisplayName")
                            )
                            if isinstance(name, str) and name.strip():
                                names[bundle_id] = name.strip()
                        except Exception:
                            pass
        except Exception:
            pass

    manifest_path = backup_dir / "Manifest.plist"
    if manifest_path.is_file():
        try:
            manifest = plistlib.loads(manifest_path.read_bytes())
            apps = manifest.get("Applications", {})
            if isinstance(apps, dict):
                for bundle_id, entry in apps.items():
                    if bundle_id in names or not isinstance(entry, dict):
                        continue
                    for key in ("CFBundleDisplayName", "CFBundleName"):
                        val = entry.get(key)
                        if isinstance(val, str) and val.strip():
                            names[bundle_id] = val.strip()
                            break
        except Exception:
            pass
    return names


def extract_bundle_id_from_domain(domain: str) -> Optional[str]:
    """Return the app bundle ID if ``domain`` is an AppDomain-* or AppDomainPlugin-*."""
    if domain.startswith("AppDomain-"):
        return domain[len("AppDomain-") :]
    if domain.startswith("AppDomainPlugin-"):
        # Plugins typically have bundle IDs like com.foo.app.NotificationExtension
        return domain[len("AppDomainPlugin-") :]
    return None


def match_app_domain(domain: str, selected_apps: set[str]) -> Optional[str]:
    """Return the matched selected bundle ID if ``domain`` belongs to any selected app."""
    if not selected_apps:
        return None
    if domain.startswith("AppDomain-"):
        bid = domain[len("AppDomain-") :]
        return bid if bid in selected_apps else None
    if domain.startswith("AppDomainPlugin-"):
        plugin_id = domain[len("AppDomainPlugin-") :]
        for bid in selected_apps:
            if plugin_id == bid or plugin_id.startswith(f"{bid}."):
                return bid
    if domain.startswith("AppDomainGroup-"):
        group_id = domain[len("AppDomainGroup-") :]
        for bid in selected_apps:
            if group_id == f"group.{bid}" or group_id.startswith(f"group.{bid}."):
                return bid
    return None


def read_backup_summary(backup_dir: Path) -> dict[str, Any]:
    """Read lightweight metadata about a backup directory without decrypting Manifest.db."""
    info_path = backup_dir / "Info.plist"
    manifest_path = backup_dir / "Manifest.plist"
    status_path = backup_dir / "Status.plist"

    info: dict[str, Any] = {}
    manifest: dict[str, Any] = {}
    status: dict[str, Any] = {}

    if info_path.is_file():
        info = plistlib.loads(info_path.read_bytes())
    if manifest_path.is_file():
        manifest = plistlib.loads(manifest_path.read_bytes())
    if status_path.is_file():
        status = plistlib.loads(status_path.read_bytes())

    lockdown = manifest.get("Lockdown", {}) if isinstance(manifest.get("Lockdown"), dict) else {}
    last_date = info.get("Last Backup Date") or manifest.get("Date") or status.get("Date")
    last_date_iso = last_date.isoformat() if isinstance(last_date, datetime) else None

    return {
        "path": str(backup_dir),
        "udid": info.get("Target Identifier") or backup_dir.name,
        "device_name": info.get("Device Name") or lockdown.get("DeviceName") or backup_dir.name,
        "product_type": info.get("Product Type") or lockdown.get("ProductType") or "Unknown",
        "product_version": info.get("Product Version") or lockdown.get("ProductVersion") or "Unknown",
        "build_version": info.get("Build Version") or lockdown.get("BuildVersion") or "",
        "serial_number": info.get("Serial Number") or lockdown.get("SerialNumber") or "",
        "is_encrypted": bool(manifest.get("IsEncrypted", False)),
        "snapshot_state": status.get("SnapshotState", "unknown"),
        "last_backup_date": last_date_iso,
        "has_manifest_db": (backup_dir / "Manifest.db").is_file(),
    }


def _is_pruned_backup_path(resolved: Path) -> bool:
    return (
        "SlimRestore-Output" in resolved.parts
        or "iPhoneBackupSlicer-Output" in resolved.parts
        or any(p.startswith("sliced-") for p in resolved.parts)
    )


def discover_local_backups(extra_roots: Optional[list[Path]] = None) -> list[dict[str, Any]]:
    """Find iOS backups (1 or 2 levels deep) in mobile backup roots and sliced output roots."""
    roots = [DEFAULT_MACOS_BACKUP_ROOT]
    if extra_roots:
        roots.extend(extra_roots)

    seen: set[Path] = set()
    backups: list[dict[str, Any]] = []

    def _try_add(candidate: Path) -> None:
        resolved = candidate.resolve()
        if resolved in seen:
            return
        if (candidate / "Manifest.plist").is_file() and (candidate / "Manifest.db").is_file():
            seen.add(resolved)
            try:
                summary = read_backup_summary(candidate)
                summary["is_pruned"] = _is_pruned_backup_path(resolved)
                backups.append(summary)
            except Exception:
                pass

    for root in roots:
        if not root.is_dir():
            continue
        try:
            children = list(root.iterdir())
        except PermissionError:
            continue
        for child in children:
            if not child.is_dir():
                continue
            if (child / "Manifest.plist").is_file() and (child / "Manifest.db").is_file():
                _try_add(child)
            else:
                try:
                    grandchildren = list(child.iterdir())
                except PermissionError:
                    continue
                for grandchild in grandchildren:
                    if grandchild.is_dir():
                        _try_add(grandchild)

    backups.sort(key=lambda item: item.get("last_backup_date") or "", reverse=True)
    return backups


@dataclass
class CategoryStats:
    id: str
    title: str
    subtitle: str
    icon: str
    default_selected: bool
    requires_encryption: bool
    notes: str
    recommended_with: list[str]
    file_count: int = 0
    total_bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "subtitle": self.subtitle,
            "icon": self.icon,
            "default_selected": self.default_selected,
            "requires_encryption": self.requires_encryption,
            "notes": self.notes,
            "recommended_with": self.recommended_with,
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
        }


@dataclass
class AppStats:
    bundle_id: str
    display_name: str
    file_count: int = 0
    total_bytes: int = 0
    domains: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bundle_id": self.bundle_id,
            "display_name": self.display_name,
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
            "domains": sorted(self.domains),
        }


def analyze_backup(
    backup_dir: Path,
    password: Optional[str] = None,
    include_photo_thumbnails: bool = False,
) -> dict[str, Any]:
    """Analyze every row in Manifest.db and return storage breakdowns by slice and app."""
    summary = read_backup_summary(backup_dir)
    app_names = extract_app_display_names(backup_dir)

    slice_stats: dict[str, CategoryStats] = {
        s.id: CategoryStats(
            id=s.id,
            title=s.title,
            subtitle=s.subtitle,
            icon=s.icon,
            default_selected=s.default_selected,
            requires_encryption=s.requires_encryption,
            notes=s.notes,
            recommended_with=list(s.recommended_with),
        )
        for s in SLICE_DEFINITIONS
    }

    app_stats: dict[str, AppStats] = {}
    excluded_files = 0
    excluded_bytes = 0
    total_files = 0
    total_bytes = 0
    domain_bytes: dict[str, int] = {}

    # Known app bundle IDs from Info.plist / Manifest.plist so AppDomainGroup-* can map back
    known_apps: set[str] = set(app_names.keys())
    media_sms_file_sizes: dict[str, int] = {}
    imessage_media: Optional[dict[str, Any]] = None

    with open_decrypted_manifest_with_keybag(backup_dir, password=password) as (
        sqlite_path,
        is_encrypted,
        _,
        keybag,
    ):
        with closing(sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)) as conn:
            # First quick pass to gather all AppDomain-* bundle IDs
            for (dom,) in conn.execute("SELECT DISTINCT domain FROM Files"):
                if dom.startswith("AppDomain-"):
                    bid = dom[len("AppDomain-") :]
                    if bid not in CORE_APPLE_APP_PREFIXES:
                        known_apps.add(bid)

            cursor = conn.execute("SELECT fileID, domain, relativePath, flags, file FROM Files")
            for _file_id, domain, rel_path, flags, file_blob in cursor:
                rel_path = rel_path or ""
                # Only count regular files (flags == 1) toward byte totals & file counts
                if flags != 1:
                    continue

                meta = parse_mbfile_metadata(file_blob)
                size = int(meta.get("Size") or 0)
                total_files += 1
                total_bytes += size
                domain_bytes[domain] = domain_bytes.get(domain, 0) + size
                if domain == "MediaDomain" and rel_path.startswith("Library/SMS/"):
                    media_sms_file_sizes[rel_path] = size

                # Match core slices in priority order
                matched_slice: Optional[str] = None
                for s in SLICE_DEFINITIONS:
                    if s.id == "photos":
                        is_match = _match_photos(domain, rel_path, include_thumbnails=include_photo_thumbnails)
                    else:
                        is_match = s.matcher(domain, rel_path)
                    if is_match:
                        matched_slice = s.id
                        break

                if matched_slice is not None:
                    st = slice_stats[matched_slice]
                    st.file_count += 1
                    st.total_bytes += size
                    continue

                # Check third-party app domains
                matched_app = match_app_domain(domain, known_apps)
                if matched_app is not None and matched_app not in CORE_APPLE_APP_PREFIXES:
                    if matched_app not in app_stats:
                        app_stats[matched_app] = AppStats(
                            bundle_id=matched_app,
                            display_name=app_names.get(matched_app, matched_app),
                        )
                    ast = app_stats[matched_app]
                    ast.file_count += 1
                    ast.total_bytes += size
                    ast.domains.add(domain)
                    continue

                excluded_files += 1
                excluded_bytes += size

            try:
                imessage_media = analyze_imessage_media(
                    backup_dir=backup_dir,
                    manifest_conn=conn,
                    is_encrypted=is_encrypted,
                    keybag=keybag,
                    manifest_file_sizes=media_sms_file_sizes,
                )
            except Exception:
                imessage_media = None

    apps_sorted = sorted(app_stats.values(), key=lambda a: a.total_bytes, reverse=True)
    top_domains = sorted(domain_bytes.items(), key=lambda kv: kv[1], reverse=True)[:15]

    return {
        "summary": summary,
        "total_files": total_files,
        "total_bytes": total_bytes,
        "slices": [slice_stats[s.id].to_dict() for s in SLICE_DEFINITIONS],
        "apps": [a.to_dict() for a in apps_sorted],
        "system_bloat": {
            "file_count": excluded_files,
            "total_bytes": excluded_bytes,
        },
        "top_domains": [{"domain": d, "total_bytes": b} for d, b in top_domains],
        "imessage_media": imessage_media,
    }
