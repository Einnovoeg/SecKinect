"""Encryption helpers for the SecKinect vault.

The vault stores every artifact as an authenticated encrypted file. AES-GCM
detects tampering, while scrypt makes password guessing more expensive. This is
not a replacement for full-disk encryption, but it keeps footage unreadable and
tamper-evident outside the password-protected app.
"""

from __future__ import annotations

from dataclasses import dataclass
import base64
import hashlib
import json
import os
from pathlib import Path
import struct
import time
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt


MAGIC = b"SECKINECT-VAULT-1\n"
TAG_BYTES = 16
CHUNK_BYTES = 1024 * 1024


class VaultError(RuntimeError):
    """Raised when encrypted vault data cannot be read or verified."""


@dataclass(frozen=True)
class CryptoSummary:
    """Small integrity summary returned after file encryption."""

    plain_size: int
    encrypted_size: int
    sha256: str


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(data: str) -> bytes:
    return base64.b64decode(data.encode("ascii"))


def _derive_key(password: str, salt: bytes, *, n: int, r: int, p: int) -> bytes:
    """Derive an AES-256 key from a user password and per-file salt."""
    if not password:
        raise VaultError("A non-empty vault password is required.")

    kdf = Scrypt(salt=salt, length=32, n=n, r=r, p=p)
    return kdf.derive(password.encode("utf-8"))


def _new_header(kind: str) -> dict:
    """Create an authenticated header describing how the payload is encrypted."""
    salt = os.urandom(16)
    nonce = os.urandom(12)
    return {
        "version": 1,
        "kind": kind,
        "cipher": "AES-256-GCM",
        "created_at": time.time(),
        "nonce": _b64(nonce),
        "kdf": {
            "name": "scrypt",
            "salt": _b64(salt),
            "n": 2**15,
            "r": 8,
            "p": 1,
        },
    }


def _encode_header(header: dict) -> bytes:
    """Serialize headers deterministically so they can be authenticated as AAD."""
    return json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _write_header(handle: BinaryIO, header_bytes: bytes) -> None:
    handle.write(MAGIC)
    handle.write(struct.pack(">I", len(header_bytes)))
    handle.write(header_bytes)


def _read_header(handle: BinaryIO) -> tuple[dict, bytes]:
    magic = handle.read(len(MAGIC))
    if magic != MAGIC:
        raise VaultError("Not a SecKinect encrypted file.")

    raw_len = handle.read(4)
    if len(raw_len) != 4:
        raise VaultError("Encrypted file header is truncated.")
    header_len = struct.unpack(">I", raw_len)[0]
    if header_len <= 0 or header_len > 64 * 1024:
        raise VaultError("Encrypted file header length is invalid.")

    header_bytes = handle.read(header_len)
    if len(header_bytes) != header_len:
        raise VaultError("Encrypted file header is incomplete.")

    try:
        header = json.loads(header_bytes.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise VaultError("Encrypted file header is not valid JSON.") from exc
    return header, header_bytes


def _key_from_header(password: str, header: dict) -> bytes:
    kdf = header.get("kdf", {})
    if kdf.get("name") != "scrypt":
        raise VaultError("Unsupported key derivation function.")
    return _derive_key(
        password,
        _unb64(kdf["salt"]),
        n=int(kdf["n"]),
        r=int(kdf["r"]),
        p=int(kdf["p"]),
    )


def encrypt_bytes(data: bytes, password: str, *, kind: str = "manifest") -> bytes:
    """Encrypt a small in-memory payload such as the vault manifest."""
    header = _new_header(kind)
    header_bytes = _encode_header(header)
    key = _key_from_header(password, header)
    nonce = _unb64(header["nonce"])
    ciphertext = AESGCM(key).encrypt(nonce, data, header_bytes)
    return MAGIC + struct.pack(">I", len(header_bytes)) + header_bytes + ciphertext


def decrypt_bytes(payload: bytes, password: str) -> bytes:
    """Decrypt a small payload created by :func:`encrypt_bytes`."""
    from io import BytesIO

    handle = BytesIO(payload)
    header, header_bytes = _read_header(handle)
    key = _key_from_header(password, header)
    nonce = _unb64(header["nonce"])
    ciphertext = handle.read()
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, header_bytes)
    except InvalidTag as exc:
        raise VaultError("Password is wrong or the encrypted data was tampered with.") from exc


def encrypt_file(source: Path, destination: Path, password: str, *, kind: str) -> CryptoSummary:
    """Encrypt a file without loading the full media artifact into memory."""
    header = _new_header(kind)
    header_bytes = _encode_header(header)
    key = _key_from_header(password, header)
    nonce = _unb64(header["nonce"])
    sha256 = hashlib.sha256()
    plain_size = 0

    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as src, destination.open("wb") as dst:
        _write_header(dst, header_bytes)
        encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
        encryptor.authenticate_additional_data(header_bytes)

        while True:
            chunk = src.read(CHUNK_BYTES)
            if not chunk:
                break
            plain_size += len(chunk)
            sha256.update(chunk)
            dst.write(encryptor.update(chunk))

        dst.write(encryptor.finalize())
        dst.write(encryptor.tag)

    return CryptoSummary(
        plain_size=plain_size,
        encrypted_size=destination.stat().st_size,
        sha256=sha256.hexdigest(),
    )


def decrypt_file(source: Path, destination: Path, password: str) -> None:
    """Decrypt an encrypted vault artifact to a user-selected destination."""
    total_size = source.stat().st_size
    if total_size <= len(MAGIC) + 4 + TAG_BYTES:
        raise VaultError("Encrypted file is too small to contain a valid payload.")

    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as src, destination.open("wb") as dst:
        header, header_bytes = _read_header(src)
        key = _key_from_header(password, header)
        nonce = _unb64(header["nonce"])
        tag_offset = total_size - TAG_BYTES
        ciphertext_remaining = tag_offset - src.tell()
        src.seek(tag_offset)
        tag = src.read(TAG_BYTES)
        src.seek(len(MAGIC) + 4 + len(header_bytes))

        decryptor = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
        decryptor.authenticate_additional_data(header_bytes)

        try:
            while ciphertext_remaining > 0:
                chunk = src.read(min(CHUNK_BYTES, ciphertext_remaining))
                if not chunk:
                    raise VaultError("Encrypted file ended before the authentication tag.")
                ciphertext_remaining -= len(chunk)
                dst.write(decryptor.update(chunk))
            dst.write(decryptor.finalize())
        except InvalidTag as exc:
            try:
                destination.unlink(missing_ok=True)
            finally:
                raise VaultError("Password is wrong or the encrypted file was tampered with.") from exc


def secure_delete(path: Path) -> None:
    """Best-effort cleanup for temporary cleartext files.

    Modern SSDs and journaling filesystems may keep remapped or journaled
    copies, so the app still recommends full-disk encryption for stronger
    recovery resistance.
    """
    try:
        size = path.stat().st_size
        with path.open("r+b", buffering=0) as handle:
            remaining = size
            while remaining > 0:
                chunk = os.urandom(min(CHUNK_BYTES, remaining))
                handle.write(chunk)
                remaining -= len(chunk)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        pass
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
