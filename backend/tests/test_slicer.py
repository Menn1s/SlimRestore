"""Comprehensive tests for BackupKeyBag crypto, Manifest.db analysis, APFS pruning, and CLI."""

from __future__ import annotations

import hashlib
import json
import os
import plistlib
import sqlite3
import struct
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.keywrap import aes_key_wrap

from slicer.crypto import (
    PasswordRequiredError,
    WrongBackupPasswordError,
    decrypt_backup_file_bytes,
    encrypt_backup_file_bytes,
    encrypt_manifest_db_bytes,
    extract_mbfile_encryption_key,
    open_decrypted_manifest_db,
    open_decrypted_manifest_with_keybag,
    unlock_keybag,
)
from slicer.manifest import analyze_backup, discover_local_backups
from slicer.messages_cleaner import MessageCleanOptions
from slicer.pruner import build_in_place_imessage_shrink, prune_backup, verify_backup


def _tlv(tag: bytes, data: bytes) -> bytes:
    return tag + struct.pack(">I", len(data)) + data


def _tlv_u32(tag: bytes, value: int) -> bytes:
    return _tlv(tag, struct.pack(">I", value))


def _make_keybag(password: str, class_keys: dict[int, bytes], extra_tag_in_class: bool = True) -> bytes:
    dpsl = os.urandom(20)
    dpic = 2000  # small iteration count for fast unit tests
    salt = os.urandom(20)
    it = 1000

    pw1 = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), dpsl, dpic, dklen=32)
    kek = hashlib.pbkdf2_hmac("sha1", pw1, salt, it, dklen=32)

    buf = bytearray()
    buf += _tlv_u32(b"VERS", 4)
    buf += _tlv_u32(b"TYPE", 2)
    buf += _tlv(b"UUID", os.urandom(16))
    buf += _tlv(b"HMCK", os.urandom(40))
    buf += _tlv_u32(b"WRAP", 2)
    buf += _tlv(b"SALT", salt)
    buf += _tlv_u32(b"ITER", it)
    buf += _tlv_u32(b"DPWT", 1)
    buf += _tlv_u32(b"DPIC", dpic)
    buf += _tlv(b"DPSL", dpsl)

    # Add a hardware-bound WRAP=3 (WRAP_DEVICE | WRAP_PASSCODE) entry first (as seen on iOS 27.3 CLAS 19/11/10/9/5)
    buf += _tlv(b"UUID", os.urandom(16))
    buf += _tlv_u32(b"CLAS", 19)
    buf += _tlv_u32(b"WRAP", 3)
    buf += _tlv_u32(b"KTYP", 0)
    buf += _tlv(b"WPKY", os.urandom(40))

    for clas, key in class_keys.items():
        buf += _tlv(b"UUID", os.urandom(16))
        buf += _tlv_u32(b"CLAS", clas)
        buf += _tlv_u32(b"WRAP", 2)
        buf += _tlv_u32(b"KTYP", 0)
        buf += _tlv(b"WPKY", aes_key_wrap(kek, key))
        if extra_tag_in_class:
            # Verify TLV parser handles extra per-class tags cleanly (iOS 18/26/27 resilience)
            buf += _tlv(b"PBKY", os.urandom(32))

    return bytes(buf)


def _make_mbfile_blob(rel_path: str, size: int, flags: int) -> bytes:
    archived = {
        "$version": 100000,
        "$archiver": "NSKeyedArchiver",
        "$top": {"root": plistlib.UID(1)},
        "$objects": [
            "$null",
            {
                "$class": plistlib.UID(3),
                "RelativePath": plistlib.UID(2),
                "Size": size,
                "Mode": 0o100644 if flags == 1 else 0o040755,
                "LastModified": 1766100000,
                "Birth": 1766100000,
                "ProtectionClass": 3,
                "Flags": flags,
                "UserID": 501,
                "GroupID": 501,
            },
            rel_path,
            {"$classname": "MBFile", "$classes": ["MBFile", "NSObject"]},
        ],
    }
    return plistlib.dumps(archived, fmt=plistlib.FMT_BINARY)


def _file_id(domain: str, rel_path: str) -> str:
    return hashlib.sha1(f"{domain}-{rel_path}".encode("utf-8")).hexdigest()


