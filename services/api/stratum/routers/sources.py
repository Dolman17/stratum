from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from .. import models as m
from .. import storage
from ..config import get_settings
from ..context import Context, Ctx
from ..crud import Page, Resource, paginate, read_schema
from ..errors import ApiError, conflict, invalid
from ..jobs import enqueue
from ..services import evidence, ingestion, workflow
from ..services import search as searching

router = APIRouter()
SourceOut = read_schema(m.Source)
VersionOut = read_schema(m.SourceVersion)
FindingOut = read_schema(m.Finding, name="FindingDetail")
BundleOut = read_schema(m.Bundle, name="BundleDetail")
INLINE = {"application/pdf", "image/png", "image/jpeg", "audio/mpeg", "audio/wav", "audio/mp4", "audio/ogg", "audio/flac", "audio/webm", "video/mp4"}


class SourceWithVersion(BaseModel):
    source: SourceOut  # type: ignore[valid-type]
    version: VersionOut  # type: ignore[valid-type]
    duplicate_of: list[str] = []


class SourceDetail(SourceOut):  # type: ignore[valid-type,misc]
    versions: list[VersionOut] = []  # type: ignore[valid-type]
    matter_ids: list[uuid.UUID] = []


class SearchHit(BaseModel):
    source_id: uuid.UUID
    source_version_id: uuid.UUID
    version_number: int
    title: str
    kind: str
    text: str
    locator: dict[str, Any]
    matched: list[str]
    retrieved_at: datetime


class SearchOut(BaseModel):
    items: list[SearchHit]
    mode: str


class TextOut(BaseModel):
    chunks: list[dict[str, Any]]
    status: str
    error: str | None


class GlobalHit(BaseModel):
    kind: str
    id: uuid.UUID
    title: str
    detail: str
    link: str


class SourcePatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=500)
    kind: str | None = None


@router.get("/search", response_model=list[GlobalHit], tags=["search"])
def global_search(q: Annotated[str, Query(min_length=2, max_length=200)], ctx: Context):
    """Find records by name across everything this user may open. Content search needs a client: see /sources/search."""
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    out: list[GlobalHit] = []
    names = {c.id: c.name for c in ctx.all(m.Client)}

    def add(model: Any, columns: list[Any], kind: str, make: Any) -> None:
        stmt = ctx.scope(select(model).where(or_(*(c.ilike(like) for c in columns)), model.archived_at.is_(None)), model).limit(8)
        out.extend(GlobalHit(kind=kind, id=r.id, **make(r)) for r in ctx.db.scalars(stmt))

    who = lambda r: names.get(r.client_id, "Unassigned")  # noqa: E731
    paths = {"advisory": "advisory", "er_case": "cases", "assignment": "assignments", "retained": "clients"}
    add(m.Matter, [m.Matter.title, m.Matter.reference], "matter", lambda r: {"title": f"{r.reference} {r.title}", "detail": who(r), "link": f"/matters/{r.id}" if r.type in paths else "/"})
    add(m.Client, [m.Client.name], "client", lambda r: {"title": r.name, "detail": r.status, "link": f"/clients/{r.id}"})
    add(m.Contact, [m.Contact.name, m.Contact.email], "contact", lambda r: {"title": r.name, "detail": who(r), "link": f"/clients/{r.client_id}"})
    add(m.Document, [m.Document.title], "document", lambda r: {"title": r.title, "detail": who(r), "link": f"/documents/{r.id}"})
    add(m.Meeting, [m.Meeting.title], "meeting", lambda r: {"title": r.title, "detail": who(r), "link": f"/meetings/{r.id}"})
    add(m.Email, [m.Email.subject], "email", lambda r: {"title": r.subject, "detail": who(r), "link": f"/intake/{r.id}"})
    add(m.Task, [m.Task.title], "task", lambda r: {"title": r.title, "detail": who(r), "link": f"/matters/{r.matter_id}" if r.matter_id else "/"})
    add(m.Source, [m.Source.title], "source", lambda r: {"title": r.title, "detail": who(r), "link": f"/sources/{r.id}"})
    return out


