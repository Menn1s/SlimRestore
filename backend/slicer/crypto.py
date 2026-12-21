"""Apple iOS BackupKeyBag parsing and Manifest.db AES-256-CBC decryption/re-encryption.

Supports both unencrypted and encrypted iOS backups (iOS 10.2 through iOS 27+).
Individual file blobs inside an encrypted backup are left untouched during pruning;
only Manifest.db is decrypted, pruned in SQLite, and re-encrypted with the backup's
exact unwrapped ManifestKey.
"""

from __future__ import annotations

import hashlib
import os
import plistlib
import struct
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Generator, Optional

from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.keywrap import InvalidUnwrap, aes_key_unwrap

SQLITE_MAGIC = b"SQLite format 3\x00"
WRAP_DEVICE = 1
WRAP_PASSCODE = 2
INTEGER_TAGS = frozenset({b"VERS", b"TYPE", b"WRAP", b"ITER", b"DPWT", b"DPIC", b"CLAS", b"KTYP"})


class BackupCryptoError(Exception):
    """Base error for backup decryption/encryption failures."""


class PasswordRequiredError(BackupCryptoError):
    """Raised when an encrypted backup is opened without a password."""


class WrongBackupPasswordError(BackupCryptoError):
    """Raised when the provided password cannot unwrap the BackupKeyBag."""


@dataclass
class ParsedKeybag:
    header: dict[bytes, Any]
    class_entries: list[dict[bytes, Any]]
    unlocked_class_keys: dict[int, bytes]
    manifest_uses_pkcs7: bool = False

    def get_class_key(self, protection_class: int) -> bytes:
        if protection_class not in self.unlocked_class_keys:
            raise BackupCryptoError(
                f"Protection class {protection_class} key not available in BackupKeyBag"
            )
        return self.unlocked_class_keys[protection_class]


def parse_keybag_tlv(keybag_bytes: bytes) -> tuple[dict[bytes, Any], list[dict[bytes, Any]]]:
    """Parse an Apple BackupKeyBag TLV stream cleanly regardless of per-class tag count.

    The first UUID tag belongs to the keybag header; each subsequent UUID tag begins
    a new protection-class entry.
    """
    header: dict[bytes, Any] = {}
    class_entries: list[dict[bytes, Any]] = []
    current_class: Optional[dict[bytes, Any]] = None
    seen_header_uuid = False

    offset = 0
    total = len(keybag_bytes)
    while offset + 8 <= total:
        tag = keybag_bytes[offset : offset + 4]
        length = struct.unpack(">I", keybag_bytes[offset + 4 : offset + 8])[0]
        offset += 8
        if offset + length > total:
            raise BackupCryptoError(
                f"Truncated TLV in BackupKeyBag for tag {tag!r}: need {length} bytes"
            )
        raw_value = keybag_bytes[offset : offset + length]
        offset += length

        value: Any = struct.unpack(">I", raw_value)[0] if (tag in INTEGER_TAGS and length == 4) else raw_value

        if tag == b"UUID":
            if not seen_header_uuid:
                seen_header_uuid = True
                header[tag] = value
            else:
                if current_class is not None:
                    class_entries.append(current_class)
                current_class = {tag: value}
        elif current_class is not None:
            current_class[tag] = value
        else:
            header[tag] = value

    if current_class is not None:
        class_entries.append(current_class)

    return header, class_entries


def derive_passcode_key(password: str, header: dict[bytes, Any]) -> bytes:
    """Derive the 32-byte keybag KEK using iOS 10.2+ double PBKDF2 (or legacy single PBKDF2)."""
    password_bytes = password.encode("utf-8")
    if b"DPSL" in header and b"DPIC" in header:
        # iOS 10.2+ (including iOS 17/18/26/27): PBKDF2-HMAC-SHA256 then PBKDF2-HMAC-SHA1
        password_bytes = hashlib.pbkdf2_hmac(
            "sha256",
            password_bytes,
            header[b"DPSL"],
            int(header[b"DPIC"]),
            dklen=32,
        )
    if b"SALT" not in header or b"ITER" not in header:
        raise BackupCryptoError("BackupKeyBag header missing SALT or ITER fields")
    return hashlib.pbkdf2_hmac(
        "sha1",
        password_bytes,
        header[b"SALT"],
        int(header[b"ITER"]),
        dklen=32,
    )


