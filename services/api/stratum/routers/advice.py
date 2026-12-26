from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select

from .. import models as m
from ..context import Context, Owner
from ..crud import IfMatch, Resource, check_version, read_schema
from ..errors import conflict
from ..services import advice as service
from ..services import legal
from ..services.clock import today

router = APIRouter()
AdviceOut = read_schema(m.Advice, name="AdviceDetail")
FIELDS = ["question", "issue", "jurisdiction", "as_at", "research", "policy_references", "draft", "citations", "follow_up_at"]


def _create(ctx: Any, a: m.Advice) -> None:
    matter = ctx.get(m.Matter, a.matter_id)
    a.client_id = matter.client_id
    if a.citations:
        a.citations = service.check_citations(ctx, a, a.citations)
    a.status = "draft" if a.draft else "research" if a.research else "question"


Resource(m.Advice, "/advice", create=["matter_id", *FIELDS], update=FIELDS, filters=["client_id", "matter_id", "status", "needs_review"], search=["question", "draft"],
         before_create=_create, before_update=service.before_update).install(router)  # fmt: skip


class ApproveIn(BaseModel):
    acknowledge_unsupported: bool = False


@router.post("/advice/{id}/approve", response_model=AdviceOut, tags=["advice"])
def approve(id: uuid.UUID, body: ApproveIn, ctx: Owner, if_match: IfMatch = None):
    row = ctx.get(m.Advice, id, lock=True)
    check_version(row, if_match)
    service.approve(ctx, row, body.acknowledge_unsupported)
    ctx.audit("advice.approved", row, details={"citations": len(row.citations)})
    ctx.db.commit()
    return row


class StatusIn(BaseModel):
    status: str = Field(pattern="^(delivered|follow_up|closed|draft)$")


@router.post("/advice/{id}/status", response_model=AdviceOut, tags=["advice"])
def set_status(id: uuid.UUID, body: StatusIn, ctx: Context, if_match: IfMatch = None):
    """Record delivery by other means, follow-up, closing or reopening."""
    row = ctx.get(m.Advice, id, lock=True)
    check_version(row, if_match)
    allowed = {"delivered": ("approved",), "follow_up": ("delivered",), "closed": ("approved", "delivered", "follow_up"), "draft": ("closed",)}
    if row.status not in allowed[body.status]:
        raise conflict("wrong_state", f"Advice cannot move from {row.status.replace('_', ' ')} to {body.status.replace('_', ' ')}")
    if body.status == "delivered":
        row.delivered_at = m.now()
    if body.status == "draft":
        row.approved_at = row.approved_by = None
    row.status = body.status
    ctx.audit("advice.status", row, details={"to": body.status})
    ctx.db.commit()
    return row


@router.get("/advice/{id}/policies", response_model=list[dict[str, Any]], tags=["advice"])
def applicable_policies(id: uuid.UUID, ctx: Context):
    row = ctx.get(m.Advice, id)
    return legal.policies(ctx.db, row.client_id, row.as_at or today())


class PrecedentIn(BaseModel):
    text: str = Field(min_length=20, max_length=50_000)


class PrecedentCheck(BaseModel):
    advice: AdviceOut  # type: ignore[valid-type]
    flags: list[str]


@router.post("/advice/{id}/precedent", response_model=PrecedentCheck, tags=["precedents"])
def propose_precedent(id: uuid.UUID, body: PrecedentIn, ctx: Context):
    row = ctx.get(m.Advice, id, lock=True)
    if row.approved_text is None:
        raise conflict("not_approved", "Only approved advice can become a precedent")
    row.precedent_text, row.precedent_status = body.text, "proposed"
    ctx.audit("precedent.proposed", row)
    ctx.db.commit()
    return {"advice": row, "flags": service.anonymisation_flags(ctx, body.text) if ctx.is_owner else []}


class DecideIn(BaseModel):
    approve: bool


@router.post("/advice/{id}/precedent/decide", response_model=AdviceOut, tags=["precedents"])
def decide_precedent(id: uuid.UUID, body: DecideIn, ctx: Owner):
    row = ctx.get(m.Advice, id, lock=True)
    service.decide_precedent(ctx, row, body.approve)
    ctx.audit("precedent.decided", row, details={"approved": body.approve})
    ctx.db.commit()
    return row


class PrecedentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    precedent_text: str
    jurisdiction: str
    as_at: date | None
    approved_at: datetime | None
    needs_review: bool


@router.get("/precedents", response_model=list[PrecedentOut], tags=["precedents"])
def precedents(ctx: Context, q: str = "", limit: int = 50):
    """Approved, anonymised advice. This is the only content shared between clients, and it never names one."""
    A = m.Advice
    stmt = select(A).where(A.precedent_status == "approved", A.archived_at.is_(None))
    if q.strip():
        stmt = stmt.where(or_(*(A.precedent_text.icontains(w, autoescape=True) for w in q.split()[:8])))
    return ctx.db.scalars(stmt.order_by(A.approved_at.desc()).limit(min(limit, 100))).all()
