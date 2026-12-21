"""iMessage (sms.db) media inspection and selective image/video stripping while preserving texts & stickers."""

from __future__ import annotations

import hashlib
import os
import plistlib
import re
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .crypto import (
    ParsedKeybag,
    decrypt_backup_file_bytes,
    encrypt_backup_file_bytes,
    extract_mbfile_encryption_key,
    update_mbfile_blob_metadata,
)

SMS_DOMAIN = "HomeDomain"
SMS_DB_RELPATH = "Library/SMS/sms.db"
SMS_DB_COMPANIONS = (
    "Library/SMS/sms.db-wal",
    "Library/SMS/sms.db-shm",
    "Library/SMS/sms.db-journal",
)

IMAGE_EXTENSIONS = frozenset({
    ".heic",
    ".heif",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".tif",
    ".tiff",
    ".bmp",
    ".dng",
    ".avif",
    ".jp2",
    ".ico",
})

VIDEO_EXTENSIONS = frozenset({
    ".mov",
    ".mp4",
    ".m4v",
    ".3gp",
    ".3g2",
    ".avi",
    ".mkv",
    ".webm",
})

IMAGE_UTI_PREFIXES = (
    "public.jpeg",
    "public.heic",
    "public.heif",
    "public.png",
    "public.tiff",
    "public.image",
    "public.camera-raw-image",
    "com.compuserve.gif",
    "org.webmproject.webp",
    "com.microsoft.bmp",
)

VIDEO_UTI_PREFIXES = (
    "public.movie",
    "public.mpeg",
    "public.video",
    "com.apple.quicktime-movie",
    "com.apple.m4v-video",
    "public.3gpp",
)

# Built-in SQLite functions that should never be overwritten with stubs
SQLITE_BUILTINS = frozenset({
    "abs", "changes", "char", "coalesce", "concat", "concat_ws", "format", "glob",
    "hex", "ifnull", "iif", "instr", "last_insert_rowid", "length", "like",
    "likelihood", "likely", "load_extension", "lower", "ltrim", "max", "min",
    "nullif", "octet_length", "printf", "quote", "random", "randomblob", "replace",
    "round", "rtrim", "sign", "soundex", "sqlite_compileoption_get",
    "sqlite_compileoption_used", "sqlite_offset", "sqlite_source_id",
    "sqlite_version", "substr", "substring", "total_changes", "trim", "typeof",
    "unhex", "unicode", "unlikely", "upper", "zeroblob", "date", "time",
    "datetime", "julianday", "unixepoch", "strftime", "timediff", "count", "sum",
    "avg", "total", "group_concat", "json", "json_extract", "json_type",
    "select", "where", "from", "and", "or", "not", "in", "exists", "values",
    "begin", "end", "when", "then", "else", "case", "cast", "coalesce", "set",
})

# Known Apple imagent custom SQLite functions invoked by sms.db triggers
KNOWN_APPLE_SMS_FUNCTIONS = (
    "delete_attachment_path",
    "before_delete_attachment_path",
    "delete_chat_path",
    "read",
    "write",
)


@dataclass(frozen=True)
class MessageCleanOptions:
    strip_images: bool = False
    strip_videos: bool = False
    preserve_stickers: bool = True
    delete_empty_media_messages: bool = True

    @property
    def enabled(self) -> bool:
        return self.strip_images or self.strip_videos


@dataclass
class MessageCleanResult:
    deleted_attachments: int = 0
    deleted_images: int = 0
    deleted_videos: int = 0
    preserved_stickers: int = 0
    deleted_empty_messages: int = 0
    updated_mixed_messages: int = 0
    reclaimed_bytes: int = 0
    dropped_media_relpaths: set[str] = field(default_factory=set)
    dropped_media_dirs: set[str] = field(default_factory=set)
    updated_sms_db_bytes: Optional[bytes] = None
    updated_sms_mbfile_blob: Optional[bytes] = None
    warnings: list[str] = field(default_factory=list)

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "deleted_attachments": self.deleted_attachments,
            "deleted_images": self.deleted_images,
            "deleted_videos": self.deleted_videos,
            "preserved_stickers": self.preserved_stickers,
            "deleted_empty_messages": self.deleted_empty_messages,
            "updated_mixed_messages": self.updated_mixed_messages,
            "reclaimed_bytes": self.reclaimed_bytes,
            "warnings": self.warnings,
        }


