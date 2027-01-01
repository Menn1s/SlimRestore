# Slim Restore

Selectively migrate iOS backups piecemeal (for example, **Photos + Messages + Keychain + Wi-Fi passwords**) onto a freshly erased device while leaving behind accumulated System Data, broken caches, and app bloat.

Built on macOS with a native SwiftUI GUI and a Python (`pymobiledevice3` + `cryptography`) backend, supporting modern iOS (including iOS 17–27+).

## Features

- **Full Local USB Pipeline:** Detects USB-connected iOS devices, enables encrypted local backups (required by iOS for Keychain and Wi-Fi passwords), takes full `MobileBackup2` backups, and runs selective restores.
- **Encrypted Backup Support (`BackupKeyBag` + `ManifestKey`):** Unlocks iOS 10.2–27+ double-PBKDF2 keybags (skipping hardware-bound `WRAP=3` keys off-device), decrypts `Manifest.db`, prunes unwanted domains/apps, and re-encrypts `Manifest.db` with the backup's original `ManifestKey` without re-encrypting untouched file blobs.
- **Non-Destructive APFS Cloning:** Never modifies your original backup. Uses macOS APFS `clonefile(2)` so creating a pruned backup takes seconds and virtually no extra disk space.
- **iMessage Media Cleaner (Preserve Texts & Stickers):** Optionally strips images and/or videos from `sms.db` and `Media/SMS/Attachments` while keeping every text message (including `attributedBody` captions) and sticker intact, either inside a custom clean-slate migration or a no-wipe in-place shrink.
- **Dependency-Aware Pruning:** Automatically retains ancestor directory rows (`flags = 2`), SQLite `-wal`/`-shm` companions, `RestorePreserveCameraRoll` safety, wallpaper/Focus safety (`PosterBoard` & `DoNotDisturb` excluded from `layout_settings`), and filters `Manifest.plist` + `Info.plist` `Applications` so iOS won't auto-re-download unwanted apps.
- **Post-Build Integrity Verifier:** Re-opens the pruned backup, validates keybag decryption, SQLite `PRAGMA integrity_check` on `Manifest.db` and `sms.db`, missing blob checks (preventing `MBErrorDomain/205`), and parent directory links.

## Requirements

- macOS 14.0+ (Apple Silicon or Intel)
- Python 3.11+
- Xcode Command Line Tools (`xcode-select --install`) for building the SwiftUI app

## Setup & Build

```bash
git clone <your-repo-url>
cd SlimRestore   # or iPhoneBackupSlicer

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

./build_app.sh
open "Slim Restore.app"
```

## Recommended Workflow (iOS 17–27+)

1. **Step 1 — Back Up or Pick:** Plug in via USB, unlock, and tap **Trust**. Click **Enable Encrypted Backup** if encryption is OFF (needed for Keychain, Apple Passwords, and Wi-Fi passwords), then click **Start Full Backup** (automatically saves into a timestamped subfolder so existing backups are never overwritten).
2. **Step 2 — Choose What to Keep:** Enter your backup password (held in memory only). Choose either:
   - **Custom Backup Restore:** Pick **All Core Data (No iMessage Images) ★** (or cherry-pick slices & third-party apps). Wallpaper/Focus databases (`PosterBoard` & `DoNotDisturb`) are automatically excluded so the wallpaper gallery never deadlocks.
   - **Quick iMessage Photo Shrink (No Wipe):** Shrinks iMessage images/videos to 0 bytes while preserving all texts, stickers, Contacts, Keychain, Wi-Fi, Health, Safari, Wallet & Home Screen icon layout.
3. **Step 3 — Build & Verify:** Click **Build & Verify** and confirm all checks pass (including `Manifest.db` and `sms.db` SQLite integrity).
4. **Step 4 — Restore to Device:**
   - Review the **Live Device Readiness Checks** (unlocked/activated, iOS version compatible, Find My OFF, verified current build).
   - For **Erase Device First**: erase via **Settings → General → Transfer or Reset → Erase All Content and Settings**, complete minimal Hello setup without signing in or restoring, plug in via USB, tap **Trust**, and click **Restore**.
   - **Important after reboot:** If iOS shows the **Partial Setup** screen, tap the smaller **Continue with Partial Setup** link (NOT *Erase and Start Over*). Then sign into iCloud to sync Notes and re-enable Find My & Stolen Device Protection.

## Standalone CLI

```bash
cd backend
../.venv/bin/python -m slicer devices
../.venv/bin/python -m slicer discover
SLICER_BACKUP_PASSWORD="..." ../.venv/bin/python -m slicer analyze /path/to/backup
SLICER_BACKUP_PASSWORD="..." ../.venv/bin/python -m slicer prune /path/to/src /path/to/out \
  --slices photos,messages,keychain,wifi_bluetooth
SLICER_BACKUP_PASSWORD="..." ../.venv/bin/python -m slicer verify /path/to/out
```

## Running Tests

```bash
PYTHONPATH=backend .venv/bin/pytest -v backend/tests/test_slicer.py
```

## Disclaimer & Trademarks

Slim Restore is an independent open-source project and is not affiliated with, endorsed by, or sponsored by Apple Inc. iPhone, iOS, iCloud, iMessage, Finder, macOS, and SwiftUI are trademarks of Apple Inc.

Always keep an untouched, verified full backup before modifying or restoring device data. You use this tool at your own risk.
