"""Immutable source versions: store, scan, extract, chunk and embed."""

from __future__ import annotations

import io
import re
import socket
import struct
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .. import models as m
from .. import storage
from ..config import get_settings
from ..converter import runner
from ..converter.core import DOCX, PPTX, XLSX, ConversionError
from ..db import outside
from ..errors import ApiError, conflict, invalid
from ..events import emit
from ..jobs import Defer, Retry, enqueue, job

EXTENSIONS = {
    ".pdf": "application/pdf", ".docx": DOCX, ".xlsx": XLSX, ".pptx": PPTX, ".txt": "text/plain", ".md": "text/plain",
    ".csv": "text/csv", ".html": "text/html", ".htm": "text/html", ".eml": "message/rfc822", ".vtt": "text/vtt", ".srt": "text/plain",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".mp3": "audio/mpeg", ".wav": "audio/wav",
    ".mp4": "video/mp4", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".flac": "audio/flac", ".webm": "audio/webm",
}  # fmt: skip
MAGIC: list[tuple[str, tuple[str, ...]]] = [
    ("application/pdf", (".pdf",)), ("zip", (".docx", ".xlsx", ".pptx")), ("image/png", (".png",)), ("image/jpeg", (".jpg", ".jpeg")),
]  # fmt: skip
AUDIO = ("audio/", "video/")
CHUNK = 1200


def safe_name(name: str) -> str:
    name = PurePosixPath(name.replace("\\", "/")).name
    name = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]", "_", name).strip(". ")
    return name[-200:] or "file"