def unlock_keybag(keybag_bytes: bytes, password: str) -> ParsedKeybag:
    """Unlock all passcode-wrapped protection class keys in a BackupKeyBag."""
    header, class_entries = parse_keybag_tlv(keybag_bytes)
    kek = derive_passcode_key(password, header)

    unlocked: dict[int, bytes] = {}
    attempted = 0
    for entry in class_entries:
        wrap = entry.get(b"WRAP", 0)
        wpky = entry.get(b"WPKY")
        clas = entry.get(b"CLAS")
        if clas is None or wpky is None:
            continue
        # Only unwrap passcode-only keys (WRAP_PASSCODE without WRAP_DEVICE).
        # Entries with WRAP_DEVICE (e.g. WRAP=3 for classes 5, 9, 10, 11, 19) are
        # hardware-bound to the iPhone's Secure Enclave UID key and cannot be unwrapped off-device.
        if (wrap & WRAP_PASSCODE) and not (wrap & WRAP_DEVICE):
            attempted += 1
            try:
                unlocked[int(clas)] = aes_key_unwrap(kek, wpky)
            except InvalidUnwrap as exc:
                raise WrongBackupPasswordError(
                    "Incorrect backup password (failed to unwrap BackupKeyBag)."
                ) from exc

    if attempted == 0 or not unlocked:
        raise BackupCryptoError("No passcode-wrapped class keys were found in BackupKeyBag.")

    return ParsedKeybag(header=header, class_entries=class_entries, unlocked_class_keys=unlocked)


def unwrap_manifest_key(keybag: ParsedKeybag, manifest_key_blob: bytes) -> bytes:
    """Unwrap Manifest.plist's ManifestKey (4-byte LE protection class + RFC 3394 wrapped key)."""
    if len(manifest_key_blob) < 12:
        raise BackupCryptoError("ManifestKey is unexpectedly short.")
    protection_class = struct.unpack("<I", manifest_key_blob[:4])[0]
    wrapped_key = manifest_key_blob[4:]
    class_key = keybag.get_class_key(protection_class)
    try:
        return aes_key_unwrap(class_key, wrapped_key)
    except InvalidUnwrap as exc:
        raise WrongBackupPasswordError("Failed to unwrap ManifestKey with unlocked keybag.") from exc


def decrypt_manifest_db_bytes_with_padding_info(
    encrypted_bytes: bytes, unwrapped_manifest_key: bytes
) -> tuple[bytes, bool]:
    """Decrypt Manifest.db using AES-256-CBC (zero IV), auto-detecting PKCS#7 padding.

    iOS 27+ (and some earlier builds) appends a 16-byte PKCS#7 padding block to Manifest.db,
    while other builds omit extra padding when SQLite page size is already 16-byte aligned.
    Returns ``(sqlite_plaintext_bytes, was_pkcs7_padded)``.
    """
    if len(encrypted_bytes) == 0 or len(encrypted_bytes) % 16 != 0:
        raise BackupCryptoError(
            f"Encrypted Manifest.db size ({len(encrypted_bytes)}) is not a multiple of 16 bytes."
        )
    cipher = Cipher(algorithms.AES(unwrapped_manifest_key), modes.CBC(b"\x00" * 16))
    decryptor = cipher.decryptor()
    plaintext = decryptor.update(encrypted_bytes) + decryptor.finalize()
    if not plaintext.startswith(SQLITE_MAGIC):
        raise WrongBackupPasswordError(
            "Decrypted Manifest.db does not start with a valid SQLite header."
        )

    # Read SQLite header page_size (bytes 16..18) and page_count (bytes 28..32) to detect exact trailing PKCS#7 padding
    was_padded = False
    if len(plaintext) >= 32:
        raw_page_size = struct.unpack(">H", plaintext[16:18])[0]
        page_size = 65536 if raw_page_size == 1 else raw_page_size
        page_count = struct.unpack(">I", plaintext[28:32])[0]
        expected_sqlite_len = page_size * page_count if (page_size >= 512 and page_count > 0) else 0
        if expected_sqlite_len > 0 and len(plaintext) > expected_sqlite_len:
            pad_len = len(plaintext) - expected_sqlite_len
            if 1 <= pad_len <= 16 and plaintext[-pad_len:] == bytes([pad_len]) * pad_len:
                plaintext = plaintext[:expected_sqlite_len]
                was_padded = True
        elif len(plaintext) % 512 == 16 and plaintext[-16:] == b"\x10" * 16:
            plaintext = plaintext[:-16]
            was_padded = True

    return plaintext, was_padded


