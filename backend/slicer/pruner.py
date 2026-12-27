"""Non-destructive, APFS-clone-powered iOS backup pruner and integrity verifier."""

from __future__ import annotations

import ctypes
import os
import plistlib
import shutil
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from .crypto import (
    ParsedKeybag,
    decrypt_backup_file_bytes,
    encrypt_backup_file_bytes,
    encrypt_manifest_db_bytes,
    extract_mbfile_encryption_key,
    open_decrypted_manifest_with_keybag,
    update_mbfile_blob_metadata,
)
from .manifest import (
    SLICE_BY_ID,
    _match_layout_settings,
    _match_photos,
    match_app_domain,
    parse_mbfile_metadata,
)
from .messages_cleaner import (
    SMS_DB_COMPANIONS,
    SMS_DB_RELPATH,
    SMS_DOMAIN,
    MessageCleanOptions,
    MessageCleanResult,
    _detect_digest_and_size_mode,
    clean_imessage_media,
)

# macOS APFS copy-on-write clonefile(2)
_LIBSYSTEM: Optional[ctypes.CDLL] = None
try:
    _LIBSYSTEM = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    _LIBSYSTEM.clonefile.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
    _LIBSYSTEM.clonefile.restype = ctypes.c_int
except OSError:
    _LIBSYSTEM = None

SQLITE_COMPANION_SUFFIXES = ("-wal", "-shm", "-journal")
SQLITE_DB_EXTENSIONS = (".sqlite", ".sqlite3", ".db", ".sqlitedb", ".storedata")


