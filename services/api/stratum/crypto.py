"""Envelope encryption for tokens and evidence blobs (ADR-0004)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
from collections.abc import Iterator
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import get_settings

MAGIC = b"STRM1"
FRAME = 1024 * 1024
TAG = 16


class CryptoError(Exception):
    pass


def _keys() -> tuple[str, dict[str, bytes]]:
    s = get_settings()
    if not s.master_key:
        raise CryptoError("Encryption key is not configured (STRATUM_MASTER_KEY_FILE)")
    keys = {s.master_key_id: _decode(s.master_key.get_secret_value())}
    if s.retired_keys:
        for part in s.retired_keys.get_secret_value().split(","):
            kid, _, value = part.strip().partition(":")
            if kid and value:
                keys[kid] = _decode(value)
    return s.master_key_id, keys


def _decode(value: str) -> bytes:
    raw = base64.b64decode(value)
    if len(raw) != 32:
        raise CryptoError("Encryption key must be 32 bytes, base64 encoded")
    return raw


def generate_key() -> str:
    return base64.b64encode(os.urandom(32)).decode()


def _wrap(dek: bytes) -> tuple[str, bytes]:
    kid, keys = _keys()
    nonce = os.urandom(12)
    return kid, nonce + AESGCM(keys[kid]).encrypt(nonce, dek, kid.encode())


def _unwrap(kid: str, wrapped: bytes) -> bytes:
    _, keys = _keys()
    if kid not in keys:
        raise CryptoError(f"Encryption key '{kid}' is not available")
    try:
        return AESGCM(keys[kid]).decrypt(wrapped[:12], wrapped[12:], kid.encode())
    except InvalidTag as exc:
        raise CryptoError("Encryption key does not match this data") from exc


def _header() -> tuple[bytes, bytes, bytes]:
    dek = os.urandom(32)
    kid, wrapped = _wrap(dek)
    prefix = os.urandom(4)
    head = MAGIC + struct.pack(">B", len(kid)) + kid.encode() + struct.pack(">H", len(wrapped)) + wrapped + prefix
    return dek, prefix, head


def _read_header(fh: BinaryIO) -> tuple[bytes, bytes, int]:
    if fh.read(len(MAGIC)) != MAGIC:
        raise CryptoError("Not an encrypted Stratum object")
    kid = fh.read(fh.read(1)[0]).decode()
    (size,) = struct.unpack(">H", fh.read(2))
    dek = _unwrap(kid, fh.read(size))
    prefix = fh.read(4)
    return dek, prefix, fh.tell()


def _nonce(prefix: bytes, index: int) -> bytes:
    return prefix + struct.pack(">Q", index)


def encrypt_stream(src: BinaryIO, dst: BinaryIO) -> tuple[str, int]:
    """Encrypt ``src`` into ``dst``. Returns the plaintext SHA-256 and size."""
    dek, prefix, head = _header()
    dst.write(head)
    aead, digest, size, index = AESGCM(dek), hashlib.sha256(), 0, 0
    block = src.read(FRAME)
    while True:
        following = src.read(FRAME) if len(block) == FRAME else b""
        last = not following
        digest.update(block)
        size += len(block)
        dst.write(aead.encrypt(_nonce(prefix, index), block, b"final" if last else b"more"))
        if last:
            return digest.hexdigest(), size
        block, index = following, index + 1


def decrypt_stream(src: BinaryIO, total: int, start: int = 0, end: int | None = None) -> Iterator[bytes]:
    """Yield plaintext bytes ``start..end`` (exclusive). ``total`` is the plaintext size."""
    dek, prefix, offset = _read_header(src)
    aead = AESGCM(dek)
    end = total if end is None else min(end, total)
    frames = max(1, -(-total // FRAME))
    index = start // FRAME
    src.seek(offset + index * (FRAME + TAG))
    while index < frames:
        data = src.read(FRAME + TAG)
        try:
            plain = aead.decrypt(_nonce(prefix, index), data, b"final" if index == frames - 1 else b"more")
        except InvalidTag as exc:
            raise CryptoError("Stored object failed its integrity check") from exc
        base = index * FRAME
        piece = plain[max(0, start - base) : max(0, end - base)]
        if piece:
            yield piece
        index += 1
        if index * FRAME >= end:
            break


def encrypt_bytes(data: bytes) -> bytes:
    dek = os.urandom(32)
    kid, wrapped = _wrap(dek)
    nonce = os.urandom(12)
    body = nonce + AESGCM(dek).encrypt(nonce, data, None)
    return struct.pack(">B", len(kid)) + kid.encode() + struct.pack(">H", len(wrapped)) + wrapped + body


def decrypt_bytes(blob: bytes) -> bytes:
    n = blob[0]
    kid = blob[1 : 1 + n].decode()
    (size,) = struct.unpack(">H", blob[1 + n : 3 + n])
    pos = 3 + n
    dek = _unwrap(kid, blob[pos : pos + size])
    body = blob[pos + size :]
    try:
        return AESGCM(dek).decrypt(body[:12], body[12:], None)
    except InvalidTag as exc:
        raise CryptoError("Encrypted value failed its integrity check") from exc


def encrypt_json(value: object) -> bytes:
    return encrypt_bytes(json.dumps(value, separators=(",", ":")).encode())


def decrypt_json(blob: bytes) -> dict:
    return json.loads(decrypt_bytes(blob))


def canonical_hash(payload: object) -> str:
    """Hash of a JSON payload, independent of key order. Used for approvals and context packages."""
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()
    ).hexdigest()