def decrypt_manifest_db_bytes(encrypted_bytes: bytes, unwrapped_manifest_key: bytes) -> bytes:
    """Decrypt Manifest.db using AES-256-CBC with a 16-byte zero IV."""
    plaintext, _ = decrypt_manifest_db_bytes_with_padding_info(encrypted_bytes, unwrapped_manifest_key)
    return plaintext


def encrypt_manifest_db_bytes(
    plaintext_bytes: bytes, unwrapped_manifest_key: bytes, use_pkcs7: bool = False
) -> bytes:
    """Encrypt a clean SQLite Manifest.db using AES-256-CBC with a 16-byte zero IV.

    When ``use_pkcs7=True`` (matching iOS 27.3+), applies standard 128-bit PKCS#7 padding
    before encrypting; otherwise encrypts raw 16-byte-aligned SQLite pages.
    """
    if not plaintext_bytes.startswith(SQLITE_MAGIC):
        raise BackupCryptoError("Plaintext Manifest.db does not start with a valid SQLite header.")
    if use_pkcs7:
        padder = sym_padding.PKCS7(128).padder()
        payload = padder.update(plaintext_bytes) + padder.finalize()
    else:
        if len(plaintext_bytes) % 16 != 0:
            raise BackupCryptoError(
                f"Plaintext Manifest.db size ({len(plaintext_bytes)}) must be a multiple of 16 bytes."
            )
        payload = plaintext_bytes
    cipher = Cipher(algorithms.AES(unwrapped_manifest_key), modes.CBC(b"\x00" * 16))
    encryptor = cipher.encryptor()
    return encryptor.update(payload) + encryptor.finalize()


def unwrap_file_key(keybag: ParsedKeybag, encryption_key_blob: bytes) -> bytes:
    """Unwrap a per-file MBFile EncryptionKey (4-byte LE protection class + RFC 3394 wrapped key)."""
    if len(encryption_key_blob) < 12:
        raise BackupCryptoError("Per-file EncryptionKey is unexpectedly short.")
    protection_class = struct.unpack("<I", encryption_key_blob[:4])[0]
    wrapped_key = encryption_key_blob[4:]
    class_key = keybag.get_class_key(protection_class)
    try:
        return aes_key_unwrap(class_key, wrapped_key)
    except InvalidUnwrap as exc:
        raise BackupCryptoError(
            f"Failed to unwrap per-file EncryptionKey for class {protection_class}."
        ) from exc


def decrypt_backup_file_bytes(
    encrypted_bytes: bytes, encryption_key_blob: bytes, keybag: ParsedKeybag
) -> bytes:
    """Decrypt a regular encrypted iOS backup file blob (AES-256-CBC, zero IV, PKCS#7 padded)."""
    file_key = unwrap_file_key(keybag, encryption_key_blob)
    cipher = Cipher(algorithms.AES(file_key), modes.CBC(b"\x00" * 16))
    decryptor = cipher.decryptor()
    padded = decryptor.update(encrypted_bytes) + decryptor.finalize()
    unpadder = sym_padding.PKCS7(128).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


def encrypt_backup_file_bytes(
    plaintext_bytes: bytes, encryption_key_blob: bytes, keybag: ParsedKeybag
) -> bytes:
    """Re-encrypt a modified backup file blob with its original per-file EncryptionKey (PKCS#7 padded)."""
    file_key = unwrap_file_key(keybag, encryption_key_blob)
    padder = sym_padding.PKCS7(128).padder()
    padded = padder.update(plaintext_bytes) + padder.finalize()
    cipher = Cipher(algorithms.AES(file_key), modes.CBC(b"\x00" * 16))
    encryptor = cipher.encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def extract_mbfile_encryption_key(mbfile_blob: Optional[bytes]) -> Optional[bytes]:
    """Extract the raw EncryptionKey bytes from an NSKeyedArchiver MBFile plist blob."""
    if not mbfile_blob:
        return None
    archived = plistlib.loads(mbfile_blob)
    objects = archived.get("$objects")
    top = archived.get("$top")
    if not isinstance(objects, list) or not isinstance(top, dict):
        return None
    root_ref = top.get("root")
    if not isinstance(root_ref, plistlib.UID):
        return None
    root_obj = objects[root_ref.data]
    if not isinstance(root_obj, dict) or "EncryptionKey" not in root_obj:
        return None
    val = root_obj["EncryptionKey"]
    if isinstance(val, plistlib.UID):
        val = objects[val.data]
    if isinstance(val, dict) and isinstance(val.get("NS.data"), bytes):
        return val["NS.data"]
    if isinstance(val, bytes):
        return val
    return None