@router.get("/sources/search", response_model=SearchOut, tags=["sources"])
def search_sources(
    client_id: uuid.UUID, q: Annotated[str, Query(min_length=2, max_length=1000)], ctx: Context, matter_id: uuid.UUID | None = None,
    kind: str | None = None, limit: Annotated[int, Query(ge=1, le=50)] = 20,
):  # fmt: skip
    if matter_id and ctx.get(m.Matter, matter_id).client_id != client_id:
        raise invalid("The matter belongs to a different client", matter_id="Different client")
    hits, mode = searching.search(ctx, client_id, q, matter_id, limit, kind.split(",") if kind else None)
    ctx.audit("source.searched", client_id=client_id, target_type="matter" if matter_id else "client", target_id=matter_id or client_id, details={"hits": len(hits)})
    ctx.db.commit()
    return {
        "mode": mode,
        "items": [
            SearchHit(source_id=h.source.id, source_version_id=h.version.id, version_number=h.version.number, title=h.source.title, kind=h.source.kind,
                      text=h.chunk.text, locator=searching.locator(h.chunk), matched=h.matched, retrieved_at=h.version.retrieved_at)
            for h in hits
        ],
    }  # fmt: skip


@router.get("/sources", response_model=Page[SourceOut], tags=["sources"])
def list_sources(
    ctx: Context, client_id: uuid.UUID | None = None, matter_id: uuid.UUID | None = None, kind: str | None = None, unassigned: bool = False,
    cursor: str | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 50, q: str | None = None,
):  # fmt: skip
    S = m.Source
    stmt = ctx.scope(select(S), S).where(S.archived_at.is_(None), S.state != "purged")
    if matter_id:
        ctx.get(m.Matter, matter_id)
        linked = select(m.MatterSource.source_id).where(m.MatterSource.matter_id == matter_id)
        # A matter-only grant also covers sources linked to that matter.
        stmt = select(S).where(S.archived_at.is_(None), S.state != "purged", or_(S.matter_id == matter_id, S.id.in_(linked)))
    if client_id:
        stmt = stmt.where(S.client_id == client_id)
    if unassigned:
        ctx.require_owner()
        stmt = stmt.where(S.client_id.is_(None))
    if kind:
        stmt = stmt.where(S.kind.in_(kind.split(",")))
    if q:
        stmt = stmt.where(S.title.icontains(q, autoescape=True))
    rows, following = paginate(ctx, stmt, S, S.created_at, cursor, limit)
    return {"items": rows, "next_cursor": following}


