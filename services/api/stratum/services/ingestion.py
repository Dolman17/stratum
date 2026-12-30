"""Immutable source versions: store, scan, extract, chunk and embed."""

from __future__ import annotations

import hashlib
import io
import json
import re
import socket
import struct
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .. import models as m
from .. import storage
from ..config import get_settings
from ..converter import runner
from ..converter.core import DOCX, MSG, PPTX, XLSX, ZIP, ConversionError
from ..db import outside
from ..errors import ApiError, conflict, invalid
from ..events import emit
from ..jobs import Defer, Retry, enqueue, heartbeat, job

EXTENSIONS = {
    ".pdf": "application/pdf", ".docx": DOCX, ".xlsx": XLSX, ".pptx": PPTX, ".txt": "text/plain", ".md": "text/plain",
    ".csv": "text/csv", ".html": "text/html", ".htm": "text/html", ".eml": "message/rfc822", ".vtt": "text/vtt", ".srt": "text/plain",
    ".msg": MSG, ".zip": ZIP,
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".mp3": "audio/mpeg", ".wav": "audio/wav",
    ".mp4": "video/mp4", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".flac": "audio/flac", ".webm": "audio/webm",
}  # fmt: skip
MAGIC: list[tuple[str, tuple[str, ...]]] = [
    ("application/pdf", (".pdf",)), ("zip", (".docx", ".xlsx", ".pptx", ".zip")), ("image/png", (".png",)), ("image/jpeg", (".jpg", ".jpeg")),
]  # fmt: skip
AUDIO = ("audio/", "video/")
CHUNK = 1200
HOLDERS = ("message/rfc822", MSG, ZIP)  # May hold further files.
DEPTH, OCR_PAGES, OCR_AT_ONCE = 3, 500, 4
POOR = 60  # Below this, recognised text is likely to contain mistakes that matter.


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
    if ext == ".msg":
        if not head.startswith(b"\xd0\xcf\x11\xe0"):
            raise invalid("The file content does not match its extension", file="Content mismatch")
        return mime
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
        extraction_status="not_applicable" if media else "pending",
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
    db.execute(delete(m.SourceLayout).where(m.SourceLayout.source_version_id == version.id))
    offset = 0
    for i, p in enumerate(pages):
        if layout := p.get("layout"):
            db.add(m.SourceLayout(client_id=version.client_id, source_version_id=version.id, ordinal=i, page=p.get("page"), char_start=offset, **_layout(layout)))
        offset += len(p["text"]) + 1
    db.flush()
    if chunks:
        enqueue(db, "ingest.embed", {"version_id": str(version.id)}, client_id=version.client_id, idempotency_key=f"embed:{version.id}:{get_settings().embedding_model}", priority="overnight")
    return len(chunks)


def _layout(layout: dict[str, Any]) -> dict[str, Any]:
    """Places only. The few words about a sheet or a message are kept with the first place."""
    extra = {k: v for k, v in layout.items() if k not in ("kind", "width", "height", "quality", "spans")}
    return {"kind": layout["kind"], "width": layout.get("width"), "height": layout.get("height"), "quality": layout.get("quality"), "spans": [extra, *layout["spans"]]}


def _recognise(db: Session, row: m.Job, path: Path, version: m.SourceVersion, pages: list[dict[str, Any]]) -> str | None:
    """Read the pages that are pictures, a few at a time. Returns what a person should know, or None."""
    scanned = [i for i, p in enumerate(pages) if p.get("scanned")]
    if not scanned:
        return None
    problem, missed = "", max(0, len(scanned) - OCR_PAGES)
    for start in range(0, min(len(scanned), OCR_PAGES), OCR_AT_ONCE):
        part = scanned[start : start + OCR_AT_ONCE]
        try:
            for i, read in zip(part, runner.recognise(path, version.mime, [pages[i]["page"] for i in part]), strict=True):
                pages[i] = read
        except ConversionError as exc:
            problem, missed = str(exc), missed + len(part)
        heartbeat(db, row)
    if missed == len(pages):
        raise ConversionError(problem or "No page could be read")
    poor = [p["page"] for p in pages if (q := (p.get("layout") or {}).get("quality")) is not None and q < POOR]
    notes = [f"{missed} scanned page(s) could not be read. {problem}".strip()] if missed else []
    if poor:
        notes.append(f"The text of page {', '.join(map(str, poor[:20]))} was hard to recognise. Check it against the original")
    return " ".join(notes) or None