def register_apple_sms_stub_functions(conn: sqlite3.Connection) -> None:
    """Register no-op stubs for Apple's proprietary imagent SQLite trigger functions.

    Real iOS sms.db schemas contain triggers like `AFTER DELETE ON attachment` calling
    C/ObjC functions such as `delete_attachment_path(OLD.filename)`. Registering stubs
    allows clean deletions while preserving Apple's original trigger definitions intact.
    """
    def _noop(*_args: Any) -> int:
        return 0

    registered: set[str] = set()
    for fn in KNOWN_APPLE_SMS_FUNCTIONS:
        conn.create_function(fn, -1, _noop)
        registered.add(fn.lower())

    try:
        triggers = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND sql IS NOT NULL"
        ).fetchall()
    except sqlite3.Error:
        return

    call_re = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
    for (sql,) in triggers:
        for match in call_re.finditer(sql):
            name = match.group(1)
            lower = name.lower()
            if lower in SQLITE_BUILTINS or lower in registered:
                continue
            try:
                conn.create_function(name, -1, _noop)
                registered.add(lower)
            except sqlite3.Error:
                pass


def normalize_attachment_relpath(filename: Optional[str]) -> Optional[str]:
    """Convert an sms.db attachment.filename into its MediaDomain relativePath.

    Examples:
      `~/Library/SMS/Attachments/ab/11/UUID/IMG_001.HEIC` -> `Library/SMS/Attachments/ab/11/UUID/IMG_001.HEIC`
      `/var/mobile/Library/SMS/Attachments/ab/11/UUID/IMG_001.HEIC` -> `Library/SMS/Attachments/ab/11/UUID/IMG_001.HEIC`
    """
    if not filename:
        return None
    s = filename.strip()
    if not s:
        return None
    for prefix in ("~/", "/var/mobile/", "/private/var/mobile/", "/"):
        if s.startswith(prefix):
            s = s[len(prefix) :]
            break
    idx = s.find("Library/SMS/")
    if idx >= 0:
        return s[idx:]
    return s


def _attachment_uuid_dir(relpath: Optional[str]) -> Optional[str]:
    """Return the per-attachment UUID folder under Library/SMS/Attachments/xx/yy/<UUID>."""
    if not relpath or not relpath.startswith("Library/SMS/Attachments/"):
        return None
    parts = relpath.split("/")
    # Library / SMS / Attachments / xx / yy / UUID / filename
    if len(parts) >= 7:
        return "/".join(parts[:6])
    return None


def _is_sticker_attachment(
    is_sticker: Any,
    sticker_user_info: Any,
    uti: Optional[str],
    filename: Optional[str],
    linked_assoc_types: set[int],
    linked_balloon_ids: set[str],
) -> bool:
    """Detect stickers using all Apple iOS 16-27 signals so stickers are never stripped."""
    if is_sticker and int(is_sticker) != 0:
        return True
    if sticker_user_info is not None and len(sticker_user_info) > 0:
        return True
    # associated_message_type == 1000 is a sticker placed onto another message
    if 1000 in linked_assoc_types:
        return True
    lower_uti = (uti or "").lower()
    if "sticker" in lower_uti:
        return True
    lower_fn = (filename or "").lower()
    if "/stickercache/" in lower_fn or "/stickers/" in lower_fn:
        return True
    for bid in linked_balloon_ids:
        low_bid = bid.lower()
        if any(tok in low_bid for tok in ("sticker", "animoji", "memoji", "recents")):
            return True
    return False