def clone_or_copy_file(src: Path, dst: Path) -> str:
    """Clone ``src`` to ``dst`` with APFS copy-on-write when available, else copy2.

    Returns ``"clone"`` if APFS CoW succeeded, otherwise ``"copy"``.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    if _LIBSYSTEM is not None:
        rc = _LIBSYSTEM.clonefile(os.fsencode(src), os.fsencode(dst), 0)
        if rc == 0:
            return "clone"
    shutil.copy2(src, dst)
    return "copy"


def _ancestor_paths(relative_path: str) -> list[str]:
    """Return every parent directory path (including root ``""``) for ``relative_path``."""
    ancestors = [""]
    if not relative_path:
        return ancestors
    parts = relative_path.strip("/").split("/")
    for idx in range(1, len(parts)):
        ancestors.append("/".join(parts[:idx]))
    return ancestors


def _matches_selection(
    domain: str,
    rel_path: str,
    selected_slices: set[str],
    selected_apps: set[str],
    include_photo_thumbnails: bool,
) -> bool:
    for slice_id in selected_slices:
        sdef = SLICE_BY_ID.get(slice_id)
        if sdef is None:
            continue
        if slice_id == "photos":
            if _match_photos(domain, rel_path, include_thumbnails=include_photo_thumbnails):
                return True
        elif sdef.matcher(domain, rel_path):
            return True
    if selected_apps and match_app_domain(domain, selected_apps) is not None:
        return True
    return False


@dataclass
class PruneResult:
    source_dir: str
    output_dir: str
    is_encrypted: bool
    selected_slices: list[str]
    selected_apps: list[str]
    kept_files: int
    kept_directories: int
    kept_symlinks: int
    dropped_rows: int
    kept_bytes: int
    dropped_bytes: int
    cloned_blobs: int
    copied_blobs: int
    has_system_files: bool
    warnings: list[str] = field(default_factory=list)
    verification: dict[str, Any] = field(default_factory=dict)
    message_clean_summary: Optional[dict[str, Any]] = None
    mode: str = "clean_slate"
    zeroed_blobs: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_dir": self.source_dir,
            "output_dir": self.output_dir,
            "is_encrypted": self.is_encrypted,
            "selected_slices": self.selected_slices,
            "selected_apps": self.selected_apps,
            "kept_files": self.kept_files,
            "kept_directories": self.kept_directories,
            "kept_symlinks": self.kept_symlinks,
            "dropped_rows": self.dropped_rows,
            "kept_bytes": self.kept_bytes,
            "dropped_bytes": self.dropped_bytes,
            "cloned_blobs": self.cloned_blobs,
            "copied_blobs": self.copied_blobs,
            "has_system_files": self.has_system_files,
            "warnings": self.warnings,
            "verification": self.verification,
            "message_clean_summary": self.message_clean_summary,
            "mode": self.mode,
            "zeroed_blobs": self.zeroed_blobs,
        }


def _make_zero_byte_replacement(
    src_blob_path: Path,
    mbfile_blob: bytes,
    is_encrypted: bool,
    keybag: Optional[ParsedKeybag],
) -> tuple[bytes, bytes]:
    """Create a 0-byte replacement blob (re-encrypted if encrypted) and updated MBFile plist."""
    import hashlib

    orig_raw = src_blob_path.read_bytes()
    if is_encrypted:
        assert keybag is not None
        enc_key = extract_mbfile_encryption_key(mbfile_blob)
        if not enc_key:
            raise RuntimeError("Encrypted backup file is missing per-file EncryptionKey.")
        orig_plain = decrypt_backup_file_bytes(orig_raw, enc_key, keybag)
        new_plain = b""
        new_raw = encrypt_backup_file_bytes(new_plain, enc_key, keybag)
    else:
        orig_plain = orig_raw
        new_plain = b""
        new_raw = b""

    digest_mode, size_mode = _detect_digest_and_size_mode(mbfile_blob, orig_raw, orig_plain)
    if digest_mode == "sha1_plain":
        new_digest = hashlib.sha1(new_plain).digest()
    elif digest_mode == "sha1_raw":
        new_digest = hashlib.sha1(new_raw).digest()
    elif digest_mode == "sha256_plain":
        new_digest = hashlib.sha256(new_plain).digest()
    else:
        new_digest = hashlib.sha256(new_raw).digest()

    new_size = len(new_plain) if size_mode == "plain" else len(new_raw)
    updated_mbfile = update_mbfile_blob_metadata(mbfile_blob, new_size=new_size, new_digest=new_digest)
    return new_raw, updated_mbfile


# Sibling core user slices automatically retained during In-Place iMessage Shrink so
# iOS 27's per-domain HomeDomain replacement never clears Contacts, Keychain, Health, etc.
IN_PLACE_PROTECTED_SLICES = (
    "keychain",
    "wifi_bluetooth",
    "contacts",
    "call_history",
    "health",
    "calendars_reminders",
    "voice_memos",
    "safari",
    "wallet",
)


def _matches_in_place_protected_data(domain: str, rel: str, preserve_layout_settings: bool) -> bool:
    for slice_id in IN_PLACE_PROTECTED_SLICES:
        sdef = SLICE_BY_ID.get(slice_id)
        if sdef is not None and sdef.matcher(domain, rel):
            return True
    if preserve_layout_settings and _match_layout_settings(domain, rel):
        return True
    return False


def build_in_place_imessage_shrink(
    source_dir: Path,
    output_dir: Path,
    message_clean: MessageCleanOptions,
    password: Optional[str] = None,
    overwrite: bool = False,
    preserve_layout_settings: bool = True,
    progress_callback: Optional[Callable[[float, str], None]] = None,
) -> PruneResult:
    """Build a lightweight No-Wipe In-Place iMessage shrink backup.

    Instead of erasing the iPhone, this creates an additive partial restore containing ONLY:
      1. The cleaned, re-encrypted ``HomeDomain/Library/SMS/sms.db`` (texts & stickers preserved).
      2. 0-byte overwrites for ``sms.db-wal`` / ``sms.db-shm`` (if present) so stale WAL frames
         already on the live iPhone cannot conflict with the cleaned ``sms.db``.
      3. 0-byte overwrites for every stripped image/video file (and exclusive preview thumbnails)
         under ``MediaDomain/Library/SMS/Attachments/``, reclaiming ~99.9% of their storage on
         disk without touching Photos, installed apps, Keychain, or device settings.
      4. When ``preserve_layout_settings=True``, also clones your Home Screen icon layout
         (``IconState.plist``), widgets, wallpapers, and iOS settings (~a few MB) so iOS
         Partial Setup does not reset your app locations or preferences.
    """
    source_dir = source_dir.resolve()
    output_dir = output_dir.resolve()
    if source_dir == output_dir:
        raise ValueError("Output directory must be different from the source backup directory.")
    if source_dir in output_dir.parents:
        raise ValueError("Output directory cannot be placed inside the source backup directory.")
    if not message_clean.enabled:
        raise ValueError("Enable at least one option (Delete Images or Delete Videos) for in-place shrink.")

    if output_dir.exists():
        if not overwrite:
            raise FileExistsError(f"Output directory already exists: {output_dir}")
        shutil.rmtree(output_dir)

    def emit(pct: float, msg: str) -> None:
        if progress_callback is not None:
            progress_callback(pct, msg)

    emit(5.0, "Unlocking source Manifest.db for In-Place iMessage Shrink...")
    warnings: list[str] = []

    with open_decrypted_manifest_with_keybag(source_dir, password=password) as (
        src_sqlite_path,
        is_encrypted,
        manifest_key,
        keybag,
    ):
        fd, work_db_name = tempfile.mkstemp(prefix="slicer-inplace-", suffix=".sqlite3")
        os.close(fd)
        work_db_path = Path(work_db_name)
        try:
            shutil.copy2(src_sqlite_path, work_db_path)

            with closing(sqlite3.connect(work_db_path)) as conn:
                rows = conn.execute(
                    "SELECT fileID, domain, relativePath, flags, file FROM Files"
                ).fetchall()

                by_key: dict[tuple[str, str], tuple[str, int, Optional[bytes]]] = {}
                media_sms_sizes: dict[str, int] = {}
                for file_id, domain, rel_path, flags, file_blob in rows:
                    rel = rel_path or ""
                    by_key[(domain, rel)] = (file_id, int(flags), file_blob)
                    if domain == "MediaDomain" and int(flags) == 1 and rel.startswith("Library/SMS/"):
                        media_sms_sizes[rel] = int(parse_mbfile_metadata(file_blob).get("Size") or 0)

                emit(18.0, "Cleaning sms.db (preserving texts & stickers)...")
                msg_clean_result = clean_imessage_media(
                    backup_dir=source_dir,
                    manifest_conn=conn,
                    is_encrypted=is_encrypted,
                    keybag=keybag,
                    options=message_clean,
                    manifest_file_sizes=media_sms_sizes,
                )
                warnings.extend(msg_clean_result.warnings)

                if (
                    msg_clean_result.updated_sms_db_bytes is None
                    or msg_clean_result.updated_sms_mbfile_blob is None
                ):
                    raise ValueError(
                        "No matching iMessage images/videos were found to remove (nothing to shrink)."
                    )

                sms_entry = by_key.get((SMS_DOMAIN, SMS_DB_RELPATH))
                if sms_entry is None:
                    raise FileNotFoundError("HomeDomain/Library/SMS/sms.db not found in Manifest.db.")
                sms_file_id = sms_entry[0]

                # Identify all regular files to overwrite with 0 bytes:
                # 1. Stripped MediaDomain attachment files & exclusive UUID preview thumbnails
                # 2. sms.db-wal / sms.db-shm / sms.db-journal (if present) so stale live WAL is cleared
                zero_targets: list[tuple[str, str, str, bytes]] = []  # (file_id, domain, rel, mbfile_blob)
                reclaimed_bytes = 0

                for file_id, domain, rel_path, flags, file_blob in rows:
                    rel = rel_path or ""
                    if int(flags) != 1 or not file_blob:
                        continue
                    src_blob = source_dir / file_id[:2] / file_id
                    if not src_blob.is_file():
                        continue

                    if domain == SMS_DOMAIN and rel in SMS_DB_COMPANIONS:
                        zero_targets.append((file_id, domain, rel, file_blob))
                        continue

                    if domain == "MediaDomain":
                        matched = rel in msg_clean_result.dropped_media_relpaths
                        if not matched:
                            for ddir in msg_clean_result.dropped_media_dirs:
                                if rel == ddir or rel.startswith(f"{ddir}/"):
                                    matched = True
                                    break
                        if matched:
                            reclaimed_bytes += int(parse_mbfile_metadata(file_blob).get("Size") or 0)
                            zero_targets.append((file_id, domain, rel, file_blob))

                # Automatically clone small sibling core user slices (Contacts, Keychain, Wi-Fi,
                # Call History, Health, Calendars, Voice Memos, Safari, Wallet) plus optional
                # safe Home Screen layout & settings so iOS 27's per-domain HomeDomain replacement
                # never clears other core data during an In-Place iMessage Shrink!
                preserved_clone_entries: list[tuple[str, str, str, int]] = []  # (file_id, domain, rel, size)
                preserved_bytes = 0
                zero_target_keys = {(dom, rel) for _fid, dom, rel, _blob in zero_targets}
                for file_id, domain, rel_path, flags, file_blob in rows:
                    rel = rel_path or ""
                    if int(flags) != 1:
                        continue
                    if domain == SMS_DOMAIN and (rel == SMS_DB_RELPATH or rel in SMS_DB_COMPANIONS):
                        continue
                    if (domain, rel) in zero_target_keys:
                        continue
                    if _matches_in_place_protected_data(domain, rel, preserve_layout_settings):
                        src_blob = source_dir / file_id[:2] / file_id
                        if src_blob.is_file():
                            sz = int(parse_mbfile_metadata(file_blob).get("Size") or 0)
                            preserved_clone_entries.append((file_id, domain, rel, sz))
                            preserved_bytes += sz

                # Build kept_keys: cleaned sms.db + zero-byte targets + protected sibling slices + all ancestor dirs
                kept_keys: set[tuple[str, str]] = {(SMS_DOMAIN, SMS_DB_RELPATH)}
                for _fid, dom, rel, _blob in zero_targets:
                    kept_keys.add((dom, rel))
                for _fid, dom, rel, _sz in preserved_clone_entries:
                    kept_keys.add((dom, rel))

                # Include SQLite WAL/SHM companions for any preserved sibling DBs (e.g. AddressBook, CallHistory)
                companion_clone_additions: list[tuple[str, str, str, int]] = []
                for dom, rel in list(kept_keys):
                    if dom == SMS_DOMAIN and rel == SMS_DB_RELPATH:
                        continue
                    lower = rel.lower()
                    if any(lower.endswith(ext) for ext in SQLITE_DB_EXTENSIONS):
                        for suffix in SQLITE_COMPANION_SUFFIXES:
                            cand = (dom, f"{rel}{suffix}")
                            if cand in by_key and cand not in kept_keys:
                                c_fid, c_flags, c_blob = by_key[cand]
                                if c_flags == 1 and (source_dir / c_fid[:2] / c_fid).is_file():
                                    sz = int(parse_mbfile_metadata(c_blob).get("Size") or 0)
                                    kept_keys.add(cand)
                                    companion_clone_additions.append((c_fid, dom, f"{rel}{suffix}", sz))
                                    preserved_bytes += sz
                preserved_clone_entries.extend(companion_clone_additions)

                required_dirs: set[tuple[str, str]] = set()
                for dom, rel in list(kept_keys):
                    for anc in _ancestor_paths(rel):
                        required_dirs.add((dom, anc))
                for dir_key in required_dirs:
                    if dir_key in by_key and by_key[dir_key][1] == 2:
                        kept_keys.add(dir_key)

                delete_keys = [
                    (domain, rel_path)
                    for _fid, domain, rel_path, _flags, _blob in rows
                    if (domain, rel_path or "") not in kept_keys
                ]

                emit(40.0, f"Generating 0-byte overwrites for {len(zero_targets):,} stripped files...")
                output_dir.mkdir(parents=True, exist_ok=True)

                # Write cleaned sms.db
                sms_dst = output_dir / sms_file_id[:2] / sms_file_id
                sms_dst.parent.mkdir(parents=True, exist_ok=True)
                sms_dst.write_bytes(msg_clean_result.updated_sms_db_bytes)
                conn.execute(
                    "UPDATE Files SET file = ? WHERE fileID = ?",
                    (msg_clean_result.updated_sms_mbfile_blob, sms_file_id),
                )

                # APFS-clone preserved core sibling & layout/settings blobs
                cloned_preserved = 0
                copied_preserved = 0
                for fid, _dom, _rel, _sz in preserved_clone_entries:
                    src_blob = source_dir / fid[:2] / fid
                    dst_blob = output_dir / fid[:2] / fid
                    if clone_or_copy_file(src_blob, dst_blob) == "clone":
                        cloned_preserved += 1
                    else:
                        copied_preserved += 1

                # Write 0-byte encrypted/plain overwrites and update their MBFile Size & Digest
                total_z = len(zero_targets)
                zero_updates: list[tuple[bytes, str]] = []
                for idx, (fid, _dom, _rel, orig_blob) in enumerate(zero_targets):
                    src_blob = source_dir / fid[:2] / fid
                    new_raw, updated_blob = _make_zero_byte_replacement(
                        src_blob, orig_blob, is_encrypted=is_encrypted, keybag=keybag
                    )
                    dst_blob = output_dir / fid[:2] / fid
                    dst_blob.parent.mkdir(parents=True, exist_ok=True)
                    dst_blob.write_bytes(new_raw)
                    zero_updates.append((updated_blob, fid))
                    if total_z > 0 and (idx % 200 == 0 or idx == total_z - 1):
                        pct = 40.0 + 38.0 * ((idx + 1) / total_z)
                        emit(pct, f"Prepared {idx + 1:,} / {total_z:,} zero-byte overwrites...")

                if zero_updates:
                    conn.executemany("UPDATE Files SET file = ? WHERE fileID = ?", zero_updates)
                if delete_keys:
                    conn.executemany(
                        "DELETE FROM Files WHERE domain = ? AND relativePath = ?",
                        delete_keys,
                    )
                conn.commit()
                conn.execute("PRAGMA journal_mode=DELETE")
                conn.execute("VACUUM")
                integrity = conn.execute("PRAGMA integrity_check").fetchone()
                if not integrity or integrity[0] != "ok":
                    raise RuntimeError(f"In-place Manifest.db failed integrity check: {integrity}")

                kept_files = 1 + len(zero_targets) + len(preserved_clone_entries)
                kept_dirs = sum(1 for k in kept_keys if by_key[k][1] == 2)
                has_system_files = any(
                    d in ("KeychainDomain", "SystemPreferencesDomain", "RootDomain")
                    for d, _ in kept_keys
                )

            emit(84.0, "Writing Manifest.db, Manifest.plist, Info.plist, and Status.plist...")
            plaintext_db = work_db_path.read_bytes()
            if is_encrypted:
                assert manifest_key is not None
                (output_dir / "Manifest.db").write_bytes(
                    encrypt_manifest_db_bytes(
                        plaintext_db,
                        manifest_key,
                        use_pkcs7=bool(keybag and keybag.manifest_uses_pkcs7),
                    )
                )
            else:
                (output_dir / "Manifest.db").write_bytes(plaintext_db)
        finally:
            work_db_path.unlink(missing_ok=True)
            for suffix in SQLITE_COMPANION_SUFFIXES:
                Path(f"{work_db_path}{suffix}").unlink(missing_ok=True)

        # Manifest.plist (no apps — leaves all existing installed apps untouched!)
        manifest_plist = plistlib.loads((source_dir / "Manifest.plist").read_bytes())
        if isinstance(manifest_plist.get("Applications"), dict):
            manifest_plist["Applications"] = {}
        manifest_plist["Date"] = datetime.now(timezone.utc).replace(tzinfo=None)
        (output_dir / "Manifest.plist").write_bytes(
            plistlib.dumps(manifest_plist, fmt=plistlib.FMT_BINARY)
        )

        # Info.plist (no apps to reinstall!)
        info_path = source_dir / "Info.plist"
        if info_path.is_file():
            info_plist = plistlib.loads(info_path.read_bytes())
            if isinstance(info_plist.get("Applications"), dict):
                info_plist["Applications"] = {}
            if isinstance(info_plist.get("Installed Applications"), list):
                info_plist["Installed Applications"] = []
            info_plist["Last Backup Date"] = datetime.now(timezone.utc).replace(tzinfo=None)
            (output_dir / "Info.plist").write_bytes(plistlib.dumps(info_plist, fmt=plistlib.FMT_XML))

        # Status.plist
        status_path = source_dir / "Status.plist"
        status_plist = (
            plistlib.loads(status_path.read_bytes())
            if status_path.is_file()
            else {"BackupState": "new", "Version": "3.3"}
        )
        status_plist["SnapshotState"] = "finished"
        status_plist["IsFullBackup"] = True
        status_plist["Date"] = datetime.now(timezone.utc).replace(tzinfo=None)
        (output_dir / "Status.plist").write_bytes(
            plistlib.dumps(status_plist, fmt=plistlib.FMT_BINARY)
        )

    emit(92.0, "Running post-build integrity verification...")
    verification = verify_backup(output_dir, password=password)
    emit(100.0, "In-Place iMessage Shrink backup built and verified!")

    in_place_slices = ["messages", *IN_PLACE_PROTECTED_SLICES]
    if preserve_layout_settings:
        in_place_slices.append("layout_settings")

    return PruneResult(
        source_dir=str(source_dir),
        output_dir=str(output_dir),
        is_encrypted=is_encrypted,
        selected_slices=sorted(set(in_place_slices)),
        selected_apps=[],
        kept_files=kept_files,
        kept_directories=kept_dirs,
        kept_symlinks=0,
        dropped_rows=len(delete_keys),
        kept_bytes=len(msg_clean_result.updated_sms_db_bytes) + preserved_bytes,
        dropped_bytes=reclaimed_bytes,
        cloned_blobs=cloned_preserved,
        copied_blobs=1 + len(zero_targets) + copied_preserved,
        has_system_files=has_system_files,
        warnings=warnings,
        verification=verification,
        message_clean_summary=msg_clean_result.to_summary_dict(),
        mode="in_place_shrink",
        zeroed_blobs=len(zero_targets),
    )


def prune_backup(
    source_dir: Path,
    output_dir: Path,
    selected_slices: list[str],
    selected_apps: Optional[list[str]] = None,
    password: Optional[str] = None,
    include_photo_thumbnails: bool = False,
    overwrite: bool = False,
    progress_callback: Optional[Callable[[float, str], None]] = None,
    message_clean: Optional[MessageCleanOptions] = None,
) -> PruneResult:
    """Build a verified, non-destructive pruned copy of an iOS backup.

    Original files in ``source_dir`` are never modified. Retained encrypted/unencrypted
    file blobs are APFS-cloned (zero extra disk space on APFS) into ``output_dir``.
    """
    source_dir = source_dir.resolve()
    output_dir = output_dir.resolve()
    if source_dir == output_dir:
        raise ValueError("Output directory must be different from the source backup directory.")
    if source_dir in output_dir.parents:
        raise ValueError("Output directory cannot be placed inside the source backup directory.")

    if output_dir.exists():
        if not overwrite:
            raise FileExistsError(f"Output directory already exists: {output_dir}")
        shutil.rmtree(output_dir)

    slice_set = {s for s in selected_slices if s in SLICE_BY_ID}
    app_set = set(selected_apps or [])
    if not slice_set and not app_set:
        raise ValueError("Select at least one data slice or app to include in the pruned backup.")

    def emit(pct: float, msg: str) -> None:
        if progress_callback is not None:
            progress_callback(pct, msg)

    emit(5.0, "Unlocking and reading source Manifest.db...")
    warnings: list[str] = []

    with open_decrypted_manifest_with_keybag(source_dir, password=password) as (
        src_sqlite_path,
        is_encrypted,
        manifest_key,
        keybag,
    ):
        # Copy decrypted SQLite to a working temp file so source Manifest.db is never touched
        fd, work_db_name = tempfile.mkstemp(prefix="slicer-work-", suffix=".sqlite3")
        os.close(fd)
        work_db_path = Path(work_db_name)
        msg_clean_result: Optional[MessageCleanResult] = None
        sms_override_file_id: Optional[str] = None
        try:
            shutil.copy2(src_sqlite_path, work_db_path)

            emit(15.0, "Scanning manifest entries and resolving dependencies...")
            with closing(sqlite3.connect(work_db_path)) as conn:
                rows = conn.execute(
                    "SELECT fileID, domain, relativePath, flags, file FROM Files"
                ).fetchall()

                # Index rows by (domain, rel_path) for parent-dir and WAL/SHM resolution
                by_key: dict[tuple[str, str], tuple[str, int, Optional[bytes]]] = {}
                media_sms_sizes: dict[str, int] = {}
                for file_id, domain, rel_path, flags, file_blob in rows:
                    rel = rel_path or ""
                    by_key[(domain, rel)] = (file_id, int(flags), file_blob)
                    if domain == "MediaDomain" and int(flags) == 1 and rel.startswith("Library/SMS/"):
                        media_sms_sizes[rel] = int(parse_mbfile_metadata(file_blob).get("Size") or 0)

                # Optional: strip iMessage images/videos from sms.db while preserving texts & stickers
                dropped_sms_media_paths: set[str] = set()
                dropped_sms_media_dirs: set[str] = set()
                drop_sms_companions = False
                if message_clean is not None and message_clean.enabled and "messages" in slice_set:
                    emit(22.0, "Cleaning selected iMessage media inside sms.db (preserving texts & stickers)...")
                    msg_clean_result = clean_imessage_media(
                        backup_dir=source_dir,
                        manifest_conn=conn,
                        is_encrypted=is_encrypted,
                        keybag=keybag,
                        options=message_clean,
                        manifest_file_sizes=media_sms_sizes,
                    )
                    warnings.extend(msg_clean_result.warnings)
                    dropped_sms_media_paths = msg_clean_result.dropped_media_relpaths
                    dropped_sms_media_dirs = msg_clean_result.dropped_media_dirs
                    if (
                        msg_clean_result.updated_sms_db_bytes is not None
                        and msg_clean_result.updated_sms_mbfile_blob is not None
                    ):
                        drop_sms_companions = True
                        sms_entry = by_key.get((SMS_DOMAIN, SMS_DB_RELPATH))
                        if sms_entry is not None:
                            sms_override_file_id = sms_entry[0]

                def _is_stripped_sms_media(dom: str, rel: str) -> bool:
                    if drop_sms_companions and dom == SMS_DOMAIN and rel in SMS_DB_COMPANIONS:
                        return True
                    if dom != "MediaDomain":
                        return False
                    if rel in dropped_sms_media_paths:
                        return True
                    for ddir in dropped_sms_media_dirs:
                        if rel == ddir or rel.startswith(f"{ddir}/"):
                            return True
                    return False

                kept_keys: set[tuple[str, str]] = set()
                kept_regular_file_ids: list[str] = []
                kept_bytes = 0
                dropped_bytes = 0

                # Pass 1: select matching files/symlinks (flags != 2)
                for file_id, domain, rel_path, flags, file_blob in rows:
                    rel = rel_path or ""
                    flags_int = int(flags)
                    if flags_int == 2:
                        continue
                    if _is_stripped_sms_media(domain, rel) or not _matches_selection(
                        domain, rel, slice_set, app_set, include_photo_thumbnails
                    ):
                        if flags_int == 1:
                            dropped_bytes += int(parse_mbfile_metadata(file_blob).get("Size") or 0)
                        continue

                    # Guard against missing blobs on disk (prevents MBErrorDomain/205 on restore)
                    if flags_int == 1:
                        blob_src = source_dir / file_id[:2] / file_id
                        if not blob_src.is_file():
                            warnings.append(
                                f"Skipped missing blob {file_id} ({domain}/{rel}) to prevent MBErrorDomain/205."
                            )
                            continue
                        kept_bytes += int(parse_mbfile_metadata(file_blob).get("Size") or 0)
                        kept_regular_file_ids.append(file_id)

                    kept_keys.add((domain, rel))

                # Pass 2: include companion SQLite -wal/-shm/-journal files for any retained DB
                companion_additions: list[tuple[str, str]] = []
                for domain, rel in list(kept_keys):
                    lower = rel.lower()
                    if any(lower.endswith(ext) for ext in SQLITE_DB_EXTENSIONS):
                        for suffix in SQLITE_COMPANION_SUFFIXES:
                            cand_rel = f"{rel}{suffix}"
                            if _is_stripped_sms_media(domain, cand_rel):
                                continue
                            cand = (domain, cand_rel)
                            if cand in by_key and cand not in kept_keys:
                                c_fid, c_flags, c_blob = by_key[cand]
                                if c_flags == 1:
                                    c_src = source_dir / c_fid[:2] / c_fid
                                    if c_src.is_file():
                                        companion_additions.append(cand)
                                        kept_regular_file_ids.append(c_fid)
                                        kept_bytes += int(
                                            parse_mbfile_metadata(c_blob).get("Size") or 0
                                        )
                kept_keys.update(companion_additions)

                # Pass 3: include every ancestor directory row (flags == 2) for every kept entry
                required_dirs: set[tuple[str, str]] = set()
                for domain, rel in kept_keys:
                    for anc in _ancestor_paths(rel):
                        required_dirs.add((domain, anc))
                for dir_key in required_dirs:
                    if dir_key in by_key and by_key[dir_key][1] == 2:
                        kept_keys.add(dir_key)

                # Also retain explicit empty directory rows matching selected slices/apps if present
                for file_id, domain, rel_path, flags, _ in rows:
                    rel = rel_path or ""
                    if int(flags) == 2 and (domain, rel) not in kept_keys:
                        if _is_stripped_sms_media(domain, rel):
                            continue
                        if _matches_selection(domain, rel, slice_set, app_set, include_photo_thumbnails):
                            kept_keys.add((domain, rel))
                            for anc in _ancestor_paths(rel):
                                if (domain, anc) in by_key and by_key[(domain, anc)][1] == 2:
                                    kept_keys.add((domain, anc))

                delete_keys = [
                    (domain, rel_path)
                    for _fid, domain, rel_path, _flags, _blob in rows
                    if (domain, rel_path or "") not in kept_keys
                ]

                emit(35.0, f"Pruning {len(delete_keys):,} unwanted rows from Manifest.db...")
                if delete_keys:
                    conn.executemany(
                        "DELETE FROM Files WHERE domain = ? AND relativePath = ?",
                        delete_keys,
                    )

                # Update sms.db MBFile metadata (Size + Digest) if sms.db was cleaned
                if (
                    msg_clean_result is not None
                    and msg_clean_result.updated_sms_mbfile_blob is not None
                    and sms_override_file_id is not None
                ):
                    conn.execute(
                        "UPDATE Files SET file = ? WHERE fileID = ?",
                        (msg_clean_result.updated_sms_mbfile_blob, sms_override_file_id),
                    )
                conn.commit()
                # Ensure clean single-file SQLite DB with no WAL/SHM sidecars
                conn.execute("PRAGMA journal_mode=DELETE")
                conn.execute("VACUUM")
                integrity = conn.execute("PRAGMA integrity_check").fetchone()
                if not integrity or integrity[0] != "ok":
                    raise RuntimeError(f"Pruned Manifest.db failed integrity check: {integrity}")

                kept_files = sum(1 for k in kept_keys if by_key[k][1] == 1)
                kept_dirs = sum(1 for k in kept_keys if by_key[k][1] == 2)
                kept_symlinks = sum(1 for k in kept_keys if by_key[k][1] == 4)
                has_system_files = any(
                    d in ("KeychainDomain", "SystemPreferencesDomain", "RootDomain")
                    for d, _ in kept_keys
                )

            # Create output backup structure
            output_dir.mkdir(parents=True, exist_ok=True)

            # Write Manifest.db (re-encrypted if source was encrypted)
            emit(50.0, "Writing pruned Manifest.db" + (" (re-encrypting with BackupKeyBag)..." if is_encrypted else "..."))
            plaintext_db = work_db_path.read_bytes()
            if is_encrypted:
                assert manifest_key is not None
                (output_dir / "Manifest.db").write_bytes(
                    encrypt_manifest_db_bytes(
                        plaintext_db,
                        manifest_key,
                        use_pkcs7=bool(keybag and keybag.manifest_uses_pkcs7),
                    )
                )
            else:
                (output_dir / "Manifest.db").write_bytes(plaintext_db)
        finally:
            work_db_path.unlink(missing_ok=True)
            for suffix in SQLITE_COMPANION_SUFFIXES:
                Path(f"{work_db_path}{suffix}").unlink(missing_ok=True)

        # Write filtered Manifest.plist (keeping BackupKeyBag & ManifestKey untouched!)
        emit(55.0, "Updating Manifest.plist, Info.plist, and Status.plist...")
        manifest_plist = plistlib.loads((source_dir / "Manifest.plist").read_bytes())
        if isinstance(manifest_plist.get("Applications"), dict):
            manifest_plist["Applications"] = {
                bid: val for bid, val in manifest_plist["Applications"].items() if bid in app_set
            }
        manifest_plist["Date"] = datetime.now(timezone.utc).replace(tzinfo=None)
        (output_dir / "Manifest.plist").write_bytes(
            plistlib.dumps(manifest_plist, fmt=plistlib.FMT_BINARY)
        )

        # Write filtered Info.plist so MobileBackup2 only reinstalls explicitly selected apps
        info_path = source_dir / "Info.plist"
        if info_path.is_file():
            info_plist = plistlib.loads(info_path.read_bytes())
            if isinstance(info_plist.get("Applications"), dict):
                info_plist["Applications"] = {
                    bid: val for bid, val in info_plist["Applications"].items() if bid in app_set
                }
            if isinstance(info_plist.get("Installed Applications"), list):
                info_plist["Installed Applications"] = [
                    bid for bid in info_plist["Installed Applications"] if bid in app_set
                ]
            info_plist["Last Backup Date"] = datetime.now(timezone.utc).replace(tzinfo=None)
            (output_dir / "Info.plist").write_bytes(plistlib.dumps(info_plist, fmt=plistlib.FMT_XML))

        # Write Status.plist marked finished & full
        status_path = source_dir / "Status.plist"
        if status_path.is_file():
            status_plist = plistlib.loads(status_path.read_bytes())
        else:
            status_plist = {"BackupState": "new", "Version": "3.3"}
        status_plist["SnapshotState"] = "finished"
        status_plist["IsFullBackup"] = True
        status_plist["Date"] = datetime.now(timezone.utc).replace(tzinfo=None)
        (output_dir / "Status.plist").write_bytes(
            plistlib.dumps(status_plist, fmt=plistlib.FMT_BINARY)
        )

        # Clone/copy retained file blobs (deduplicated)
        unique_file_ids = list(dict.fromkeys(kept_regular_file_ids))
        total_blobs = len(unique_file_ids)
        cloned_blobs = 0
        copied_blobs = 0

        emit(60.0, f"Cloning {total_blobs:,} retained files with APFS copy-on-write...")
        for idx, file_id in enumerate(unique_file_ids):
            prefix = file_id[:2]
            src_blob = source_dir / prefix / file_id
            dst_blob = output_dir / prefix / file_id
            if (
                sms_override_file_id is not None
                and file_id == sms_override_file_id
                and msg_clean_result is not None
                and msg_clean_result.updated_sms_db_bytes is not None
            ):
                dst_blob.parent.mkdir(parents=True, exist_ok=True)
                dst_blob.write_bytes(msg_clean_result.updated_sms_db_bytes)
                copied_blobs += 1
            else:
                method = clone_or_copy_file(src_blob, dst_blob)
                if method == "clone":
                    cloned_blobs += 1
                else:
                    copied_blobs += 1
            if total_blobs > 0 and (idx % 250 == 0 or idx == total_blobs - 1):
                pct = 60.0 + 30.0 * ((idx + 1) / total_blobs)
                emit(pct, f"Cloned {idx + 1:,} / {total_blobs:,} files...")

    # Post-build independent verification
    emit(92.0, "Running post-build integrity verification...")
    verification = verify_backup(output_dir, password=password)
    emit(100.0, "Pruned backup built and verified successfully.")

    return PruneResult(
        source_dir=str(source_dir),
        output_dir=str(output_dir),
        is_encrypted=is_encrypted,
        selected_slices=sorted(slice_set),
        selected_apps=sorted(app_set),
        kept_files=kept_files,
        kept_directories=kept_dirs,
        kept_symlinks=kept_symlinks,
        dropped_rows=len(delete_keys),
        kept_bytes=kept_bytes,
        dropped_bytes=dropped_bytes,
        cloned_blobs=cloned_blobs,
        copied_blobs=copied_blobs,
        has_system_files=has_system_files,
        warnings=warnings,
        verification=verification,
        message_clean_summary=msg_clean_result.to_summary_dict() if msg_clean_result is not None else None,
    )


def verify_backup(backup_dir: Path, password: Optional[str] = None) -> dict[str, Any]:
    """Independently verify backup metadata, keybag decryption, SQLite integrity, and file blobs."""
    backup_dir = backup_dir.resolve()
    checks: list[dict[str, Any]] = []
    errors: list[str] = []

    # 1. Required metadata files
    required_meta = ("Manifest.plist", "Manifest.db", "Status.plist", "Info.plist")
    missing_meta = [name for name in required_meta if not (backup_dir / name).is_file()]
    checks.append({
        "name": "Metadata files present",
        "passed": len(missing_meta) == 0,
        "detail": "All 4 plists/DB present" if not missing_meta else f"Missing: {', '.join(missing_meta)}",
    })
    if missing_meta:
        errors.append(f"Missing required metadata files: {', '.join(missing_meta)}")
        return {"passed": False, "checks": checks, "errors": errors}

    # 2. Status.plist SnapshotState == finished
    status = plistlib.loads((backup_dir / "Status.plist").read_bytes())
    snap_ok = status.get("SnapshotState") == "finished"
    checks.append({
        "name": "Backup snapshot finalized",
        "passed": snap_ok,
        "detail": f"SnapshotState={status.get('SnapshotState')}",
    })
    if not snap_ok:
        errors.append(f"Status.plist SnapshotState is {status.get('SnapshotState')!r}, expected 'finished'")

    # 3. Decrypt & verify Manifest.db SQLite integrity + blob existence + parent directories
    missing_blobs = 0
    missing_parents = 0
    file_count = 0
    dir_count = 0
    is_encrypted = False
    sqlite_ok = False
    domains_present: set[str] = set()

    with open_decrypted_manifest_with_keybag(backup_dir, password=password) as (
        sqlite_path,
        encrypted,
        _,
        keybag,
    ):
        is_encrypted = encrypted
        checks.append({
            "name": "Manifest encryption & keybag",
            "passed": True,
            "detail": "Encrypted BackupKeyBag + ManifestKey unlocked cleanly"
            if encrypted
            else "Unencrypted Manifest.db readable",
        })

        with closing(sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)) as conn:
            res = conn.execute("PRAGMA integrity_check").fetchone()
            sqlite_ok = bool(res and res[0] == "ok")
            checks.append({
                "name": "Manifest.db SQLite integrity",
                "passed": sqlite_ok,
                "detail": "PRAGMA integrity_check = ok" if sqlite_ok else f"Failed: {res}",
            })
            if not sqlite_ok:
                errors.append(f"SQLite integrity check failed: {res}")

            rows = conn.execute("SELECT fileID, domain, relativePath, flags, file FROM Files").fetchall()
            dir_keys = {
                (domain, rel_path or "")
                for _fid, domain, rel_path, flags, _blob in rows
                if int(flags) == 2
            }
            dir_count = len(dir_keys)

            sms_row: Optional[tuple[str, bytes]] = None
            for file_id, domain, rel_path, flags, file_blob in rows:
                rel = rel_path or ""
                flags_int = int(flags)
                domains_present.add(domain)
                if flags_int == 1:
                    file_count += 1
                    if not (backup_dir / file_id[:2] / file_id).is_file():
                        missing_blobs += 1
                    if domain == SMS_DOMAIN and rel == SMS_DB_RELPATH and file_blob:
                        sms_row = (file_id, file_blob)
                    for anc in _ancestor_paths(rel):
                        if anc and (domain, anc) not in dir_keys:
                            missing_parents += 1
                            break

            # Extra deep check: if sms.db is present, verify it decrypts and passes SQLite integrity_check
            if sms_row is not None:
                sms_fid, sms_blob = sms_row
                sms_blob_path = backup_dir / sms_fid[:2] / sms_fid
                if sms_blob_path.is_file():
                    try:
                        raw = sms_blob_path.read_bytes()
                        if encrypted:
                            assert keybag is not None
                            enc_key = extract_mbfile_encryption_key(sms_blob)
                            plain_sms = decrypt_backup_file_bytes(raw, enc_key, keybag) if enc_key else raw
                        else:
                            plain_sms = raw
                        if plain_sms.startswith(b"SQLite format 3\x00"):
                            with tempfile.NamedTemporaryFile(suffix=".db", delete=True) as tf:
                                tf.write(plain_sms)
                                tf.flush()
                                with closing(sqlite3.connect(f"file:{tf.name}?mode=ro", uri=True)) as sconn:
                                    s_ok = sconn.execute("PRAGMA integrity_check").fetchone()
                                    passed_sms = bool(s_ok and s_ok[0] == "ok")
                            checks.append({
                                "name": "Messages database (sms.db) integrity",
                                "passed": passed_sms,
                                "detail": "Decrypted & SQLite PRAGMA integrity_check = ok"
                                if passed_sms
                                else f"Failed: {s_ok}",
                            })
                            if not passed_sms:
                                errors.append(f"sms.db SQLite integrity check failed: {s_ok}")
                    except Exception as exc:
                        checks.append({
                            "name": "Messages database (sms.db) integrity",
                            "passed": False,
                            "detail": f"Decrypt/read error: {exc}",
                        })
                        errors.append(f"Failed to verify sms.db: {exc}")

    checks.append({
        "name": "All manifest blobs present on disk",
        "passed": missing_blobs == 0,
        "detail": f"{file_count:,} files verified, {missing_blobs} missing",
    })
    if missing_blobs:
        errors.append(f"{missing_blobs} files referenced in Manifest.db are missing on disk")

    checks.append({
        "name": "Parent directory hierarchy intact",
        "passed": missing_parents == 0,
        "detail": f"{dir_count:,} directories present, {missing_parents} missing parent links",
    })
    if missing_parents:
        errors.append(f"{missing_parents} files are missing an ancestor directory entry in Manifest.db")

    passed = len(errors) == 0
    return {
        "passed": passed,
        "is_encrypted": is_encrypted,
        "file_count": file_count,
        "directory_count": dir_count,
        "domains": sorted(domains_present),
        "checks": checks,
        "errors": errors,
    }