def update_mbfile_blob_metadata(
    mbfile_blob: bytes,
    new_size: int,
    new_digest: Optional[bytes] = None,
) -> bytes:
    """Update Size and Digest inside an NSKeyedArchiver MBFile plist while preserving all other fields."""
    archived = plistlib.loads(mbfile_blob)
    objects = archived["$objects"]
    root_ref = archived["$top"]["root"]
    root_obj = objects[root_ref.data]

    root_obj["Size"] = int(new_size)

    if new_digest is not None and "Digest" in root_obj:
        digest_ref = root_obj["Digest"]
        if isinstance(digest_ref, plistlib.UID):
            target = objects[digest_ref.data]
            if isinstance(target, dict) and "NS.data" in target:
                target["NS.data"] = new_digest
            else:
                objects[digest_ref.data] = new_digest
        else:
            root_obj["Digest"] = new_digest

    return plistlib.dumps(archived, fmt=plistlib.FMT_BINARY)


def is_backup_encrypted(backup_dir: Path) -> bool:
    """Return True if Manifest.plist indicates an encrypted backup."""
    manifest_plist_path = backup_dir / "Manifest.plist"
    if not manifest_plist_path.is_file():
        raise FileNotFoundError(f"Manifest.plist not found in {backup_dir}")
    data = plistlib.loads(manifest_plist_path.read_bytes())
    return bool(data.get("IsEncrypted", False))


@contextmanager
def open_decrypted_manifest_with_keybag(
    backup_dir: Path, password: Optional[str] = None
) -> Generator[tuple[Path, bool, Optional[bytes], Optional[ParsedKeybag]], None, None]:
    """Yield ``(sqlite_path, is_encrypted, unwrapped_manifest_key, unlocked_keybag)``."""
    manifest_plist_path = backup_dir / "Manifest.plist"
    manifest_db_path = backup_dir / "Manifest.db"
    if not manifest_plist_path.is_file():
        raise FileNotFoundError(f"Manifest.plist not found in {backup_dir}")
    if not manifest_db_path.is_file():
        raise FileNotFoundError(f"Manifest.db not found in {backup_dir}")

    manifest_plist = plistlib.loads(manifest_plist_path.read_bytes())
    encrypted = bool(manifest_plist.get("IsEncrypted", False))
    if not encrypted:
        yield manifest_db_path, False, None, None
        return

    if not password:
        raise PasswordRequiredError("This backup is encrypted. Please enter the backup password.")

    keybag_bytes = manifest_plist.get("BackupKeyBag")
    manifest_key_blob = manifest_plist.get("ManifestKey")
    if not isinstance(keybag_bytes, bytes) or not isinstance(manifest_key_blob, bytes):
        raise BackupCryptoError("Encrypted Manifest.plist is missing BackupKeyBag or ManifestKey.")

    keybag = unlock_keybag(keybag_bytes, password)
    manifest_key = unwrap_manifest_key(keybag, manifest_key_blob)
    plaintext, was_padded = decrypt_manifest_db_bytes_with_padding_info(
        manifest_db_path.read_bytes(), manifest_key
    )
    keybag.manifest_uses_pkcs7 = was_padded

    fd, tmp_name = tempfile.mkstemp(prefix="slicer-manifest-", suffix=".sqlite3")
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(plaintext)
        yield tmp_path, True, manifest_key, keybag
    finally:
        tmp_path.unlink(missing_ok=True)
        for suffix in ("-wal", "-shm", "-journal"):
            Path(f"{tmp_path}{suffix}").unlink(missing_ok=True)


@contextmanager
def open_decrypted_manifest_db(
    backup_dir: Path, password: Optional[str] = None
) -> Generator[tuple[Path, bool, Optional[bytes]], None, None]:
    """Yield ``(sqlite_path, is_encrypted, unwrapped_manifest_key)`` for a backup directory."""
    with open_decrypted_manifest_with_keybag(backup_dir, password=password) as (
        path,
        encrypted,
        manifest_key,
        _keybag,
    ):
        yield path, encrypted, manifest_key