def classify_attachment(
    mime_type: Optional[str],
    uti: Optional[str],
    filename: Optional[str],
    is_sticker_flag: bool,
) -> str:
    """Classify an sms.db attachment as 'sticker', 'image', 'video', 'audio', or 'other'."""
    if is_sticker_flag:
        return "sticker"

    mime = (mime_type or "").lower().strip()
    uti_l = (uti or "").lower().strip()
    ext = Path(filename or "").suffix.lower()

    # Link previews & plugin payloads are tiny metadata, not photo/video media
    if ext == ".pluginpayloadattachment" or "pluginpayload" in (filename or "").lower():
        return "other"

    if mime.startswith("image/") or any(uti_l.startswith(p) for p in IMAGE_UTI_PREFIXES) or ext in IMAGE_EXTENSIONS:
        return "image"
    if mime.startswith("video/") or any(uti_l.startswith(p) for p in VIDEO_UTI_PREFIXES) or ext in VIDEO_EXTENSIONS:
        return "video"
    if mime.startswith("audio/") or ext in (".caf", ".m4a", ".amr", ".mp3", ".wav", ".aac"):
        return "audio"
    return "other"


def _extract_attributed_body_text(blob: Optional[bytes]) -> Optional[str]:
    """Best-effort text extraction from iOS NSArchiver/typedstream message.attributedBody.

    Returns the extracted string, or None if the blob is present but unparseable
    (in which case callers conservatively preserve the message so real text is never lost).
    """
    if not blob:
        return ""
    try:
        # Standard iOS typedstream stores NSString followed by b"\x01+" + length + UTF-8 bytes
        marker = b"NSString"
        idx = blob.find(marker)
        if idx == -1:
            return None
        plus_idx = blob.find(b"\x01+", idx)
        if plus_idx == -1 or plus_idx + 3 > len(blob):
            return None
        pos = plus_idx + 2
        first = blob[pos]
        if first < 0x80:
            length = first
            start = pos + 1
        elif first == 0x81 and pos + 3 <= len(blob):
            length = int.from_bytes(blob[pos + 1 : pos + 3], "little")
            start = pos + 3
        elif first == 0x82 and pos + 4 <= len(blob):
            length = int.from_bytes(blob[pos + 1 : pos + 4], "little")
            start = pos + 4
        elif first == 0x84 and pos + 5 <= len(blob):
            length = int.from_bytes(blob[pos + 1 : pos + 5], "little")
            start = pos + 5
        else:
            return None
        if start + length > len(blob):
            return None
        return blob[start : start + length].decode("utf-8", errors="replace")
    except Exception:
        return None


def _has_real_text(text: Optional[str], attributed_body: Optional[bytes]) -> bool:
    """Return True if a message contains real user text beyond attachment placeholders (U+FFFC)."""
    if text:
        cleaned = text.replace("\ufffc", "").replace("\ufffd", "").strip()
        if cleaned:
            return True
    if attributed_body:
        extracted = _extract_attributed_body_text(attributed_body)
        if extracted is None:
            # Conservative: if we couldn't decode attributedBody, assume it has text
            return True
        cleaned = extracted.replace("\ufffc", "").replace("\ufffd", "").strip()
        if cleaned:
            return True
    return False