def _depth(db: Session, version: m.SourceVersion) -> int:
    depth, at = 0, version.derived_from_id
    while at and depth <= DEPTH:
        depth, at = depth + 1, db.scalar(select(m.SourceVersion.derived_from_id).where(m.SourceVersion.id == at))
    return depth


def inside_key(source_id: uuid.UUID, name: str = "") -> str:
    return f"inside:{source_id}:" + (hashlib.sha256(name.encode()).hexdigest() if name else "")


def _unpack(db: Session, path: Path, version: m.SourceVersion, source: m.Source) -> str | None:
    """File what is inside a message or a ZIP as sources of their own, each with its own scan. Returns what was left out."""
    if version.mime not in HOLDERS or source.provider == "gmail":  # Mail synchronisation files its attachments itself.
        return None
    if _depth(db, version) >= DEPTH:
        return f"Files are nested more than {DEPTH} deep, so the innermost ones were not opened"
    try:
        packed = runner.unpack(path, version.mime)
    except ConversionError as exc:
        return f"The files inside were not read: {exc}"
    left, seen = [], set()
    matters = db.scalars(select(m.Matter).join(m.MatterSource, m.MatterSource.matter_id == m.Matter.id).where(m.MatterSource.source_id == source.id)).all()
    with zipfile.ZipFile(io.BytesIO(packed)) as z:
        for item in json.loads(z.read("index.json")):
            name = item["name"]
            if "part" not in item:
                left.append(f"{safe_name(name)} ({item['skipped']})")
                continue
            data, key = z.read(item["part"]), inside_key(source.id, name)
            try:
                child = db.scalar(select(m.Source).where(m.Source.provider == "upload", m.Source.external_id == key))
                if child is not None and child.state == "purged":
                    continue
                with db.begin_nested():
                    if child is None:
                        child, _ = add_source(db, bytes_io(data), name, provider="upload", external_id=key, kind="attachment", client_id=source.client_id, matter_id=source.matter_id,
                                              access_scope=source.access_scope, path=f"{source.path or source.title}/{name}"[:1000], derived_from=version.id)  # fmt: skip
                        for matter in matters:
                            link_matter(db, child, matter)
                    else:
                        add_version(db, child, bytes_io(data), name, derived_from=version.id)
                        child.state = "active"
                seen.add(child.id)
            except ApiError as exc:
                if exc.status != 422:
                    raise
                left.append(f"{safe_name(name)} ({exc.message.rstrip('.')})")
    for gone in db.scalars(select(m.Source).where(m.Source.external_id.like(inside_key(source.id) + "%"), m.Source.state == "active", m.Source.id.not_in(seen or {uuid.uuid4()}))):
        gone.state = "deleted_at_origin"  # The newer version of the file no longer holds it.
    return f"Not read: {'; '.join(left)}" if left else None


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
        source = db.get(m.Source, version.source_id)
        assert source is not None
        if version.extraction_status == "not_applicable":
            _filed(db, version)
            return {"scan": version.scan_status}
        try:
            db.commit()  # The scan result stands, and no connection is held while programs run.
            pages = runner.extract(path, version.mime)
            notes = [_recognise(db, row, path, version, pages), _unpack(db, path, version, source)]
            count = store_chunks(db, version, pages)
            version.extraction_error = " ".join(n for n in notes if n)[:500] or None
            _filed(db, version)
        except ConversionError as exc:
            version.extraction_status, version.extraction_error = "failed", str(exc)[:500]
            _filed(db, version)
            return {"extraction": "failed"}
        emit(db, "source", {"id": str(version.source_id), "extraction": "done"}, version.client_id)
        return {"chunks": count}
    finally:
        path.unlink(missing_ok=True)


def _filed(db: Session, version: m.SourceVersion) -> None:
    """Tell the cases that use this source that a version of it can be read, or cannot."""
    for matter_id in db.scalars(select(m.MatterSource.matter_id).where(m.MatterSource.source_id == version.source_id)).all():
        enqueue(db, "case.filed", {"version_id": str(version.id), "matter_id": str(matter_id)}, client_id=version.client_id, matter_id=matter_id)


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