def _create_synthetic_backup(
    root: Path,
    encrypted: bool = True,
    password: str = "TestPass!2026",
    drop_one_blob: bool = False,
) -> Path:
    backup_dir = root / "00008140-001234567890ABCD"
    backup_dir.mkdir(parents=True, exist_ok=True)

    # Entries: (domain, rel_path, flags, payload_bytes)
    entries: list[tuple[str, str, int, bytes]] = [
        # Photos
        ("CameraRollDomain", "", 2, b""),
        ("CameraRollDomain", "Media", 2, b""),
        ("CameraRollDomain", "Media/DCIM", 2, b""),
        ("CameraRollDomain", "Media/DCIM/100APPLE", 2, b""),
        ("CameraRollDomain", "Media/DCIM/100APPLE/IMG_0001.HEIC", 1, b"H" * 4096),
        ("CameraRollDomain", "Media/PhotoData", 2, b""),
        ("CameraRollDomain", "Media/PhotoData/Photos.sqlite", 1, b"P" * 2048),
        ("CameraRollDomain", "Media/PhotoData/Photos.sqlite-wal", 1, b"W" * 512),
        ("CameraRollDomain", "Media/PhotoData/Photos.sqlite-shm", 1, b"S" * 128),
        ("CameraRollDomain", "Media/PhotoData/Mutations", 2, b""),
        ("CameraRollDomain", "Media/PhotoData/Mutations/DCIM", 2, b""),
        ("CameraRollDomain", "Media/PhotoData/Mutations/DCIM/100APPLE", 2, b""),
        ("CameraRollDomain", "Media/PhotoData/Mutations/DCIM/100APPLE/IMG_0001", 2, b""),
        ("CameraRollDomain", "Media/PhotoData/Mutations/DCIM/100APPLE/IMG_0001/Adjustments.plist", 1, b"A" * 256),
        # Regenerable thumbnails (excluded by default)
        ("CameraRollDomain", "Media/PhotoData/Thumbnails", 2, b""),
        ("CameraRollDomain", "Media/PhotoData/Thumbnails/V2", 2, b""),
        ("CameraRollDomain", "Media/PhotoData/Thumbnails/V2/thumb.ithmb", 1, b"T" * 10000),
        # Messages
        ("HomeDomain", "", 2, b""),
        ("HomeDomain", "Library", 2, b""),
        ("HomeDomain", "Library/SMS", 2, b""),
        ("HomeDomain", "Library/SMS/sms.db", 1, b"M" * 3000),
        ("HomeDomain", "Library/SMS/sms.db-wal", 1, b"M" * 400),
        ("MediaDomain", "", 2, b""),
        ("MediaDomain", "Library", 2, b""),
        ("MediaDomain", "Library/SMS", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/ab", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/ab/pic.jpg", 1, b"J" * 1500),
        # Keychain
        ("KeychainDomain", "", 2, b""),
        ("KeychainDomain", "keychain-backup.plist", 1, b"K" * 1024),
        # Wi-Fi & Bluetooth
        ("SystemPreferencesDomain", "", 2, b""),
        ("SystemPreferencesDomain", "SystemConfiguration", 2, b""),
        ("SystemPreferencesDomain", "SystemConfiguration/com.apple.wifi.known-networks.plist", 1, b"W" * 600),
        # Unrelated bloated system prefs (should be dropped!)
        ("SystemPreferencesDomain", "SystemConfiguration/com.apple.bloat.plist", 1, b"B" * 9000),
        ("HomeDomain", "Library/Caches", 2, b""),
        ("HomeDomain", "Library/Caches/huge_cache.bin", 1, b"C" * 50000),
        # Third-party app 1: Signal (user can choose to keep)
        ("AppDomain-org.whispersystems.signal", "", 2, b""),
        ("AppDomain-org.whispersystems.signal", "Documents", 2, b""),
        ("AppDomain-org.whispersystems.signal", "Documents/signal.sqlite", 1, b"G" * 2200),
        ("AppDomainGroup-group.org.whispersystems.signal", "", 2, b""),
        ("AppDomainGroup-group.org.whispersystems.signal", "shared.db", 1, b"G" * 800),
        # Third-party app 2: Spotify (user leaves behind)
        ("AppDomain-com.spotify.client", "", 2, b""),
        ("AppDomain-com.spotify.client", "Library", 2, b""),
        ("AppDomain-com.spotify.client", "Library/cache.dat", 1, b"X" * 25000),
    ]

    plain_db_path = backup_dir / "Manifest.db"
    with closing(sqlite3.connect(plain_db_path)) as conn:
        conn.execute(
            "CREATE TABLE Files ("
            "fileID TEXT PRIMARY KEY, "
            "domain TEXT, "
            "relativePath TEXT, "
            "flags INTEGER, "
            "file BLOB)"
        )
        for domain, rel, flags, payload in entries:
            fid = _file_id(domain, rel)
            blob = _make_mbfile_blob(rel, len(payload), flags)
            conn.execute(
                "INSERT INTO Files (fileID, domain, relativePath, flags, file) VALUES (?, ?, ?, ?, ?)",
                (fid, domain, rel, flags, blob),
            )
            if flags == 1:
                if drop_one_blob and rel.endswith("pic.jpg"):
                    continue
                dst = backup_dir / fid[:2] / fid
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(payload)
        conn.commit()
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("VACUUM")

    manifest_plist: dict = {
        "Version": "3.3",
        "Date": datetime.now(timezone.utc).replace(tzinfo=None),
        "IsEncrypted": encrypted,
        "WasPasscodeSet": True,
        "Lockdown": {
            "DeviceName": "Dennis's iPhone 16 Pro",
            "ProductType": "iPhone17,1",
            "ProductVersion": "27.0.1",
            "BuildVersion": "24A350",
            "SerialNumber": "F2LTEST1234",
            "UniqueDeviceID": backup_dir.name,
        },
        "Applications": {
            "org.whispersystems.signal": {"CFBundleDisplayName": "Signal"},
            "com.spotify.client": {"CFBundleDisplayName": "Spotify"},
        },
    }

    if encrypted:
        class3_key = os.urandom(32)
        manifest_raw_key = os.urandom(32)
        keybag_bytes = _make_keybag(password, {1: os.urandom(32), 3: class3_key, 4: os.urandom(32)})
        wrapped_manifest_key = struct.pack("<I", 3) + aes_key_wrap(class3_key, manifest_raw_key)
        manifest_plist["BackupKeyBag"] = keybag_bytes
        manifest_plist["ManifestKey"] = wrapped_manifest_key

        plain_bytes = plain_db_path.read_bytes()
        plain_db_path.write_bytes(encrypt_manifest_db_bytes(plain_bytes, manifest_raw_key, use_pkcs7=True))

    (backup_dir / "Manifest.plist").write_bytes(plistlib.dumps(manifest_plist, fmt=plistlib.FMT_BINARY))

    info_plist = {
        "Device Name": "Dennis's iPhone 16 Pro",
        "Display Name": "Dennis's iPhone 16 Pro",
        "Product Type": "iPhone17,1",
        "Product Version": "27.0.1",
        "Build Version": "24A350",
        "Serial Number": "F2LTEST1234",
        "Target Identifier": backup_dir.name,
        "Last Backup Date": datetime.now(timezone.utc).replace(tzinfo=None),
        "Installed Applications": ["org.whispersystems.signal", "com.spotify.client"],
        "Applications": {
            "org.whispersystems.signal": {
                "iTunesMetadata": plistlib.dumps({"itemName": "Signal"}, fmt=plistlib.FMT_BINARY),
            },
            "com.spotify.client": {
                "iTunesMetadata": plistlib.dumps({"itemName": "Spotify"}, fmt=plistlib.FMT_BINARY),
            },
        },
    }
    (backup_dir / "Info.plist").write_bytes(plistlib.dumps(info_plist, fmt=plistlib.FMT_XML))

    status_plist = {
        "BackupState": "new",
        "Date": datetime.now(timezone.utc).replace(tzinfo=None),
        "IsFullBackup": True,
        "SnapshotState": "finished",
        "Version": "3.3",
    }
    (backup_dir / "Status.plist").write_bytes(plistlib.dumps(status_plist, fmt=plistlib.FMT_BINARY))
    return backup_dir


