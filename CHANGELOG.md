# Changelog

All notable changes to **iPhone Backup Slicer** are documented in this file.

## [0.2.5] - 2026-12-24

### Improved
- **Third-Party Apps Select All / Deselect All** (`app/Sources/ContentView.swift`, `app/Sources/AppState.swift`): Added 1-click *Select All* and *Deselect All* buttons, a live selected-count badge, and switched to `LazyVStack` with no 80-app cap so all installed apps can be selected cleanly.
- **Unclipped Quick Preset buttons + rich tooltips**: Split Quick Presets into two clean non-truncating rows with `.fixedSize` and detailed hover tooltips describing exactly what each preset includes and excludes.

## [0.2.4] - 2026-12-24

### Fixed
- **Hardened `layout_settings` filter** (`backend/slicer/manifest.py`): Explicitly filters out any `*PosterBoard*`, `*PaperBoard*`, `*wallpaper*`, `*LockBackground*`, `*DoNotDisturb*`, and `*Focus*` preference/SpringBoard files, keeping only `IconState*.plist` from `Library/SpringBoard` so clean-slate restores always boot with a pristine wallpaper & Focus database.

## [0.2.3] - 2026-12-24

### Fixed
- **Exclude `PosterBoard` & `DoNotDisturb` from `layout_settings` slice** (`backend/slicer/manifest.py`): Restoring partial `PosterBoard` / Focus containers across a partial restore can corrupt iOS’s wallpaper gallery (`PRBPosterExtensionDataStore`) and freeze the *Add New Wallpaper* sheet. Home Screen icon locations (`IconState.plist`), folders, dock, widgets, Control Center, and preferences are still preserved cleanly without touching `PosterBoard`.

## [0.2.2] - 2026-12-20

### Improved
- **All-in-One "All Core Data (No iMessage Images) ★" preset** in Step 2: Bundles Photos, cleaned Messages (texts & stickers, all iMessage images stripped), Home Screen Layout & Settings, Keychain, Wi-Fi/Bluetooth, Contacts, Call History, Health, Calendars/Reminders, Voice Memos, Safari, and Wallet into a single unified restore so iOS 27’s per-domain replacement (`HomeDomain`) never drops sibling slices.
- Renamed workflow tabs clearly (**Custom Slices (All-in-One Restore)** vs **In-Place iMessage Shrink**) and enabled No-Wipe restore flow whenever `RemoveItemsNotRestored = false`.

## [0.2.1] - 2026-12-20

### Fixed
- **Critical Camera Roll preservation bug during partial restores** (`backend/slicer/device.py`): `pymobiledevice3`’s stock `Mobilebackup2Service.restore()` omits `RestorePreserveCameraRoll` from the `MobileBackup2` options dictionary, causing `BackupAgent2` on iOS to clear `/Media/DCIM` whenever `CameraRollDomain` is absent from a partial backup. Added `SlicerMobilebackup2Service` to explicitly pass `RestorePreserveCameraRoll: true` whenever `CameraRollDomain` is not in the restore payload (and `false` when restoring Photos).

### Added
- **Photos + Layout & Settings (No Wipe)** 1-click preset in Step 2 to restore your Camera Roll, albums, edits, and Home Screen layout without touching your cleaned Messages or installed apps.

## [0.2.0] - 2026-12-20

### Added
- **iMessage Media Cleaner** (`backend/slicer/messages_cleaner.py`): Inspects `HomeDomain/Library/SMS/sms.db` to count images, videos, stickers, pure photo-only bubbles, and mixed text+photo messages. Supports mass-deleting images (and optionally videos) while preserving all text messages (including `attributedBody` captions) and all stickers (`is_sticker`, `sticker_user_info`, placed stickers, `StickerCache`).
- **No-Wipe In-Place iMessage Shrink Mode** (`--in-place-shrink`): Shrinks stripped iMessage images/videos and stale `sms.db-wal`/`-shm` to 0-byte encrypted overwrites alongside the cleaned, re-encrypted `sms.db` so storage is reclaimed without erasing the iPhone.
- **Home Screen Layout, Widgets & iOS Settings Preservation** (`layout_settings` slice & `--preserve-layout-settings`): Preserves `IconState.plist`, SpringBoard, widgets (`Chrono`), wallpapers (`PosterBoard`), Focus modes, Control Center, notifications, and preferences during partial restores, plus a 1-click **Layout & Settings Only (No Wipe)** preset.
- **Apple `imagent` SQLite trigger auto-stubbing** so deleting rows from real iOS `sms.db` succeeds while keeping original Apple triggers intact.
- **Single-source-of-truth `VERSION` file** and version badge in the SwiftUI sidebar.

### Fixed
- **iOS 27.3 `BackupKeyBag` `WRAP = 3` entries**: Skip hardware-bound `WRAP_DEVICE | WRAP_PASSCODE` classes (`CLAS 5, 9, 10, 11, 19`) when unwrapping passcode-only classes off-device.
- **iOS 27.3 PKCS#7-padded `Manifest.db`**: Auto-detect, cleanly strip on decrypt, and re-apply 16-byte PKCS#7 padding on re-encrypt.
- **Accurate iPhone free space reporting**: Read `AmountDataAvailable` instead of inflated `TotalDataAvailable` from `com.apple.disk_usage`.
- **CLI arg bug in `analyzeSelectedBackup`**: Removed stray prune-only flags accidentally passed to `analyze`.

## [0.1.0] - 2026-12-19

### Added
- Initial native macOS SwiftUI 4-step wizard (`iPhone Backup Slicer.app`) + async Python `pymobiledevice3` backend.
- Full USB iPhone detection, encrypted backup enablement, full local backup, APFS `clonefile(2)` non-destructive pruning, post-build verification, and `MobileBackup2` partial restore.
- Resilient TLV `BackupKeyBag` parser, iOS 10.2–27+ double PBKDF2, RFC 3394 key unwrapping, and AES-256-CBC `Manifest.db` decrypt/re-encrypt.