@router.post("/sources", response_model=SourceWithVersion, status_code=201, tags=["sources"])
def upload(
    ctx: Context, request: Request, file: Annotated[UploadFile, File()], client_id: Annotated[uuid.UUID | None, Form()] = None,
    matter_id: Annotated[uuid.UUID | None, Form()] = None, source_id: Annotated[uuid.UUID | None, Form()] = None,
    title: Annotated[str | None, Form(max_length=500)] = None, kind: Annotated[str, Form()] = "document",
    access_scope: Annotated[str, Form()] = "client",
):  # fmt: skip
    """Upload a new source, or a new version of an existing one when ``source_id`` is given."""
    limit = get_settings().max_upload_bytes
    if (file.size or 0) > limit:
        raise ApiError(422, "too_large", f"Files can be up to {limit // 1024 // 1024} MB", {"file": "Too large"})
    name = file.filename or "file"
    if source_id:
        source = ctx.get(m.Source, source_id)
        version, created = ingestion.add_version(ctx.db, source, file.file, name, size_hint=file.size or 0, priority="interactive")
        if not created:
            raise conflict("duplicate_version", f"This file is identical to version {version.number}")
    else:
        if kind not in m.Source.kind.type.enums or access_scope not in ("client", "matter"):  # type: ignore[attr-defined]
            raise invalid("Choose a listed kind and access scope")
        probe = m.Source(client_id=client_id, matter_id=matter_id, title=title or name, kind=kind, access_scope=access_scope)
        if probe.client_id is None and probe.matter_id is None:
            raise invalid("Choose a client", client_id="Required")
        if access_scope == "matter" and not matter_id:
            raise invalid("Choose the matter this source is restricted to", matter_id="Required")
        ctx.check_refs(probe)
        source, version = ingestion.add_source(
            ctx.db, file.file, name, title=title or ingestion.safe_name(name), client_id=probe.client_id, matter_id=matter_id, kind=kind,
            access_scope=access_scope, provider="upload", size_hint=file.size or 0, priority="interactive",
        )  # fmt: skip
        if matter_id:
            ingestion.link_matter(ctx.db, source, ctx.get(m.Matter, matter_id))
    twins = ctx.db.scalars(
        ctx.scope(select(m.Source.title).join(m.SourceVersion, m.SourceVersion.source_id == m.Source.id), m.Source)
        .where(m.SourceVersion.sha256 == version.sha256, m.Source.id != source.id, m.Source.client_id == source.client_id).limit(5)
    ).all()  # fmt: skip
    ctx.audit("source.uploaded", version, details={"sha256": version.sha256, "size": version.size})
    ctx.db.commit()
    return {"source": source, "version": version, "duplicate_of": twins}


def _source(ctx: Ctx, id: uuid.UUID) -> m.Source:
    """A matter-only grant also covers sources that are linked to that matter."""
    if not ctx.is_owner:
        row = ctx.db.get(m.Source, id)
        if row and ctx.db.scalar(select(m.MatterSource.id).where(m.MatterSource.source_id == id, m.MatterSource.matter_id.in_(ctx.matters))):
            return row
    return ctx.get(m.Source, id)


def _version(ctx: Ctx, version_id: uuid.UUID) -> m.SourceVersion:
    version = ctx.db.get(m.SourceVersion, version_id)
    if version is None:
        raise ApiError(404, "not_found", "That record does not exist or you do not have access to it")
    _source(ctx, version.source_id)
    return version


@router.get("/sources/{id}", response_model=SourceDetail, tags=["sources"])
def get_source(id: uuid.UUID, ctx: Context):
    source = _source(ctx, id)
    out = SourceDetail.model_validate(source)
    out.versions = [VersionOut.model_validate(v) for v in ctx.db.scalars(select(m.SourceVersion).where(m.SourceVersion.source_id == id).order_by(m.SourceVersion.number.desc()))]
    out.matter_ids = list(ctx.db.scalars(select(m.MatterSource.matter_id).where(m.MatterSource.source_id == id)))
    return out


@router.patch("/sources/{id}", response_model=SourceOut, tags=["sources"])
def update_source(id: uuid.UUID, body: SourcePatch, ctx: Context):
    source = _source(ctx, id)
    if body.kind and body.kind not in m.Source.kind.type.enums:  # type: ignore[attr-defined]
        raise invalid("Choose a listed kind", kind="Not a listed value")
    for key, value in body.model_dump(exclude_none=True).items():
        setattr(source, key, value)
    ctx.audit("source.updated", source)
    ctx.db.commit()
    return source


@router.post("/sources/{id}/link/{matter_id}", status_code=204, tags=["sources"])
def link(id: uuid.UUID, matter_id: uuid.UUID, ctx: Context):
    source, matter = _source(ctx, id), ctx.get(m.Matter, matter_id)
    if source.client_id is None:
        ctx.require_owner()
        ingestion.assign_client(ctx.db, source, matter.client_id)
    ingestion.link_matter(ctx.db, source, matter)
    ctx.audit("source.linked", source, details={"matter_id": str(matter_id)})
    ctx.db.commit()