def test_encrypted_backup_password_errors(tmp_path: Path) -> None:
    backup_dir = _create_synthetic_backup(tmp_path, encrypted=True, password="CorrectPassword123")

    with pytest.raises(PasswordRequiredError):
        analyze_backup(backup_dir, password=None)

    with pytest.raises(WrongBackupPasswordError):
        analyze_backup(backup_dir, password="WrongPassword")


def test_encrypted_analyze_prune_and_verify_roundtrip(tmp_path: Path) -> None:
    pw = "MySecretBackupPw!27"
    src_dir = _create_synthetic_backup(tmp_path / "src", encrypted=True, password=pw)
    out_dir = tmp_path / "out" / src_dir.name

    report = analyze_backup(src_dir, password=pw)
    assert report["summary"]["is_encrypted"] is True
    assert report["summary"]["product_version"] == "27.0.1"

    slices_by_id = {s["id"]: s for s in report["slices"]}
    assert slices_by_id["photos"]["total_bytes"] == 4096 + 2048 + 512 + 128 + 256
    assert slices_by_id["messages"]["total_bytes"] == 3000 + 400 + 1500
    assert slices_by_id["keychain"]["total_bytes"] == 1024
    assert slices_by_id["wifi_bluetooth"]["total_bytes"] == 600

    apps_by_id = {a["bundle_id"]: a for a in report["apps"]}
    assert apps_by_id["org.whispersystems.signal"]["display_name"] == "Signal"
    assert apps_by_id["org.whispersystems.signal"]["total_bytes"] == 3000
    assert apps_by_id["com.spotify.client"]["total_bytes"] == 25000
    # Notice SystemPreferencesDomain/SystemConfiguration/com.apple.bloat.plist is now matched by layout_settings
    # (unchecked by default in clean_slate), so system_bloat is Thumbnails (10000) + huge cache (50000)
    assert report["system_bloat"]["total_bytes"] == 60000
    assert slices_by_id["layout_settings"]["total_bytes"] == 9000

    # Prune: keep Photos + Messages + Keychain + Wi-Fi + Signal, drop Spotify & bloat & thumbnails
    res = prune_backup(
        source_dir=src_dir,
        output_dir=out_dir,
        selected_slices=["photos", "messages", "keychain", "wifi_bluetooth"],
        selected_apps=["org.whispersystems.signal"],
        password=pw,
    )

    assert res.is_encrypted is True
    assert res.has_system_files is True
    assert res.verification["passed"] is True
    assert res.cloned_blobs + res.copied_blobs == res.kept_files
    assert res.dropped_bytes == 25000 + 69000

    # Confirm Manifest.plist and Info.plist only retain Signal
    out_manifest = plistlib.loads((out_dir / "Manifest.plist").read_bytes())
    assert out_manifest["IsEncrypted"] is True
    assert list(out_manifest["Applications"].keys()) == ["org.whispersystems.signal"]

    out_info = plistlib.loads((out_dir / "Info.plist").read_bytes())
    assert out_info["Installed Applications"] == ["org.whispersystems.signal"]
    assert list(out_info["Applications"].keys()) == ["org.whispersystems.signal"]

    # Independently decrypt the re-encrypted Manifest.db and inspect rows
    with open_decrypted_manifest_db(out_dir, password=pw) as (db_path, enc, _):
        assert enc is True
        with closing(sqlite3.connect(db_path)) as conn:
            kept_paths = {
                (d, r) for d, r in conn.execute("SELECT domain, relativePath FROM Files").fetchall()
            }

    assert ("CameraRollDomain", "Media/DCIM/100APPLE/IMG_0001.HEIC") in kept_paths
    assert ("CameraRollDomain", "Media/PhotoData/Photos.sqlite-wal") in kept_paths
    assert ("HomeDomain", "Library/SMS/sms.db") in kept_paths
    assert ("MediaDomain", "Library/SMS/Attachments/ab/pic.jpg") in kept_paths
    assert ("KeychainDomain", "keychain-backup.plist") in kept_paths
    assert ("SystemPreferencesDomain", "SystemConfiguration/com.apple.wifi.known-networks.plist") in kept_paths
    assert ("AppDomain-org.whispersystems.signal", "Documents/signal.sqlite") in kept_paths
    assert ("AppDomainGroup-group.org.whispersystems.signal", "shared.db") in kept_paths

    # Ancestor directories must be preserved
    assert ("CameraRollDomain", "Media/DCIM") in kept_paths
    assert ("HomeDomain", "Library/SMS") in kept_paths
    assert ("SystemPreferencesDomain", "SystemConfiguration") in kept_paths

    # Excluded bloat & Spotify & Thumbnails must be gone
    assert ("AppDomain-com.spotify.client", "Library/cache.dat") not in kept_paths
    assert ("HomeDomain", "Library/Caches/huge_cache.bin") not in kept_paths
    assert ("CameraRollDomain", "Media/PhotoData/Thumbnails/V2/thumb.ithmb") not in kept_paths
    assert ("SystemPreferencesDomain", "SystemConfiguration/com.apple.bloat.plist") not in kept_paths

    # Source backup must remain completely untouched
    src_verify = verify_backup(src_dir, password=pw)
    assert src_verify["passed"] is True
    assert src_verify["file_count"] == report["total_files"]


