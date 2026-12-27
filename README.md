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

## Recommended Workflow (iOS 17–27+)

1. **Step 1 — Back Up or Pick:** Plug in via USB-C, unlock, tap **Trust**. Click **Enable Encrypted Backup** if encryption is OFF (needed for Keychain, Apple Passwords, and Wi-Fi passwords), then click **Start Full Backup** (automatically saves to a timestamped folder if a backup already exists so nothing is overwritten).
2. **Step 2 — Choose What to Keep:** Enter your backup password (held in memory only). Choose either:
   - **Custom Backup Restore:** Click **All Core Data (No iMessage Images) ★** (or cherry-pick slices & third-party apps). PosterBoard wallpaper & Focus caches are automatically excluded so the wallpaper gallery never deadlocks.
   - **Quick iMessage Photo Shrink (No Wipe):** Shrinks iMessage images/videos to 0 bytes while preserving all texts, stickers, Contacts, Keychain, Wi-Fi, Health, Safari, Wallet & Home Screen icon layout.
3. **Step 3 — Build & Verify:** Click **Build & Verify** and confirm all checks pass (including `Manifest.db` and `sms.db` SQLite integrity).
4. **Step 4 — Restore to iPhone:**
   - Review the **Live Device Readiness Checks** (unlocked/activated, iOS version compatible, Find My OFF, verified current build).
   - For **Erase iPhone First**: erase via **Settings → General → Transfer or Reset iPhone → Erase All Content and Settings**, complete minimal Hello setup without signing in or restoring, plug in USB-C, tap **Trust**, and click **Restore**.
   - **Important after reboot:** If iOS shows the **Partial Setup** screen, tap the smaller **Continue with Partial Setup** link (NOT *Erase and Start Over*). Then sign into iCloud to sync Notes and re-enable Find My iPhone & Stolen Device Protection.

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
