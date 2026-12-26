from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from .. import models as m
from ..context import Context, Ctx, Owner
from ..crud import IfMatch, Resource, check_version, read_schema
from ..errors import conflict, invalid
from ..jobs import enqueue
from ..services import legal

router = APIRouter()
SessionOut = read_schema(m.ResearchSession, name="ResearchDetail")
VersionOut = read_schema(m.LegalVersion)
ChangeOut = read_schema(m.LegalChange)
SourceOut = read_schema(m.LegalSource, name="LegalSourceDetail")


# --- Legal sources ----------------------------------------------------------------------------------------------
def _source(ctx: Ctx, x: m.LegalSource, changes: dict[str, Any] | None = None) -> None:
    ctx.require_owner()
    if changes is None:
        legal.check_url(x.url)
    regions = (changes or {}).get("jurisdictions", x.jurisdictions)
    if not regions or set(regions) - set(m.core.JURISDICTIONS):  # type: ignore[attr-defined]
        raise invalid("Choose at least one jurisdiction", jurisdictions="Required")


def _fetch(ctx: Ctx, x: m.LegalSource) -> None:
    if x.authority_type != "policy":
        enqueue(ctx.db, "legal.refresh", {"source_id": str(x.id)}, priority="interactive", max_attempts=3)


EDIT = ["title", "publisher", "authority_type", "jurisdictions", "refresh_days", "status"]
Resource(m.LegalSource, "/legal-sources", create=["url", *EDIT[:-1]], update=EDIT, filters=["authority_type", "status"], search=["title", "publisher"], order="title", descending=False,
         before_create=_source, after_create=_fetch, before_update=_source, before_archive=_source).install(router)  # fmt: skip


@router.post("/legal-sources/{id}/refresh", status_code=202, tags=["legal-sources"])
def refresh(id: uuid.UUID, ctx: Context) -> dict[str, str]:
    source = ctx.get(m.LegalSource, id)
    job = enqueue(ctx.db, "legal.refresh", {"source_id": str(source.id)}, priority="interactive", max_attempts=3)
    ctx.db.commit()
    return {"job_id": str(job.id)}


class ManualIn(BaseModel):
    text: str = Field(min_length=20, max_length=5_000_000)
    effective_from: date | None = None
    effective_to: date | None = None
    note: str | None = Field(None, max_length=2000)


@router.post("/legal-sources/{id}/import", response_model=VersionOut, status_code=201, tags=["legal-sources"])
def import_text(id: uuid.UUID, body: ManualIn, ctx: Owner):
    source = ctx.get(m.LegalSource, id, lock=True)
    parsed = {**legal.manual_text(body.text), "effective_from": body.effective_from, "effective_to": body.effective_to, "note": body.note}
    row, created = legal.add_version(ctx.db, source, parsed, "manual")
    if not created:
        raise conflict("duplicate_version", f"This text is identical to version {row.number}")
    ctx.audit("legal.imported", row, details={"sha256": row.sha256})
    ctx.db.commit()
    return row


@router.get("/legal-sources/{id}/versions", response_model=list[VersionOut], tags=["legal-sources"])
def versions(id: uuid.UUID, ctx: Context):
    ctx.get(m.LegalSource, id)
    return ctx.db.scalars(select(m.LegalVersion).where(m.LegalVersion.legal_source_id == id).order_by(m.LegalVersion.number.desc())).all()


@router.post("/legal-versions/{id}/verify", response_model=VersionOut, tags=["legal-sources"])
def verify(id: uuid.UUID, ctx: Owner):
    row = ctx.get(m.LegalVersion, id, lock=True)
    row.verified_at, row.verified_by = m.now(), ctx.user.id
    ctx.audit("legal.verified", row)
    ctx.db.commit()
    return row