def test_unencrypted_missing_blob_warning_and_cli(tmp_path: Path) -> None:
    src_dir = _create_synthetic_backup(tmp_path / "src_plain", encrypted=False, drop_one_blob=True)
    out_dir = tmp_path / "out_plain" / src_dir.name

    res = prune_backup(
        source_dir=src_dir,
        output_dir=out_dir,
        selected_slices=["photos", "messages"],
        selected_apps=[],
    )
    assert res.is_encrypted is False
    assert res.verification["passed"] is True
    assert len(res.warnings) == 1
    assert "MBErrorDomain/205" in res.warnings[0]

    # Run CLI verify command end-to-end
    proc = subprocess.run(
        [sys.executable, "-m", "slicer", "verify", str(out_dir)],
        cwd=str(Path(__file__).resolve().parents[1]),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    event = json.loads(proc.stdout.strip().splitlines()[-1])
    assert event["type"] == "result"
    assert event["data"]["passed"] is True


def _make_mbfile_blob_encrypted(
    rel_path: str,
    plain_bytes: bytes,
    flags: int,
    wrapped_enc_key: bytes,
) -> bytes:
    archived = {
        "$version": 100000,
        "$archiver": "NSKeyedArchiver",
        "$top": {"root": plistlib.UID(1)},
        "$objects": [
            "$null",
            {
                "$class": plistlib.UID(5),
                "RelativePath": plistlib.UID(2),
                "Digest": plistlib.UID(3),
                "EncryptionKey": plistlib.UID(4),
                "Size": len(plain_bytes),
                "Mode": 0o100644 if flags == 1 else 0o040755,
                "LastModified": 1766100000,
                "Birth": 1766100000,
                "ProtectionClass": 3,
                "Flags": flags,
                "UserID": 501,
                "GroupID": 501,
            },
            rel_path,
            {"$class": plistlib.UID(6), "NS.data": hashlib.sha1(plain_bytes).digest()},
            {"$class": plistlib.UID(6), "NS.data": wrapped_enc_key},
            {"$classname": "MBFile", "$classes": ["MBFile", "NSObject"]},
            {"$classname": "NSMutableData", "$classes": ["NSMutableData", "NSData", "NSObject"]},
        ],
    }
    return plistlib.dumps(archived, fmt=plistlib.FMT_BINARY)


def _build_realistic_sms_db(db_path: Path) -> None:
    with closing(sqlite3.connect(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT);
            CREATE TABLE message (
                ROWID INTEGER PRIMARY KEY,
                guid TEXT,
                text TEXT,
                attributedBody BLOB,
                cache_has_attachments INTEGER DEFAULT 0,
                associated_message_type INTEGER DEFAULT 0,
                balloon_bundle_id TEXT
            );
            CREATE TABLE attachment (
                ROWID INTEGER PRIMARY KEY,
                guid TEXT,
                filename TEXT,
                uti TEXT,
                mime_type TEXT,
                total_bytes INTEGER DEFAULT 0,
                is_sticker INTEGER DEFAULT 0,
                sticker_user_info BLOB
            );
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
            CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);

            -- Apple imagent custom SQLite trigger (would crash plain sqlite3 without stubs!)
            CREATE TRIGGER delete_attachment_files AFTER DELETE ON attachment
            BEGIN
                SELECT delete_attachment_path(OLD.filename);
            END;
            """
        )

        conn.execute("INSERT INTO chat (ROWID, guid) VALUES (1, 'iMessage;-;+15551234567')")

        # 1. Pure text message
        conn.execute(
            "INSERT INTO message (ROWID, guid, text, cache_has_attachments) VALUES (1, 'm1', 'Hey grab coffee?', 0)"
        )
        # 2. Pure image-only message (no text, just U+FFFC)
        conn.execute(
            "INSERT INTO message (ROWID, guid, text, cache_has_attachments) VALUES (2, 'm2', '\ufffc', 1)"
        )
        # 3. Mixed text + image message
        conn.execute(
            "INSERT INTO message (ROWID, guid, text, cache_has_attachments) VALUES (3, 'm3', '\ufffc Check out this sunset!', 1)"
        )
        # 4. Sticker message (is_sticker=1)
        conn.execute(
            "INSERT INTO message (ROWID, guid, text, cache_has_attachments) VALUES (4, 'm4', '\ufffc', 1)"
        )
        # 5. Placed sticker on message 1 (associated_message_type=1000 + sticker_user_info)
        conn.execute(
            "INSERT INTO message (ROWID, guid, text, cache_has_attachments, associated_message_type) VALUES (5, 'm5', '\ufffc', 1, 1000)"
        )
        # 6. Video-only message
        conn.execute(
            "INSERT INTO message (ROWID, guid, text, cache_has_attachments) VALUES (6, 'm6', NULL, 1)"
        )
        # 7. AttributedBody-only caption + image (text=NULL, real text inside attributedBody)
        caption = "\ufffc Secret caption".encode("utf-8")
        attr_blob = b"streamtyped\x00NSString\x01+" + bytes([len(caption)]) + caption
        conn.execute(
            "INSERT INTO message (ROWID, guid, text, attributedBody, cache_has_attachments) VALUES (7, 'm7', NULL, ?, 1)",
            (attr_blob,),
        )

        for mid in range(1, 8):
            conn.execute("INSERT INTO chat_message_join (chat_id, message_id) VALUES (1, ?)", (mid,))

        # Attachments
        conn.execute(
            "INSERT INTO attachment (ROWID, guid, filename, uti, mime_type, total_bytes, is_sticker) "
            "VALUES (10, 'a10', '~/Library/SMS/Attachments/aa/01/UUID-IMG1/photo1.heic', 'public.heic', 'image/heic', 5000, 0)"
        )
        conn.execute(
            "INSERT INTO attachment (ROWID, guid, filename, uti, mime_type, total_bytes, is_sticker) "
            "VALUES (11, 'a11', '~/Library/SMS/Attachments/bb/02/UUID-IMG2/sunset.jpg', 'public.jpeg', 'image/jpeg', 4000, 0)"
        )
        conn.execute(
            "INSERT INTO attachment (ROWID, guid, filename, uti, mime_type, total_bytes, is_sticker) "
            "VALUES (12, 'a12', '~/Library/SMS/Attachments/cc/03/UUID-STK1/cat.png', 'public.png', 'image/png', 1200, 1)"
        )
        conn.execute(
            "INSERT INTO attachment (ROWID, guid, filename, uti, mime_type, total_bytes, is_sticker, sticker_user_info) "
            "VALUES (13, 'a13', '~/Library/SMS/Attachments/dd/04/UUID-STK2/dog.heic', 'public.heic', 'image/heic', 1400, 0, ?)",
            (b"bplist00sticker-coords",),
        )
        conn.execute(
            "INSERT INTO attachment (ROWID, guid, filename, uti, mime_type, total_bytes, is_sticker) "
            "VALUES (14, 'a14', '~/Library/SMS/Attachments/ee/05/UUID-VID1/clip.mov', 'com.apple.quicktime-movie', 'video/quicktime', 12000, 0)"
        )
        conn.execute(
            "INSERT INTO attachment (ROWID, guid, filename, uti, mime_type, total_bytes, is_sticker) "
            "VALUES (15, 'a15', '~/Library/SMS/Attachments/ff/06/UUID-IMG3/caption.jpg', 'public.jpeg', 'image/jpeg', 3000, 0)"
        )

        conn.executemany(
            "INSERT INTO message_attachment_join (message_id, attachment_id) VALUES (?, ?)",
            [(2, 10), (3, 11), (4, 12), (5, 13), (6, 14), (7, 15)],
        )
        conn.commit()
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("VACUUM")


def test_encrypted_imessage_strip_images_preserves_texts_and_stickers(tmp_path: Path) -> None:
    pw = "MsgCleanPw!27"
    src_dir = tmp_path / "src" / "00008140-SMS-TEST"
    src_dir.mkdir(parents=True, exist_ok=True)

    # Build keybag
    class3_key = os.urandom(32)
    manifest_raw_key = os.urandom(32)
    keybag_bytes = _make_keybag(pw, {1: os.urandom(32), 3: class3_key, 4: os.urandom(32)})
    keybag = unlock_keybag(keybag_bytes, pw)
    wrapped_manifest_key = struct.pack("<I", 3) + aes_key_wrap(class3_key, manifest_raw_key)

    # Build real sms.db
    sms_plain_path = tmp_path / "sms_plain.db"
    _build_realistic_sms_db(sms_plain_path)
    sms_plain_bytes = sms_plain_path.read_bytes()

    file_entries: list[tuple[str, str, int, bytes]] = [
        ("HomeDomain", "", 2, b""),
        ("HomeDomain", "Library", 2, b""),
        ("HomeDomain", "Library/SMS", 2, b""),
        ("HomeDomain", "Library/SMS/sms.db", 1, sms_plain_bytes),
        ("HomeDomain", "Library/SpringBoard", 2, b""),
        ("HomeDomain", "Library/SpringBoard/IconState.plist", 1, b"ICONLAYOUT" * 20),
        ("HomeDomain", "Library/SpringBoard/LockBackground.cpbitmap", 1, b"LOCKWALL" * 20),
        ("HomeDomain", "Library/Preferences", 2, b""),
        ("HomeDomain", "Library/Preferences/com.apple.PosterBoard.plist", 1, b"POSTERBAD" * 10),
        ("HomeDomain", "Library/AddressBook", 2, b""),
        ("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb", 1, b"CONTACTSDB" * 20),
        ("KeychainDomain", "", 2, b""),
        ("KeychainDomain", "keychain-backup.plist", 1, b"KEYCHAIN" * 20),
        ("MediaDomain", "", 2, b""),
        ("MediaDomain", "Library", 2, b""),
        ("MediaDomain", "Library/SMS", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments", 2, b""),
        # Image 1 + preview thumbnail in same UUID dir
        ("MediaDomain", "Library/SMS/Attachments/aa", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/aa/01", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/aa/01/UUID-IMG1", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/aa/01/UUID-IMG1/photo1.heic", 1, b"1" * 5000),
        ("MediaDomain", "Library/SMS/Attachments/aa/01/UUID-IMG1/photo1-preview.ktx", 1, b"P" * 500),
        # Image 2
        ("MediaDomain", "Library/SMS/Attachments/bb", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/bb/02", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/bb/02/UUID-IMG2", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/bb/02/UUID-IMG2/sunset.jpg", 1, b"2" * 4000),
        # Sticker 1
        ("MediaDomain", "Library/SMS/Attachments/cc", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/cc/03", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/cc/03/UUID-STK1", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/cc/03/UUID-STK1/cat.png", 1, b"3" * 1200),
        # Sticker 2
        ("MediaDomain", "Library/SMS/Attachments/dd", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/dd/04", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/dd/04/UUID-STK2", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/dd/04/UUID-STK2/dog.heic", 1, b"4" * 1400),
        # Video 1
        ("MediaDomain", "Library/SMS/Attachments/ee", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/ee/05", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/ee/05/UUID-VID1", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/ee/05/UUID-VID1/clip.mov", 1, b"5" * 12000),
        # Image 3 (attached to attributedBody caption message)
        ("MediaDomain", "Library/SMS/Attachments/ff", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/ff/06", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/ff/06/UUID-IMG3", 2, b""),
        ("MediaDomain", "Library/SMS/Attachments/ff/06/UUID-IMG3/caption.jpg", 1, b"6" * 3000),
    ]

    plain_manifest = src_dir / "Manifest.db"
    with closing(sqlite3.connect(plain_manifest)) as conn:
        conn.execute(
            "CREATE TABLE Files (fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)"
        )
        for dom, rel, flags, payload in file_entries:
            fid = _file_id(dom, rel)
            if flags == 1:
                per_file_key = os.urandom(32)
                wrapped_fk = struct.pack("<I", 3) + aes_key_wrap(class3_key, per_file_key)
                enc_bytes = encrypt_backup_file_bytes(payload, wrapped_fk, keybag)
                dst = src_dir / fid[:2] / fid
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(enc_bytes)
                blob = _make_mbfile_blob_encrypted(rel, payload, flags, wrapped_fk)
            else:
                blob = _make_mbfile_blob(rel, 0, flags)
            conn.execute(
                "INSERT INTO Files (fileID, domain, relativePath, flags, file) VALUES (?, ?, ?, ?, ?)",
                (fid, dom, rel, flags, blob),
            )
        conn.commit()
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("VACUUM")

    plain_manifest.write_bytes(encrypt_manifest_db_bytes(plain_manifest.read_bytes(), manifest_raw_key))

    manifest_plist = {
        "Version": "3.3",
        "Date": datetime.now(timezone.utc).replace(tzinfo=None),
        "IsEncrypted": True,
        "WasPasscodeSet": True,
        "BackupKeyBag": keybag_bytes,
        "ManifestKey": wrapped_manifest_key,
        "Lockdown": {
            "DeviceName": "Fish Taco",
            "ProductType": "iPhone17,1",
            "ProductVersion": "27.0.1",
            "UniqueDeviceID": src_dir.name,
        },
        "Applications": {},
    }
    (src_dir / "Manifest.plist").write_bytes(plistlib.dumps(manifest_plist, fmt=plistlib.FMT_BINARY))
    (src_dir / "Info.plist").write_bytes(
        plistlib.dumps(
            {
                "Device Name": "Fish Taco",
                "Target Identifier": src_dir.name,
                "Product Version": "27.0.1",
                "Applications": {},
                "Installed Applications": [],
            },
            fmt=plistlib.FMT_XML,
        )
    )
    (src_dir / "Status.plist").write_bytes(
        plistlib.dumps(
            {"BackupState": "new", "IsFullBackup": True, "SnapshotState": "finished", "Version": "3.3"},
            fmt=plistlib.FMT_BINARY,
        )
    )

    # 1. Analyze backup and verify exact iMessage media breakdown
    report = analyze_backup(src_dir, password=pw)
    im = report["imessage_media"]
    assert im is not None
    assert im["total_messages"] == 7
    assert im["image_count"] == 3
    assert im["image_bytes"] == 5000 + 4000 + 3000
    assert im["video_count"] == 1
    assert im["video_bytes"] == 12000
    assert im["sticker_count"] == 2
    assert im["sticker_bytes"] == 1200 + 1400
    assert im["image_only_messages"] == 1
    assert im["mixed_text_image_messages"] == 2

    # 2. Prune with strip_images=True, strip_videos=False, preserve_stickers=True, delete_empty_media_messages=True
    out_dir = tmp_path / "out_img" / src_dir.name
    res = prune_backup(
        source_dir=src_dir,
        output_dir=out_dir,
        selected_slices=["messages"],
        password=pw,
        message_clean=MessageCleanOptions(
            strip_images=True,
            strip_videos=False,
            preserve_stickers=True,
            delete_empty_media_messages=True,
        ),
    )

    assert res.verification["passed"] is True
    summary = res.message_clean_summary
    assert summary is not None
    assert summary["deleted_images"] == 3
    assert summary["deleted_videos"] == 0
    assert summary["preserved_stickers"] == 2
    assert summary["deleted_empty_messages"] == 1  # only message 2 (pure image-only)
    assert summary["updated_mixed_messages"] == 2  # messages 3 and 7 kept!

    # 3. Independently decrypt output Manifest.db + re-encrypted sms.db and verify contents & Digest/Size!
    with open_decrypted_manifest_with_keybag(out_dir, password=pw) as (db_path, enc, _, kb):
        assert enc is True
        assert kb is not None
        with closing(sqlite3.connect(db_path)) as mconn:
            kept_paths = {
                (d, r) for d, r in mconn.execute("SELECT domain, relativePath FROM Files").fetchall()
            }
            # Images AND preview thumbnail must be gone from Manifest.db
            assert ("MediaDomain", "Library/SMS/Attachments/aa/01/UUID-IMG1/photo1.heic") not in kept_paths
            assert ("MediaDomain", "Library/SMS/Attachments/aa/01/UUID-IMG1/photo1-preview.ktx") not in kept_paths
            assert ("MediaDomain", "Library/SMS/Attachments/bb/02/UUID-IMG2/sunset.jpg") not in kept_paths
            assert ("MediaDomain", "Library/SMS/Attachments/ff/06/UUID-IMG3/caption.jpg") not in kept_paths
            # Both stickers AND the video must still be present
            assert ("MediaDomain", "Library/SMS/Attachments/cc/03/UUID-STK1/cat.png") in kept_paths
            assert ("MediaDomain", "Library/SMS/Attachments/dd/04/UUID-STK2/dog.heic") in kept_paths
            assert ("MediaDomain", "Library/SMS/Attachments/ee/05/UUID-VID1/clip.mov") in kept_paths

            # Decrypt the re-encrypted sms.db and verify MBFile Size & Digest match!
            sms_fid, sms_blob = mconn.execute(
                "SELECT fileID, file FROM Files WHERE domain='HomeDomain' AND relativePath='Library/SMS/sms.db'"
            ).fetchone()
            enc_sms_bytes = (out_dir / sms_fid[:2] / sms_fid).read_bytes()
            enc_key = extract_mbfile_encryption_key(sms_blob)
            assert enc_key is not None
            dec_sms_bytes = decrypt_backup_file_bytes(enc_sms_bytes, enc_key, kb)

            # Verify MBFile Digest & Size were updated to match the cleaned sms.db plaintext
            archived = plistlib.loads(sms_blob)
            objs = archived["$objects"]
            root = objs[archived["$top"]["root"].data]
            assert root["Size"] == len(dec_sms_bytes)
            assert objs[root["Digest"].data]["NS.data"] == hashlib.sha1(dec_sms_bytes).digest()

            # Inspect cleaned sms.db rows & verify Apple trigger is still intact!
            check_db = tmp_path / "cleaned_sms_check.db"
            check_db.write_bytes(dec_sms_bytes)
            with closing(sqlite3.connect(check_db)) as sconn:
                assert sconn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                msg_rows = dict(sconn.execute("SELECT ROWID, text FROM message").fetchall())
                assert 1 in msg_rows and msg_rows[1] == "Hey grab coffee?"
                assert 2 not in msg_rows  # empty image-only bubble removed!
                assert 3 in msg_rows and msg_rows[3] == "Check out this sunset!"
                assert 4 in msg_rows  # sticker 1 preserved
                assert 5 in msg_rows  # placed sticker 2 preserved
                assert 6 in msg_rows  # video preserved
                assert 7 in msg_rows  # attributedBody-only text message preserved!

                # cache_has_attachments updated to 0 on mixed messages 3 and 7
                assert sconn.execute("SELECT cache_has_attachments FROM message WHERE ROWID = 3").fetchone()[0] == 0
                assert sconn.execute("SELECT cache_has_attachments FROM message WHERE ROWID = 7").fetchone()[0] == 0

                # Remaining attachments: ONLY stickers (12, 13) + video (14)
                att_ids = {r[0] for r in sconn.execute("SELECT ROWID FROM attachment").fetchall()}
                assert att_ids == {12, 13, 14}

                # Original Apple trigger preserved intact
                triggers = [r[0] for r in sconn.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()]
                assert "delete_attachment_files" in triggers

    # 4. Also test No-Wipe In-Place Shrink mode (0-byte overwrites + cleaned sms.db + protected sibling slices!)
    inplace_dir = tmp_path / "out_inplace" / src_dir.name
    inplace_res = build_in_place_imessage_shrink(
        source_dir=src_dir,
        output_dir=inplace_dir,
        message_clean=MessageCleanOptions(
            strip_images=True,
            strip_videos=False,
            preserve_stickers=True,
            delete_empty_media_messages=True,
        ),
        password=pw,
        preserve_layout_settings=True,
    )
    assert inplace_res.mode == "in_place_shrink"
    assert inplace_res.has_system_files is True
    assert inplace_res.verification["passed"] is True
    check_names = {c["name"]: c["passed"] for c in inplace_res.verification["checks"]}
    assert check_names.get("Messages database (sms.db) integrity") is True
    # 3 images + 1 preview .ktx = 4 zero-byte overwrites
    assert inplace_res.zeroed_blobs == 4
    assert inplace_res.dropped_bytes == 5000 + 500 + 4000 + 3000

    with open_decrypted_manifest_with_keybag(inplace_dir, password=pw) as (db_path, enc, _, kb):
        assert enc is True
        assert kb is not None
        with closing(sqlite3.connect(db_path)) as mconn:
            file_rows = mconn.execute(
                "SELECT fileID, domain, relativePath, file FROM Files WHERE flags = 1"
            ).fetchall()
            kept_regular = {(d, r) for _, d, r, _ in file_rows}
            assert kept_regular == {
                ("HomeDomain", "Library/SMS/sms.db"),
                ("HomeDomain", "Library/SpringBoard/IconState.plist"),
                ("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb"),
                ("KeychainDomain", "keychain-backup.plist"),
                ("MediaDomain", "Library/SMS/Attachments/aa/01/UUID-IMG1/photo1.heic"),
                ("MediaDomain", "Library/SMS/Attachments/aa/01/UUID-IMG1/photo1-preview.ktx"),
                ("MediaDomain", "Library/SMS/Attachments/bb/02/UUID-IMG2/sunset.jpg"),
                ("MediaDomain", "Library/SMS/Attachments/ff/06/UUID-IMG3/caption.jpg"),
            }
            # PosterBoard & LockBackground must be strictly excluded!
            assert ("HomeDomain", "Library/SpringBoard/LockBackground.cpbitmap") not in kept_regular
            assert ("HomeDomain", "Library/Preferences/com.apple.PosterBoard.plist") not in kept_regular
            # Every overwritten image blob must decrypt to exactly 0 bytes with matching Size=0 & Digest=sha1(b"")
            empty_sha1 = hashlib.sha1(b"").digest()
            for fid, dom, rel, blob in file_rows:
                if dom == "MediaDomain":
                    enc_key = extract_mbfile_encryption_key(blob)
                    assert enc_key is not None
                    raw = (inplace_dir / fid[:2] / fid).read_bytes()
                    assert decrypt_backup_file_bytes(raw, enc_key, kb) == b""
                    archived = plistlib.loads(blob)
                    objs = archived["$objects"]
                    root = objs[archived["$top"]["root"].data]
                    assert root["Size"] == 0
                    assert objs[root["Digest"].data]["NS.data"] == empty_sha1


def test_discover_nested_backups_and_pruned_flag(tmp_path: Path) -> None:
    backups_root = tmp_path / "Backups"
    nested_backup = _create_synthetic_backup(backups_root / "backup-20261227-1200", encrypted=False)

    output_root = tmp_path / "iPhoneBackupSlicer-Output"
    pruned_dir = output_root / "sliced-20261227-1205" / nested_backup.name
    res = prune_backup(
        source_dir=nested_backup,
        output_dir=pruned_dir,
        selected_slices=["photos"],
    )
    assert res.verification["passed"] is True

    discovered = discover_local_backups(extra_roots=[backups_root, output_root])
    by_path = {d["path"]: d for d in discovered}
    assert str(nested_backup.resolve()) in by_path or str(nested_backup) in by_path
    full_entry = by_path.get(str(nested_backup)) or by_path[str(nested_backup.resolve())]
    pruned_entry = by_path.get(str(pruned_dir)) or by_path[str(pruned_dir.resolve())]
    assert full_entry["is_pruned"] is False
    assert pruned_entry["is_pruned"] is True

