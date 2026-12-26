"""Encrypted blob store on a private volume. Pointers are opaque and are never returned by the API."""

from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import tempfile
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from .config import get_settings
from .crypto import CryptoError, decrypt_stream, encrypt_stream
from .errors import ApiError

POINTER = re.compile(r"^[0-9a-f]{2}/[0-9a-f]{32}$")


@dataclass(frozen=True)
class StoredBlob:
    pointer: str
    sha256: str
    size: int


def _root() -> Path:
    root = get_settings().data_dir / "blobs"
    root.mkdir(parents=True, exist_ok=True)
    return root


def temp_dir() -> Path:
    path = get_settings().data_dir / "tmp"
    path.mkdir(parents=True, exist_ok=True)
    return path


def blob_path(pointer: str) -> Path:
    if not POINTER.match(pointer):
        raise ValueError("Invalid storage pointer")
    return _root() / pointer


def free_bytes() -> int:
    path = get_settings().data_dir
    path.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(path).free


def ensure_space(incoming: int = 0) -> None:
    if free_bytes() - incoming < get_settings().min_free_disk_bytes:
        raise ApiError(503, "low_disk_space", "There is not enough free disk space to store this safely")


def put(src: BinaryIO, expected: int = 0) -> StoredBlob:
    ensure_space(expected)
    name = uuid.uuid4().hex
    pointer = f"{name[:2]}/{name}"
    target = blob_path(pointer)
    target.parent.mkdir(exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            digest, size = encrypt_stream(src, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return StoredBlob(pointer, digest, size)


def put_bytes(data: bytes) -> StoredBlob:
    return put(io.BytesIO(data), len(data))


def stream(pointer: str, size: int, start: int = 0, end: int | None = None) -> Iterator[bytes]:
    with blob_path(pointer).open("rb") as fh:
        yield from decrypt_stream(fh, size, start, end)


def read(pointer: str, size: int) -> bytes:
    return b"".join(stream(pointer, size))


def verify(pointer: str, size: int, sha256: str) -> bool:
    digest = hashlib.sha256()
    try:
        for piece in stream(pointer, size):
            digest.update(piece)
    except (CryptoError, OSError):
        return False
    return digest.hexdigest() == sha256


def materialise(pointer: str, size: int, suffix: str = "") -> Path:
    """Write a decrypted temporary copy. The caller must delete it."""
    suffix = suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,8}", suffix) else ""
    fd, name = tempfile.mkstemp(dir=temp_dir(), suffix=suffix)
    with os.fdopen(fd, "wb") as out:
        for piece in stream(pointer, size):
            out.write(piece)
    return Path(name)


def delete(pointer: str) -> None:
    blob_path(pointer).unlink(missing_ok=True)