@router.delete("/sources/{id}/link/{matter_id}", status_code=204, tags=["sources"])
def unlink(id: uuid.UUID, matter_id: uuid.UUID, ctx: Context):
    source = _source(ctx, id)
    ctx.get(m.Matter, matter_id)
    used = ctx.db.scalar(
        select(m.EvidenceLink.id).join(m.SourceVersion, m.SourceVersion.id == m.EvidenceLink.source_version_id)
        .where(m.SourceVersion.source_id == id, m.EvidenceLink.matter_id == matter_id, m.EvidenceLink.archived_at.is_(None)).limit(1)
    )  # fmt: skip
    if used:
        raise conflict("source_in_use", "Evidence in this matter cites this source. Remove those links first")
    row = ctx.db.scalar(select(m.MatterSource).where(m.MatterSource.source_id == id, m.MatterSource.matter_id == matter_id))
    if row:
        ctx.db.delete(row)
    ctx.audit("source.unlinked", source, details={"matter_id": str(matter_id)})
    ctx.db.commit()


@router.get("/source-versions/{id}", response_model=SourceWithVersion, tags=["sources"])
def get_version(id: uuid.UUID, ctx: Context):
    version = _version(ctx, id)
    return {"version": version, "source": ctx.db.get(m.Source, version.source_id)}


@router.get("/source-versions/{id}/text", response_model=TextOut, tags=["sources"])
def version_text(id: uuid.UUID, ctx: Context):
    version = _version(ctx, id)
    if not ingestion.usable(version):
        raise conflict("quarantined", "This file is quarantined until it passes the malware scan")
    rows = ctx.db.scalars(select(m.SourceChunk).where(m.SourceChunk.source_version_id == id).order_by(m.SourceChunk.ordinal))
    ctx.audit("source.viewed", version)
    ctx.db.commit()
    return {"status": version.extraction_status, "error": version.extraction_error, "chunks": [{"text": c.text, **searching.locator(c)} for c in rows]}


@router.get("/source-versions/{id}/content", tags=["sources"], response_class=StreamingResponse)
def content(id: uuid.UUID, request: Request, ctx: Context, download: bool = False):
    """Stream the original, with byte ranges for audio seeking."""
    version = _version(ctx, id)
    if not ingestion.usable(version):
        raise conflict("quarantined", "This file is quarantined until it passes the malware scan")
    start, end, status = 0, version.size, 200
    found = re.fullmatch(r"bytes=(\d*)-(\d*)", request.headers.get("range", ""))
    if found and any(found.groups()):
        a, b = found.groups()
        start = int(a) if a else max(0, version.size - int(b))
        end = min(version.size, int(b) + 1) if a and b else version.size
        if start >= version.size or start >= end:
            raise ApiError(416, "range", "That part of the file does not exist")
        status = 206
    if start == 0:
        ctx.audit("source.downloaded" if download else "source.streamed", version)
        ctx.db.commit()
    inline = version.mime in INLINE and not download
    headers = {
        "Content-Length": str(end - start), "Accept-Ranges": "bytes", "Cache-Control": "private, no-store",
        "Content-Disposition": f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(version.filename)}",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; media-src 'self'; img-src 'self'; frame-ancestors 'self'",
    }  # fmt: skip
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end - 1}/{version.size}"
    return StreamingResponse(storage.stream(version.pointer, version.size, start, end), status, headers, media_type=version.mime if inline else "application/octet-stream")


class VerifyOut(BaseModel):
    valid: bool
    sha256: str
    checked_at: datetime


@router.post("/source-versions/{id}/verify", response_model=VerifyOut, tags=["sources"])
def verify_hash(id: uuid.UUID, ctx: Context):
    version = _version(ctx, id)
    ok = storage.verify(version.pointer, version.size, version.sha256)
    ctx.audit("source.verified", version, details={"valid": ok})
    ctx.db.commit()
    return {"valid": ok, "sha256": version.sha256, "checked_at": m.now()}


