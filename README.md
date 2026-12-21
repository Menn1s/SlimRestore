# iPhone Backup Slicer

Selectively migrate iPhone backups piecemeal (e.g., **Photos + Messages + Keychain + Wi-Fi passwords**) onto a freshly erased iPhone while leaving behind accumulated System Data, broken caches, and app bloat.

Built for modern iOS (including iPhone 16 Pro / iOS 27.0.1) on macOS with a native SwiftUI GUI and a Python (`pymobiledevice3` + `cryptography`) backend.

## Features

- **Full Local USB Pipeline:** Detects USB-connected iPhones, enables encrypted local backups (required by Apple for Keychain & Wi-Fi passwords), takes full `MobileBackup2` backups, and runs selective restores.
- **Encrypted Backup Support (`BackupKeyBag` + `ManifestKey`):** Unlocks iOS 10.2–27+ double-PBKDF2 keybags, decrypts `Manifest.db`, prunes unwanted domains/apps, and re-encrypts `Manifest.db` with the backup's original `ManifestKey` without re-encrypting individual file blobs.
- **Non-Destructive APFS Cloning:** Never modifies your original backup. Uses macOS APFS `clonefile(2)` so creating a pruned backup takes seconds and ~0 extra disk space.
- **Dependency-Aware Pruning:** Automatically retains ancestor directory rows (`flags = 2`), SQLite `-wal`/`-shm` companions, and filters `Manifest.plist` + `Info.plist` `Applications` so iOS won't auto-re-download unwanted apps.
- **Post-Build Integrity Verifier:** Re-opens the pruned backup, validates keybag decryption, SQLite `PRAGMA integrity_check`, missing blob checks (preventing `MBErrorDomain/205`), and parent directory links.

## Launch the macOS App

```bash
open "/Users/dennis/Projects/iPhoneBackupSlicer/iPhone Backup Slicer.app"
```

To rebuild after code changes:

```bash
cd /Users/dennis/Projects/iPhoneBackupSlicer
./build_app.sh
```

## Recommended Workflow (iPhone 16 Pro / iOS 27.0.1)

1. **Step 1 — Connect & Back Up:** Plug in via USB-C, unlock, tap **Trust**. Click **Enable Encrypted Backup** if encryption is OFF (needed for Keychain, Apple Passwords, and Wi-Fi passwords), then click **Start Full Backup** (or select an existing Finder backup).
2. **Step 2 — Pick Data Slices:** Enter your backup password (held in memory only). Keep **Photos & Videos**, **Messages**, **Keychain & Saved Passwords**, and **Wi-Fi Networks & Bluetooth** checked (and optionally **Contacts** or 1–2 specific third-party apps). Leave **Notes** unchecked if Notes sync via iCloud.
3. **Step 3 — Build Pruned Backup:** Click **Build & Verify Pruned Backup** and confirm all verification checks pass.
4. **Step 4 — Wipe & Restore:**
   - On iPhone: **Settings → General → Transfer or Reset iPhone → Erase All Content and Settings**.
   - Go through minimal Hello setup (skip restoring a backup / skip signing into iCloud for now so Find My is off), land on the clean Home Screen, plug in USB-C, and tap **Trust**.
   - Click **Restore Pruned Backup to iPhone**.
   - **Important after reboot:** If iOS shows the **Partial Setup** screen, tap the smaller **Continue with Partial Setup** link (NOT *Erase and Start Over*). Then sign into iCloud to sync your Notes and re-enable Find My iPhone.

## Standalone CLI

```bash
cd /Users/dennis/Projects/iPhoneBackupSlicer/backend
../.venv/bin/python -m slicer devices
../.venv/bin/python -m slicer discover
SLICER_BACKUP_PASSWORD="..." ../.venv/bin/python -m slicer analyze /path/to/backup
SLICER_BACKUP_PASSWORD="..." ../.venv/bin/python -m slicer prune /path/to/src /path/to/out \
  --slices photos,messages,keychain,wifi_bluetooth
SLICER_BACKUP_PASSWORD="..." ../.venv/bin/python -m slicer verify /path/to/out
```