def _extract_sms_db_to_workdir(
    backup_dir: Path,
    manifest_conn: sqlite3.Connection,
    workdir: Path,
    is_encrypted: bool,
    keybag: Optional[ParsedKeybag],
) -> tuple[Optional[Path], Optional[str], Optional[bytes], Optional[bytes], Optional[bytes]]:
    """Extract & decrypt HomeDomain/Library/SMS/sms.db (+ WAL/SHM) into workdir.

    Returns ``(sms_db_path, sms_file_id, sms_mbfile_blob, orig_raw_bytes, orig_plain_bytes)``.
    """
    targets = (SMS_DB_RELPATH,) + SMS_DB_COMPANIONS
    placeholders = ",".join("?" for _ in targets)
    rows = manifest_conn.execute(
        f"SELECT fileID, relativePath, file FROM Files WHERE domain = ? AND flags = 1 AND relativePath IN ({placeholders})",
        (SMS_DOMAIN, *targets),
    ).fetchall()

    sms_db_path: Optional[Path] = None
    sms_file_id: Optional[str] = None
    sms_mbfile_blob: Optional[bytes] = None
    orig_raw: Optional[bytes] = None
    orig_plain: Optional[bytes] = None

    for file_id, rel_path, file_blob in rows:
        blob_path = backup_dir / file_id[:2] / file_id
        if not blob_path.is_file():
            continue
        raw = blob_path.read_bytes()
        if is_encrypted:
            assert keybag is not None
            enc_key = extract_mbfile_encryption_key(file_blob)
            if not enc_key:
                continue
            plain = decrypt_backup_file_bytes(raw, enc_key, keybag)
        else:
            plain = raw

        out_file = workdir / Path(rel_path).name
        out_file.write_bytes(plain)
        os.chmod(out_file, 0o600)

        if rel_path == SMS_DB_RELPATH:
            sms_db_path = out_file
            sms_file_id = file_id
            sms_mbfile_blob = file_blob
            orig_raw = raw
            orig_plain = plain

    return sms_db_path, sms_file_id, sms_mbfile_blob, orig_raw, orig_plain


def _load_attachment_records(conn: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[int, list[int]]]:
    """Read attachment rows + linked message metadata dynamically across iOS 16-27 schemas."""
    att_cols = {row[1] for row in conn.execute("PRAGMA table_info(attachment)").fetchall()}
    msg_cols = {row[1] for row in conn.execute("PRAGMA table_info(message)").fetchall()}

    if not att_cols or not msg_cols:
        return [], {}

    has_is_sticker = "is_sticker" in att_cols
    has_sticker_info = "sticker_user_info" in att_cols
    has_total_bytes = "total_bytes" in att_cols
    has_uti = "uti" in att_cols
    has_mime = "mime_type" in att_cols
    has_assoc = "associated_message_type" in msg_cols
    has_balloon = "balloon_bundle_id" in msg_cols

    # Map attachment_id -> linked message IDs, associated_message_types, balloon_bundle_ids
    att_to_msgs: dict[int, list[int]] = {}
    att_assoc_types: dict[int, set[int]] = {}
    att_balloons: dict[int, set[str]] = {}

    join_sql = (
        f"SELECT maj.attachment_id, maj.message_id, "
        f"{'m.associated_message_type' if has_assoc else '0'}, "
        f"{'m.balloon_bundle_id' if has_balloon else 'NULL'} "
        f"FROM message_attachment_join maj "
        f"LEFT JOIN message m ON m.ROWID = maj.message_id"
    )
    for att_id, msg_id, assoc_type, balloon_id in conn.execute(join_sql).fetchall():
        att_id_i = int(att_id)
        att_to_msgs.setdefault(att_id_i, []).append(int(msg_id))
        if assoc_type is not None:
            att_assoc_types.setdefault(att_id_i, set()).add(int(assoc_type))
        if balloon_id:
            att_balloons.setdefault(att_id_i, set()).add(str(balloon_id))

    att_sql = (
        f"SELECT ROWID, filename, "
        f"{'mime_type' if has_mime else 'NULL'}, "
        f"{'uti' if has_uti else 'NULL'}, "
        f"{'total_bytes' if has_total_bytes else '0'}, "
        f"{'is_sticker' if has_is_sticker else '0'}, "
        f"{'sticker_user_info' if has_sticker_info else 'NULL'} "
        f"FROM attachment"
    )
    records: list[dict[str, Any]] = []
    for rowid, filename, mime_type, uti, total_bytes, is_sticker, sticker_info in conn.execute(att_sql).fetchall():
        rid = int(rowid)
        sticker_flag = _is_sticker_attachment(
            is_sticker=is_sticker,
            sticker_user_info=sticker_info,
            uti=uti,
            filename=filename,
            linked_assoc_types=att_assoc_types.get(rid, set()),
            linked_balloon_ids=att_balloons.get(rid, set()),
        )
        kind = classify_attachment(mime_type, uti, filename, sticker_flag)
        relpath = normalize_attachment_relpath(filename)
        records.append({
            "rowid": rid,
            "filename": filename,
            "relpath": relpath,
            "uuid_dir": _attachment_uuid_dir(relpath),
            "mime_type": mime_type or "",
            "uti": uti or "",
            "total_bytes": int(total_bytes or 0),
            "is_sticker": sticker_flag,
            "kind": kind,
            "message_ids": att_to_msgs.get(rid, []),
        })
    return records, att_to_msgs