@router.post("/source-versions/{id}/reprocess", status_code=202, tags=["sources"])
def reprocess(id: uuid.UUID, ctx: Context) -> dict[str, str]:
    version = _version(ctx, id)
    if version.scan_status == "infected":
        raise conflict("quarantined", "An infected file cannot be processed")
    if version.extraction_status == "failed":
        version.extraction_status, version.extraction_error = "pending", None
    row = enqueue(ctx.db, "ingest.process", {"version_id": str(id)}, client_id=version.client_id, priority="interactive")
    ctx.db.commit()
    return {"job_id": str(row.id)}


# --- Evidence ---------------------------------------------------------------------------------------------------
Resource(m.EvidenceLink, "/evidence-links", create=["matter_id", "allegation_id", "source_version_id", "participant_id", "relation", "locator", "quote", "note"],
         update=["participant_id", "relation", "locator", "quote", "note", "verification"], filters=["matter_id", "allegation_id", "source_version_id"],
         before_create=evidence.prepare_link, before_update=evidence.prepare_link).install(router)  # fmt: skip
Resource(m.EvidenceEdge, "/evidence-edges", create=["matter_id", "from_kind", "from_id", "to_kind", "to_id", "relation", "note"], update=["note"],
         filters=["matter_id"], before_create=evidence.check_edge).install(router)  # fmt: skip
Resource(m.EvidenceGap, "/evidence-gaps", create=["matter_id", "allegation_id", "participant_id", "kind", "description"],
         update=["kind", "description", "state"], filters=["matter_id", "allegation_id", "state"]).install(router)  # fmt: skip


@router.get("/matters/{id}/evidence-matrix", tags=["matters"], response_model=dict[str, Any])
def evidence_matrix(id: uuid.UUID, ctx: Context):
    return evidence.matrix(ctx, id)


@router.get("/matters/{id}/evidence-graph", tags=["matters"], response_model=dict[str, Any])
def evidence_graph(id: uuid.UUID, ctx: Context):
    return evidence.graph(ctx, id)


# --- Findings ---------------------------------------------------------------------------------------------------
def _new_finding(ctx: Ctx, x: m.Finding) -> None:
    x.finding_type = x.finding_type or "finding"
    workflow.check_finding(ctx, x)


def _finding_edit(ctx: Ctx, x: m.Finding, changes: dict[str, Any]) -> None:
    if x.status != "draft":
        raise conflict("finding_final", "A final finding cannot be edited. Create a revision instead")


FINDING = ["outcome", "rationale", "limitations", "contrary_evidence", "mitigation", "appeal_information"]
Resource(m.Finding, "/findings", create=["matter_id", "allegation_id", "finding_type", *FINDING], update=FINDING, filters=["matter_id", "allegation_id", "status", "finding_type"],
         before_create=_new_finding, before_update=_finding_edit, before_archive=lambda c, x: _finding_edit(c, x, {})).install(router)  # fmt: skip


class EvidenceSet(BaseModel):
    evidence_link_ids: list[uuid.UUID]


@router.get("/findings/{id}/evidence", response_model=EvidenceSet, tags=["findings"])
def finding_evidence(id: uuid.UUID, ctx: Context):
    ctx.get(m.Finding, id)
    return {"evidence_link_ids": ctx.db.scalars(select(m.FindingEvidence.evidence_link_id).where(m.FindingEvidence.finding_id == id)).all()}


@router.put("/findings/{id}/evidence", response_model=EvidenceSet, tags=["findings"])
def set_finding_evidence(id: uuid.UUID, body: EvidenceSet, ctx: Context):
    f = ctx.get(m.Finding, id, lock=True)
    _finding_edit(ctx, f, {})
    for row in ctx.db.scalars(select(m.FindingEvidence).where(m.FindingEvidence.finding_id == id)):
        ctx.db.delete(row)
    ctx.db.flush()
    for link_id in dict.fromkeys(body.evidence_link_ids):
        link_row = ctx.get(m.EvidenceLink, link_id)
        if link_row.matter_id != f.matter_id or (f.allegation_id and link_row.allegation_id != f.allegation_id):
            raise invalid("Choose evidence recorded for this allegation", evidence_link_ids="Different allegation or matter")
        ctx.db.add(m.FindingEvidence(matter_id=f.matter_id, finding_id=f.id, evidence_link_id=link_id))
    ctx.audit("finding.evidence", f, details={"count": len(body.evidence_link_ids)})
    ctx.db.commit()
    return body