def _signature(head: bytes) -> str | None:
    if head.startswith(b"%PDF-") or b"%PDF-" in head[:1024]:
        return "application/pdf"
    if head.startswith(b"PK\x03\x04"):
        return "zip"
    if head.startswith(b"\x89PNG"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head[:2] == b"MZ" or head[:4] == b"\x7fELF" or head[:4] == b"\xd0\xcf\x11\xe0":
        return "blocked"
    return None


def detect(filename: str, head: bytes) -> str:
    """The extension must be allowed, and the content must agree with it."""
    ext = Path(filename).suffix.lower()
    mime = EXTENSIONS.get(ext)
    if mime is None:
        raise invalid("This file type is not supported", file="Unsupported type")
    found = _signature(head)
    if found == "blocked":
        raise invalid("This file type is not supported. Save older Office files as .docx or .xlsx first", file="Unsupported content")
    for kind, extensions in MAGIC:
        if (found == kind) != (ext in extensions) and (ext in extensions or found == kind):
            raise invalid("The file content does not match its extension", file="Content mismatch")
    return mime


def scan_bytes(reader: BinaryIO) -> str:
    """ClamAV INSTREAM. Returns clean, infected or unavailable."""
    s = get_settings()
    if not s.clamav_host:
        return "unavailable"
    outside()
    try:
        with socket.create_connection((s.clamav_host, s.clamav_port), timeout=60) as sock:
            sock.sendall(b"zINSTREAM\0")
            while block := reader.read(1024 * 256):
                sock.sendall(struct.pack(">I", len(block)) + block)
            sock.sendall(struct.pack(">I", 0))
            reply = sock.recv(4096).decode(errors="replace")
    except OSError:
        return "unavailable"
    if "FOUND" in reply:
        return "infected"
    return "clean" if reply.rstrip("\0\n").endswith("OK") else "unavailable"


def usable(version: m.SourceVersion) -> bool:
    if version.scan_status == "clean":
        return True
    return version.scan_status == "not_scanned" and get_settings().malware_scan == "optional"


def usable_statuses() -> list[str]:
    return ["clean", "not_scanned"] if get_settings().malware_scan == "optional" else ["clean"]


def add_version(
    db: Session,
    source: m.Source,
    stream: BinaryIO,
    filename: str,
    *,
    mime: str | None = None,
    size_hint: int = 0,
    revision: str | None = None,
    derived_from: uuid.UUID | None = None,
    trusted: bool = False,
    process: bool = True,
    priority: str = "routine",
) -> tuple[m.SourceVersion, bool]:
    """Store a new immutable version. Returns (version, created); identical content is not stored twice."""
    filename = safe_name(filename)
    if mime is None:
        head = stream.read(4096)
        stream.seek(0)
        mime = detect(filename, head)
    blob = storage.put(stream, size_hint)
    if blob.size == 0:
        storage.delete(blob.pointer)
        raise invalid("The file is empty", file="Empty")
    db.execute(select(m.Source.id).where(m.Source.id == source.id).with_for_update())
    existing = db.scalar(select(m.SourceVersion).where(m.SourceVersion.source_id == source.id, m.SourceVersion.sha256 == blob.sha256))
    if existing:
        storage.delete(blob.pointer)
        return existing, False
    number = (db.scalar(select(func.max(m.SourceVersion.number)).where(m.SourceVersion.source_id == source.id)) or 0) + 1
    media = mime.startswith(AUDIO)
    version = m.SourceVersion(
        client_id=source.client_id, source_id=source.id, number=number, sha256=blob.sha256, pointer=blob.pointer, size=blob.size, mime=mime,
        filename=filename, revision=revision, derived_from_id=derived_from, scan_status="clean" if trusted else "pending",
        extraction_status="not_applicable" if media or mime.startswith("image/") else "pending",
    )  # fmt: skip
    db.add(version)
    db.flush()
    if process:
        enqueue(db, "ingest.process", {"version_id": str(version.id)}, client_id=source.client_id, matter_id=source.matter_id,
                idempotency_key=f"ingest:{version.id}", priority=priority)  # fmt: skip
    return version, True


def add_source(db: Session, stream: BinaryIO, filename: str, **fields: Any) -> tuple[m.Source, m.SourceVersion]:
    options = {k: fields.pop(k) for k in ("mime", "size_hint", "revision", "derived_from", "trusted", "process", "priority") if k in fields}
    source = m.Source(title=fields.pop("title", None) or safe_name(filename), **fields)
    db.add(source)
    db.flush()
    version, _ = add_version(db, source, stream, filename, **options)
    return source, version


def split(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Chunk on paragraph boundaries. Offsets are into the page-joined text, so chunks rebuild the original text."""
    out: list[dict[str, Any]] = []
    offset = 0
    for page in pages:
        text = page["text"]
        start = 0
        while start < len(text):
            end = min(len(text), start + CHUNK)
            if end < len(text):
                window = text[start:end]
                cut = max(window.rfind("\n\n"), window.rfind(". ") + 1, window.rfind("\n"))
                if cut < CHUNK // 3:
                    cut = window.rfind(" ")
                if cut > 0:
                    end = start + cut + 1
            piece = text[start:end]
            if piece.strip():
                out.append({"page": page.get("page"), "char_start": offset + start, "char_end": offset + end, "text": piece,
                            "start_ms": page.get("start_ms"), "end_ms": page.get("end_ms")})  # fmt: skip
            start = end
        offset += len(text) + 1
    return out


def store_chunks(db: Session, version: m.SourceVersion, pages: list[dict[str, Any]]) -> int:
    db.execute(delete(m.SourceChunk).where(m.SourceChunk.source_version_id == version.id))
    chunks = split(pages)
    db.add_all(m.SourceChunk(client_id=version.client_id, source_version_id=version.id, ordinal=i, **c) for i, c in enumerate(chunks))
    version.extraction_status, version.extraction_error = "done", None
    version.page_count = max((p["page"] for p in pages if p.get("page")), default=None)
    db.flush()
    if chunks:
        enqueue(db, "ingest.embed", {"version_id": str(version.id)}, client_id=version.client_id, idempotency_key=f"embed:{version.id}:{get_settings().embedding_model}", priority="overnight")
    return len(chunks)


@job("ingest.process", "ingestion")
def process(db: Session, row: m.Job) -> dict[str, Any]:
    version = db.get(m.SourceVersion, uuid.UUID(row.payload["version_id"]))
    if version is None:
        return {"skipped": "missing"}
    path = storage.materialise(version.pointer, version.size, Path(version.filename).suffix)
    try:
        if version.scan_status in ("pending", "not_scanned"):
            with path.open("rb") as fh:
                result = scan_bytes(fh)
            if result == "unavailable":
                if get_settings().malware_scan == "required":
                    raise Retry("The malware scanner is not available. The file stays in quarantine", after=60)
                version.scan_status = "not_scanned"
            else:
                version.scan_status = result
            emit(db, "source", {"id": str(version.source_id), "scan": version.scan_status}, version.client_id)
            if version.scan_status == "infected":
                version.extraction_status, version.extraction_error = "failed", "Malware was found. The file is quarantined"
                return {"scan": "infected"}
        if version.extraction_status == "not_applicable":
            return {"scan": version.scan_status}
        try:
            count = store_chunks(db, version, runner.extract(path, version.mime))
        except ConversionError as exc:
            version.extraction_status, version.extraction_error = "failed", str(exc)[:500]
            return {"extraction": "failed"}
        emit(db, "source", {"id": str(version.source_id), "extraction": "done"}, version.client_id)
        return {"chunks": count}
    finally:
        path.unlink(missing_ok=True)


@job("ingest.embed", "gpu")
def embed(db: Session, row: m.Job) -> dict[str, Any]:
    from ..ai import gpu, ollama

    model = get_settings().embedding_model
    version_id = uuid.UUID(row.payload["version_id"])
    if not ollama.available():
        raise Defer("The local AI service is not reachable. Keyword search still works", after=900)
    if not ollama.has_model(model):
        raise Defer(f"The embedding model {model} is not installed", after=3600)
    total = 0
    with gpu.lease(db, f"job:{row.id}", "embedding", model):
        while True:
            chunks = db.scalars(
                select(m.SourceChunk).where(m.SourceChunk.source_version_id == version_id, m.SourceChunk.embedding_model.is_distinct_from(model)).order_by(m.SourceChunk.ordinal).limit(16)
            ).all()
            if not chunks:
                break
            for chunk, vector in zip(chunks, ollama.embed(model, [c.text for c in chunks]), strict=True):
                chunk.embedding, chunk.embedding_model = vector, model
            total += len(chunks)
            db.commit()
            gpu.renew(db, f"job:{row.id}")
    return {"embedded": total}


def assign_client(db: Session, source: m.Source, client_id: uuid.UUID | None) -> None:
    """File an unassigned source under a client, or return it to unassigned. Never moves evidence between clients directly."""
    if source.client_id == client_id:
        return
    versions = db.scalars(select(m.SourceVersion).where(m.SourceVersion.source_id == source.id)).all()
    ids = [v.id for v in versions]
    if source.client_id is not None:
        if client_id is not None:
            raise conflict("already_filed", "Unlink this source from its current client first")
        used = db.scalar(select(m.EvidenceLink.id).where(m.EvidenceLink.source_version_id.in_(ids)).limit(1)) or db.scalar(
            select(m.MatterSource.id).where(m.MatterSource.source_id == source.id).limit(1)
        )
        if used or source.matter_id:
            raise conflict("source_in_use", "This source is used in a matter, so it cannot be moved")

    def children() -> None:
        for chunk_table in (m.SourceChunk,):
            db.query(chunk_table).filter(chunk_table.source_version_id.in_(ids)).update({"client_id": client_id}, synchronize_session=False)

    if client_id is None:
        children()
        for v in versions:
            v.client_id = None
        db.flush()
        source.client_id = None
        db.flush()
    else:
        source.client_id = client_id
        db.flush()
        for v in versions:
            v.client_id = client_id
        db.flush()
        children()


def link_matter(db: Session, source: m.Source, matter: m.Matter) -> None:
    if source.client_id != matter.client_id:
        raise ApiError(409, "different_client", "That source belongs to a different client")
    if source.access_scope == "matter" and source.matter_id not in (None, matter.id):
        raise conflict("restricted_source", "That source is restricted to another matter")
    if not db.scalar(select(m.MatterSource.id).where(m.MatterSource.source_id == source.id, m.MatterSource.matter_id == matter.id)):
        db.add(m.MatterSource(client_id=matter.client_id, matter_id=matter.id, source_id=source.id))
        db.flush()


def full_text(db: Session, version_id: uuid.UUID) -> str:
    out: list[str] = []
    position = 0
    for c in db.scalars(select(m.SourceChunk).where(m.SourceChunk.source_version_id == version_id).order_by(m.SourceChunk.ordinal)):
        out.append(" " * (c.char_start - position) + c.text)
        position = c.char_end
    return "".join(out)


def bytes_io(data: bytes) -> BinaryIO:
    return io.BytesIO(data)