def analyze_imessage_media(
    backup_dir: Path,
    manifest_conn: sqlite3.Connection,
    is_encrypted: bool,
    keybag: Optional[ParsedKeybag],
    manifest_file_sizes: Optional[dict[str, int]] = None,
) -> Optional[dict[str, Any]]:
    """Inspect sms.db and return an exact breakdown of iMessage images, videos, stickers & texts."""
    with tempfile.TemporaryDirectory(prefix="slicer-sms-analyze-") as tmpdir:
        workdir = Path(tmpdir)
        sms_db_path, _, _, _, _ = _extract_sms_db_to_workdir(
            backup_dir, manifest_conn, workdir, is_encrypted, keybag
        )
        if sms_db_path is None or not sms_db_path.is_file():
            return None

        with closing(sqlite3.connect(sms_db_path)) as conn:
            try:
                total_messages = int(conn.execute("SELECT COUNT(*) FROM message").fetchone()[0])
            except sqlite3.Error:
                return None

            records, _ = _load_attachment_records(conn)

            # Check message text / attributedBody for image-only vs mixed count
            msg_cols = {row[1] for row in conn.execute("PRAGMA table_info(message)").fetchall()}
            has_attr = "attributedBody" in msg_cols
            has_assoc = "associated_message_type" in msg_cols
            has_balloon = "balloon_bundle_id" in msg_cols

            msg_attachments: dict[int, list[dict[str, Any]]] = {}
            for rec in records:
                for mid in rec["message_ids"]:
                    msg_attachments.setdefault(mid, []).append(rec)

            counts = {"image": 0, "video": 0, "sticker": 0, "audio": 0, "other": 0}
            sizes = {"image": 0, "video": 0, "sticker": 0, "audio": 0, "other": 0}

            for rec in records:
                kind = rec["kind"]
                # Prefer actual Manifest.db size on disk if available, else sms.db total_bytes
                disk_sz = 0
                if manifest_file_sizes and rec["relpath"]:
                    disk_sz = manifest_file_sizes.get(rec["relpath"], 0)
                sz = disk_sz if disk_sz > 0 else rec["total_bytes"]
                counts[kind] += 1
                sizes[kind] += sz

            image_only_msgs = 0
            mixed_text_image_msgs = 0
            candidate_msg_ids = [
                mid for mid, atts in msg_attachments.items() if any(a["kind"] == "image" for a in atts)
            ]
            if candidate_msg_ids:
                # Query in chunks to respect SQLite variable limit
                for i in range(0, len(candidate_msg_ids), 500):
                    chunk = candidate_msg_ids[i : i + 500]
                    ph = ",".join("?" for _ in chunk)
                    q = (
                        f"SELECT ROWID, text, "
                        f"{'attributedBody' if has_attr else 'NULL'}, "
                        f"{'associated_message_type' if has_assoc else '0'}, "
                        f"{'balloon_bundle_id' if has_balloon else 'NULL'} "
                        f"FROM message WHERE ROWID IN ({ph})"
                    )
                    for mid, text, attr_body, assoc_type, balloon_id in conn.execute(q, chunk).fetchall():
                        atts = msg_attachments.get(int(mid), [])
                        all_images = all(a["kind"] == "image" for a in atts)
                        has_txt = _has_real_text(text, attr_body)
                        is_special = (assoc_type and int(assoc_type) != 0) or bool(balloon_id)
                        if all_images and not has_txt and not is_special:
                            image_only_msgs += 1
                        else:
                            mixed_text_image_msgs += 1

            return {
                "total_messages": total_messages,
                "image_count": counts["image"],
                "image_bytes": sizes["image"],
                "video_count": counts["video"],
                "video_bytes": sizes["video"],
                "sticker_count": counts["sticker"],
                "sticker_bytes": sizes["sticker"],
                "audio_count": counts["audio"],
                "audio_bytes": sizes["audio"],
                "other_count": counts["other"],
                "other_bytes": sizes["other"],
                "image_only_messages": image_only_msgs,
                "mixed_text_image_messages": mixed_text_image_msgs,
            }