@router.post("/findings/{id}/finalise", response_model=FindingOut, tags=["findings"])
def finalise(id: uuid.UUID, ctx: Context):
    """Recorded as the signed-in person's own decision."""
    f = ctx.get(m.Finding, id, lock=True)
    _finding_edit(ctx, f, {})
    evidence.finalise_finding(ctx, f)
    f.status, f.reviewer_id, f.decided_at = "final", ctx.user.id, m.now()
    if f.supersedes_id:
        old = ctx.get(m.Finding, f.supersedes_id)
        old.status = "superseded"
    if f.allegation_id:
        ctx.get(m.Allegation, f.allegation_id).status = "found"
    ctx.audit("finding.finalised", f)
    ctx.db.commit()
    return f


@router.post("/findings/{id}/revise", response_model=FindingOut, status_code=201, tags=["findings"])
def revise(id: uuid.UUID, ctx: Context):
    old = ctx.get(m.Finding, id, lock=True)
    if old.status != "final":
        raise conflict("finding_not_final", "Only a final finding needs a revision")
    if ctx.db.scalar(select(m.Finding.id).where(m.Finding.supersedes_id == id)):
        raise conflict("already_revised", "A revision of this finding already exists")
    new = m.Finding(client_id=old.client_id, matter_id=old.matter_id, allegation_id=old.allegation_id, finding_type=old.finding_type, supersedes_id=old.id,
                    **{k: getattr(old, k) for k in FINDING})  # fmt: skip
    ctx.db.add(new)
    ctx.db.flush()
    for link_id in ctx.db.scalars(select(m.FindingEvidence.evidence_link_id).where(m.FindingEvidence.finding_id == id)).all():
        ctx.db.add(m.FindingEvidence(matter_id=new.matter_id, finding_id=new.id, evidence_link_id=link_id))
    ctx.audit("finding.revised", new, details={"supersedes": str(id)})
    ctx.db.commit()
    return new


# --- Bundles ----------------------------------------------------------------------------------------------------
class BundleItem(BaseModel):
    source_version_id: uuid.UUID
    title: str = Field(min_length=1, max_length=300)


class BundleIn(BaseModel):
    matter_id: uuid.UUID
    title: str = Field(min_length=1, max_length=300)
    items: list[BundleItem] = Field(min_length=1, max_length=500)


@router.get("/bundles", response_model=list[BundleOut], tags=["bundles"])
def bundles(matter_id: uuid.UUID, ctx: Context):
    ctx.get(m.Matter, matter_id)
    return ctx.all(m.Bundle, m.Bundle.matter_id == matter_id, m.Bundle.archived_at.is_(None), order=m.Bundle.created_at.desc())


@router.post("/bundles", response_model=BundleOut, status_code=202, tags=["bundles"])
def create_bundle(body: BundleIn, ctx: Context):
    matter = ctx.get(m.Matter, body.matter_id)
    for item in body.items:
        version = _version(ctx, item.source_version_id)
        if version.client_id != matter.client_id:
            raise invalid("A source belongs to a different client", items="Different client")
        ctx.check_source_for_matter(version, matter.id, "items")
    row = m.Bundle(client_id=matter.client_id, matter_id=matter.id, title=body.title, status="building",
                   items=[{"source_version_id": str(i.source_version_id), "title": i.title} for i in body.items])  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    enqueue(ctx.db, "bundle.build", {"bundle_id": str(row.id)}, client_id=matter.client_id, matter_id=matter.id, priority="interactive", idempotency_key=f"bundle:{row.id}")
    ctx.audit("bundle.created", row, details={"items": len(body.items)})
    ctx.db.commit()
    return row