@router.get("/legal-changes", response_model=list[ChangeOut], tags=["legal-changes"])
def changes(ctx: Context, status: str = "pending"):
    if status not in m.LegalChange.status.type.enums:  # type: ignore[attr-defined]
        raise invalid("Choose a listed state", status="Unknown")
    rows = ctx.db.scalars(select(m.LegalChange).where(m.LegalChange.status == status).order_by(m.LegalChange.created_at.desc()).limit(200)).all()
    if ctx.is_owner:
        return rows
    out = []
    for r in rows:  # The impact list names client work, so it is cut down to what this person may open.
        seen = [i for i in r.impact if ctx.all(m.Advice if i["kind"] == "advice" else m.Template, (m.Advice if i["kind"] == "advice" else m.Template).id == uuid.UUID(i["id"]))]
        out.append(ChangeOut.model_validate(r).model_copy(update={"impact": seen}))
    return out


class ChangeReview(BaseModel):
    status: str = Field(pattern="^(reviewed|dismissed)$")
    note: str = Field(min_length=3, max_length=5000)


@router.post("/legal-changes/{id}/review", response_model=ChangeOut, tags=["legal-changes"])
def review_change(id: uuid.UUID, body: ChangeReview, ctx: Owner, if_match: IfMatch = None):
    row = ctx.get(m.LegalChange, id, lock=True)
    check_version(row, if_match)
    row.status, row.review_note, row.reviewed_at = body.status, body.note, m.now()
    ctx.audit("legal.change_reviewed", row, details={"status": body.status})
    ctx.db.commit()
    return row


# --- Research ---------------------------------------------------------------------------------------------------
def _reset(ctx: Ctx, x: m.ResearchSession, changes: dict[str, Any]) -> None:
    if {"question", "jurisdiction", "as_at"} & set(changes):
        changes.update(status="open", results={}, reviewed_at=None)
    elif changes and x.status == "reviewed":
        changes.update(status="searched", reviewed_at=None)


Resource(m.ResearchSession, "/research", create=["client_id", "matter_id", "question", "jurisdiction", "as_at"], update=["question", "jurisdiction", "as_at", "unresolved", "conclusion"],
         filters=["client_id", "matter_id", "status"], search=["question"], before_update=_reset).install(router)  # fmt: skip


@router.post("/research/{id}/search", response_model=SessionOut, tags=["research"])
def run_search(id: uuid.UUID, ctx: Context):
    row = ctx.get(m.ResearchSession, id, lock=True)
    result = legal.research(ctx.db, row.question, row.jurisdiction, row.as_at)
    if row.client_id:
        result["policies"] = legal.policies(ctx.db, row.client_id, row.as_at)
    row.results, row.status, row.reviewed_at = result, "searched", None
    ctx.audit("research.searched", row, details={"found": len(result["items"])})
    ctx.db.commit()
    return row


@router.post("/research/{id}/review", response_model=SessionOut, tags=["research"])
def review_research(id: uuid.UUID, ctx: Context, if_match: IfMatch = None):
    row = ctx.get(m.ResearchSession, id, lock=True)
    check_version(row, if_match)
    if row.status != "searched" or not (row.conclusion or "").strip():
        raise invalid("Search, then write a conclusion before marking this as reviewed", conclusion="Required")
    row.status, row.reviewed_at = "reviewed", m.now()
    ctx.audit("research.reviewed", row)
    ctx.db.commit()
    return row


# --- Notes and search -------------------------------------------------------------------------------------------
Resource(m.KnowledgeNote, "/notes", create=["client_id", "matter_id", "title", "body", "tags"], update=["title", "body", "tags"], filters=["client_id", "matter_id"], search=["title", "body"],
         order="updated_at").install(router)  # fmt: skip




@router.get("/knowledge/overview", response_model=dict[str, Any], tags=["knowledge"])
def overview(ctx: Context):
    S = m.LegalSource
    counts = dict(ctx.db.execute(select(S.status, func.count()).where(S.archived_at.is_(None)).group_by(S.status)).tuples().all())
    pending = ctx.db.scalar(select(func.count()).select_from(m.LegalChange).where(m.LegalChange.status == "pending")) or 0
    return {"sources": counts, "pending_changes": pending, "due": len(legal.due(ctx.db))}