def _detect_digest_and_size_mode(
    mbfile_blob: bytes, orig_raw: bytes, orig_plain: bytes
) -> tuple[str, str]:
    """Auto-detect whether MBFile Digest/Size in this backup track plaintext or ciphertext."""
    archived = plistlib.loads(mbfile_blob)
    objects = archived.get("$objects", [])
    top = archived.get("$top", {})
    root_ref = top.get("root")
    root_obj = objects[root_ref.data] if isinstance(root_ref, plistlib.UID) else {}

    def resolve(val: Any) -> Any:
        if isinstance(val, plistlib.UID):
            target = objects[val.data]
            return None if target == "$null" else target
        return val

    digest_val = resolve(root_obj.get("Digest"))
    if isinstance(digest_val, dict) and isinstance(digest_val.get("NS.data"), bytes):
        digest_bytes = digest_val["NS.data"]
    elif isinstance(digest_val, bytes):
        digest_bytes = digest_val
    else:
        digest_bytes = None

    digest_mode = "sha1_plain"
    if digest_bytes:
        if hashlib.sha1(orig_plain).digest() == digest_bytes:
            digest_mode = "sha1_plain"
        elif hashlib.sha1(orig_raw).digest() == digest_bytes:
            digest_mode = "sha1_raw"
        elif hashlib.sha256(orig_plain).digest() == digest_bytes:
            digest_mode = "sha256_plain"
        elif hashlib.sha256(orig_raw).digest() == digest_bytes:
            digest_mode = "sha256_raw"

    orig_size = resolve(root_obj.get("Size"))
    size_mode = "plain"
    if isinstance(orig_size, int) and orig_size == len(orig_raw) and orig_size != len(orig_plain):
        size_mode = "raw"

    return digest_mode, size_mode


