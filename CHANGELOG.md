# Changelog

All notable changes to **Slim Restore** (formerly *iPhone Backup Slicer*) are documented in this file.

## [0.4.0] - 2027-01-01

### Changed
- **Rebranded to Slim Restore (`SlimRestore`):** Updated app bundle (`Slim Restore.app`), bundle ID (`com.local.slim-restore`), SwiftUI window/sidebar titles, `Package.swift`, default `~/SlimRestore-Backups` / `~/SlimRestore-Output` folders (while continuing to discover legacy `~/iPhoneBackupSlicer-*` folders automatically), CLI descriptions, and documentation for a trademark-safe open-source release.
- **Universal macOS Architecture Build (`build_app.sh`):** Replaced hardcoded `arm64` target with `$(uname -m)` so Apple Silicon and Intel Macs both build cleanly.

### Added
- **`requirements.txt`:** Listed Python backend and test dependencies (`pymobiledevice3`, `cryptography`, `packaging`, `pytest`).
- **Public-Ready Documentation (`README.md`):** Added clean clone/venv/build/test instructions and trademark & backup safety disclaimer, and scrubbed personal/local test identifiers from `backend/tests/test_slicer.py`.

## [0.3.0] - 2026-12-27

### Added
- **Guided, User-Friendly Wizard Redesign** (`app/Sources/ContentView.swift`, `Models.swift`, `AppState.swift`):
  - Step 1: Added plain-English **How Backup Slicer Works** 4-step overview, live **Find My** & **Unactivated/Setup** badges, Mac free disk space check, **Full Backup** vs **Pruned Output** labels, and timestamped backup folders so existing full backups are never overwritten.
  - Step 2: Replaced compact mode picker with plain-English **Goal Cards** (**Custom Backup Restore** vs **Quick iMessage Photo Shrink (No Wipe)**) and clear explainers for what stays protected vs what is excluded.
  - Step 3: Added **What This Build Will Do** plain-English summary card and a **Stale Selections** warning whenever choices change after building.
  - Step 4: Added **Live Device Readiness Checks** (unlocked/activated status, `iPhone iOS >= Backup iOS` compatibility, live Find My OFF verification with inline Stolen Device Protection instructions, and verified non-stale build check) plus an explicit **Restore Style** selector (**Erase iPhone First** vs **Keep Installed Apps**).
- **Deep `sms.db` Integrity Check in `verify_backup()`** (`backend/slicer/pruner.py`): Automatically decrypts `HomeDomain/Library/SMS/sms.db` and runs SQLite `PRAGMA integrity_check` before allowing restore.
- **2-Level Backup Discovery** (`backend/slicer/manifest.py`): Discovers timestamped `backup-YYYYMMDD-HHmm/<udid>` backups and tags pruned outputs (`is_pruned`).

### Fixed
- **Protected Sibling Slices in Quick iMessage Shrink** (`backend/slicer/pruner.py`): Automatically clones Contacts, Keychain, Wi-Fi/Bluetooth, Call History, Health, Calendars, Voice Memos, Safari, and Wallet (plus SQLite WAL/SHM companions) during In-Place Shrink so iOS 27's per-domain `HomeDomain` replacement never wipes sibling core data.
- **Pre-Restore Safety Guards in `restore_pruned_backup()`** (`backend/slicer/device.py`): Fails fast with clear actionable messages if the iPhone is `Unactivated`, running an older iOS version than the backup, or still has Find My iPhone enabled.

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