def clean_imessage_media(
    backup_dir: Path,
    manifest_conn: sqlite3.Connection,
    is_encrypted: bool,
    keybag: Optional[ParsedKeybag],
    options: MessageCleanOptions,
    manifest_file_sizes: Optional[dict[str, int]] = None,
) -> MessageCleanResult:
    """Strip selected image/video attachments from sms.db (preserving texts & stickers).

    Returns the re-encrypted (or plaintext) updated sms.db bytes, updated MBFile plist blob,
    and exact MediaDomain attachment relative paths / UUID dirs to drop from Manifest.db.
    """
    result = MessageCleanResult()
    if not options.enabled:
        return result

    with tempfile.TemporaryDirectory(prefix="slicer-sms-clean-") as tmpdir:
        workdir = Path(tmpdir)
        sms_db_path, sms_file_id, sms_mbfile_blob, orig_raw, orig_plain = _extract_sms_db_to_workdir(
            backup_dir, manifest_conn, workdir, is_encrypted, keybag
        )
        if sms_db_path is None or sms_mbfile_blob is None or orig_raw is None or orig_plain is None:
            result.warnings.append("HomeDomain/Library/SMS/sms.db not found; skipped iMessage media cleanup.")
            return result

        with closing(sqlite3.connect(sms_db_path)) as conn:
            register_apple_sms_stub_functions(conn)
            # Replay WAL into main sms.db before modifying
            conn.execute("PRAGMA journal_mode=DELETE")

            records, _ = _load_attachment_records(conn)
            att_ids_to_delete: set[int] = set()
            kept_uuid_dirs: set[str] = set()
            candidate_uuid_dirs: set[str] = set()
            affected_msg_ids: set[int] = set()

            for rec in records:
                kind = rec["kind"]
                is_sticker = rec["is_sticker"]

                should_delete = False
                if is_sticker and options.preserve_stickers:
                    result.preserved_stickers += 1
                    should_delete = False
                elif kind == "image" and options.strip_images:
                    should_delete = True
                    result.deleted_images += 1
                elif kind == "video" and options.strip_videos:
                    should_delete = True
                    result.deleted_videos += 1

                if should_delete:
                    att_ids_to_delete.add(rec["rowid"])
                    result.deleted_attachments += 1
                    disk_sz = 0
                    if manifest_file_sizes and rec["relpath"]:
                        disk_sz = manifest_file_sizes.get(rec["relpath"], 0)
                    result.reclaimed_bytes += disk_sz if disk_sz > 0 else rec["total_bytes"]
                    if rec["relpath"]:
                        result.dropped_media_relpaths.add(rec["relpath"])
                    if rec["uuid_dir"]:
                        candidate_uuid_dirs.add(rec["uuid_dir"])
                    for mid in rec["message_ids"]:
                        affected_msg_ids.add(mid)
                else:
                    if rec["uuid_dir"]:
                        kept_uuid_dirs.add(rec["uuid_dir"])

            # Only prune an entire attachment UUID folder (catching preview thumbnails too)
            # when NO kept attachment/sticker shares that UUID folder.
            result.dropped_media_dirs = candidate_uuid_dirs - kept_uuid_dirs

            if not att_ids_to_delete:
                return result

            msg_cols = {row[1] for row in conn.execute("PRAGMA table_info(message)").fetchall()}
            has_attr = "attributedBody" in msg_cols
            has_assoc = "associated_message_type" in msg_cols
            has_balloon = "balloon_bundle_id" in msg_cols
            has_cache_att = "cache_has_attachments" in msg_cols
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}

            # Delete join rows and attachment rows in chunks
            att_id_list = sorted(att_ids_to_delete)
            for i in range(0, len(att_id_list), 500):
                chunk = att_id_list[i : i + 500]
                ph = ",".join("?" for _ in chunk)
                conn.execute(f"DELETE FROM message_attachment_join WHERE attachment_id IN ({ph})", chunk)
                conn.execute(f"DELETE FROM attachment WHERE ROWID IN ({ph})", chunk)

            # Inspect each affected message to see if any attachments remain
            msgs_to_delete: list[int] = []
            msgs_to_clear_flag: list[tuple[Optional[str], int]] = []

            affected_list = sorted(affected_msg_ids)
            for i in range(0, len(affected_list), 500):
                chunk = affected_list[i : i + 500]
                ph = ",".join("?" for _ in chunk)

                remaining_counts: dict[int, int] = {}
                for mid, cnt in conn.execute(
                    f"SELECT message_id, COUNT(*) FROM message_attachment_join WHERE message_id IN ({ph}) GROUP BY message_id",
                    chunk,
                ).fetchall():
                    remaining_counts[int(mid)] = int(cnt)

                q = (
                    f"SELECT ROWID, text, "
                    f"{'attributedBody' if has_attr else 'NULL'}, "
                    f"{'associated_message_type' if has_assoc else '0'}, "
                    f"{'balloon_bundle_id' if has_balloon else 'NULL'} "
                    f"FROM message WHERE ROWID IN ({ph})"
                )
                for mid, text, attr_body, assoc_type, balloon_id in conn.execute(q, chunk).fetchall():
                    mid_i = int(mid)
                    rem = remaining_counts.get(mid_i, 0)
                    if rem > 0:
                        # Still has a sticker or other kept attachment; keep message untouched
                        continue

                    has_txt = _has_real_text(text, attr_body)
                    is_special = (assoc_type and int(assoc_type) != 0) or bool(balloon_id)

                    if options.delete_empty_media_messages and not has_txt and not is_special:
                        msgs_to_delete.append(mid_i)
                    else:
                        # Keep the text message intact, clean U+FFFC placeholder from plain text
                        new_text = text
                        if isinstance(text, str) and "\ufffc" in text:
                            stripped = text.replace("\ufffc", "").strip()
                            if stripped:
                                new_text = stripped
                        msgs_to_clear_flag.append((new_text, mid_i))

            # Cleanly remove pure empty media-only messages (leaving all text messages & stickers untouched)
            for i in range(0, len(msgs_to_delete), 500):
                chunk = msgs_to_delete[i : i + 500]
                ph = ",".join("?" for _ in chunk)
                if "chat_message_join" in tables:
                    conn.execute(f"DELETE FROM chat_message_join WHERE message_id IN ({ph})", chunk)
                if "message_processing_task" in tables:
                    conn.execute(f"DELETE FROM message_processing_task WHERE guid IN (SELECT guid FROM message WHERE ROWID IN ({ph}))", chunk)
                conn.execute(f"DELETE FROM message WHERE ROWID IN ({ph})", chunk)
            result.deleted_empty_messages = len(msgs_to_delete)

            # Update remaining text messages so Messages.app does not show broken attachment bubbles
            if msgs_to_clear_flag:
                if has_cache_att:
                    conn.executemany(
                        "UPDATE message SET text = ?, cache_has_attachments = 0 WHERE ROWID = ?",
                        msgs_to_clear_flag,
                    )
                else:
                    conn.executemany(
                        "UPDATE message SET text = ? WHERE ROWID = ?",
                        msgs_to_clear_flag,
                    )
                result.updated_mixed_messages = len(msgs_to_clear_flag)

            conn.commit()
            conn.execute("PRAGMA journal_mode=DELETE")
            conn.execute("VACUUM")
            integrity = conn.execute("PRAGMA integrity_check").fetchone()
            if not integrity or integrity[0] != "ok":
                raise RuntimeError(f"Cleaned sms.db failed SQLite integrity check: {integrity}")

        new_plain = sms_db_path.read_bytes()
        if is_encrypted:
            assert keybag is not None
            enc_key = extract_mbfile_encryption_key(sms_mbfile_blob)
            assert enc_key is not None
            new_raw = encrypt_backup_file_bytes(new_plain, enc_key, keybag)
        else:
            new_raw = new_plain

        digest_mode, size_mode = _detect_digest_and_size_mode(sms_mbfile_blob, orig_raw, orig_plain)
        if digest_mode == "sha1_plain":
            new_digest = hashlib.sha1(new_plain).digest()
        elif digest_mode == "sha1_raw":
            new_digest = hashlib.sha1(new_raw).digest()
        elif digest_mode == "sha256_plain":
            new_digest = hashlib.sha256(new_plain).digest()
        else:
            new_digest = hashlib.sha256(new_raw).digest()

        new_size = len(new_plain) if size_mode == "plain" else len(new_raw)
        updated_mbfile = update_mbfile_blob_metadata(sms_mbfile_blob, new_size=new_size, new_digest=new_digest)

        result.updated_sms_db_bytes = new_raw
        result.updated_sms_mbfile_blob = updated_mbfile
        return result
