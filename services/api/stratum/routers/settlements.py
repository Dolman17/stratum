from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import select

from .. import models as m
from ..context import Context, Ctx, Owner
from ..crud import IfMatch, Resource, check_version, read_schema
from ..errors import conflict, invalid
from ..services import documents
from ..services import settlement as service

router = APIRouter()
SettlementOut = read_schema(m.Settlement, name="SettlementDetail")
CalculationOut = read_schema(m.SettlementCalculation)
EntryOut = read_schema(m.NegotiationEntry)
RateOut = read_schema(m.StatutoryRate, name="RateDetail")
FIELDS = ["employee_name", "jurisdiction", "confidentiality", "adviser_name", "adviser_firm", "adviser_insurance_confirmed"]


def _edit(ctx: Ctx, s: m.Settlement, changes: dict[str, Any]) -> None:
    if changes:
        service.reopen(s)


Resource(m.Settlement, "/settlements", create=["matter_id", *FIELDS], update=FIELDS, filters=["client_id", "matter_id", "status"], search=["employee_name"], before_update=_edit).install(router)


def _term(ctx: Ctx, t: m.SettlementTerm, changes: dict[str, Any] | None = None) -> None:
    s = ctx.get(m.Settlement, t.settlement_id, lock=True)
    t.client_id = s.client_id
    amount = (changes or {}).get("amount", t.amount)
    if amount is not None and amount < 0:
        raise invalid("Enter an amount of zero or more", amount="Cannot be negative")
    service.reopen(s)


TERM = ["category", "description", "basis", "amount", "tax_treatment", "status"]
Resource(m.SettlementTerm, "/settlement-terms", create=["settlement_id", *TERM], update=TERM, filters=["settlement_id", "client_id"], descending=False, before_create=_term, before_update=_term,
         before_archive=_term).install(router)  # fmt: skip


class SettlementFull(BaseModel):
    settlement: SettlementOut  # type: ignore[valid-type]
    calculation: CalculationOut | None  # type: ignore[valid-type]
    problems: dict[str, str]


def _full(ctx: Ctx, s: m.Settlement) -> dict[str, Any]:
    return {"settlement": s, "calculation": service.latest(ctx.db, s), "problems": service.problems(ctx.db, s)}


@router.get("/settlements/{id}/full", response_model=SettlementFull, tags=["settlements"])
def read_full(id: uuid.UUID, ctx: Context):
    return _full(ctx, ctx.get(m.Settlement, id))


@router.post("/settlements/{id}/calculate", response_model=SettlementFull, status_code=201, tags=["settlements"])
def calculate(id: uuid.UUID, body: service.Inputs, ctx: Context):
    s = ctx.get(m.Settlement, id, lock=True)
    row = service.run(ctx, s, body)
    ctx.audit("settlement.calculated", s, details={"input_hash": row.input_hash, "version": row.calculation_version})
    ctx.db.commit()
    return _full(ctx, s)


@router.get("/settlements/{id}/calculations", response_model=list[CalculationOut], tags=["settlements"])
def calculations(id: uuid.UUID, ctx: Context):
    ctx.get(m.Settlement, id)
    return ctx.db.scalars(select(m.SettlementCalculation).where(m.SettlementCalculation.settlement_id == id).order_by(m.SettlementCalculation.created_at.desc())).all()


class ReviewIn(BaseModel):
    kind: Literal["tax", "legal"]
    reviewer: str = Field(min_length=2, max_length=200)


@router.post("/settlements/{id}/review", response_model=SettlementFull, tags=["settlements"])
def review(id: uuid.UUID, body: ReviewIn, ctx: Owner, if_match: IfMatch = None):
    """Record that a named, qualified person has reviewed the current figures and terms."""
    s = ctx.get(m.Settlement, id, lock=True)
    check_version(s, if_match)
    if "calculation" in service.problems(ctx.db, s):
        raise conflict("calculation_stale", "Calculate again before recording a review")
    setattr(s, f"{body.kind}_reviewed_at", m.now())
    setattr(s, f"{body.kind}_reviewer", body.reviewer)
    s.status = "under_review"
    ctx.audit("settlement.reviewed", s, details={"kind": body.kind})
    ctx.db.commit()
    return _full(ctx, s)


@router.post("/settlements/{id}/approve", response_model=SettlementFull, tags=["settlements"])
def approve(id: uuid.UUID, ctx: Owner, if_match: IfMatch = None):
    s = ctx.get(m.Settlement, id, lock=True)
    check_version(s, if_match)
    gaps = service.problems(ctx.db, s)
    if gaps:
        raise invalid("Settlement is not ready for approval", **gaps)
    s.status, s.approved_at = "approved", m.now()
    ctx.audit("settlement.approved", s)
    ctx.db.commit()
    return _full(ctx, s)


class DraftIn(BaseModel):
    template_version_id: uuid.UUID | None = None


@router.post("/settlements/{id}/document", response_model=SettlementOut, status_code=201, tags=["settlements"])
def draft_agreement(id: uuid.UUID, body: DraftIn, ctx: Context):
    """Create a working draft in the document editor. It is never sent or signed from here."""
    s = ctx.get(m.Settlement, id, lock=True)
    content = service.agreement(ctx.db, s)
    d = ctx.get(m.Document, s.document_id, lock=True) if s.document_id else None
    if d is None:
        d = m.Document(client_id=s.client_id, matter_id=s.matter_id, title=f"Settlement agreement: {s.employee_name}", doc_type="settlement_agreement", current_number=0)
        ctx.db.add(d)
    if body.template_version_id:
        tv = ctx.get(m.TemplateVersion, body.template_version_id)
        if tv.status != "approved":
            raise conflict("template_not_approved", "Choose an approved template version")
        d.template_version_id, tv.used_at = tv.id, m.now()
    ctx.check_refs(d)
    ctx.db.flush()
    documents.add_version(ctx, d, content, {}, "Built from the recorded settlement terms")
    s.document_id = d.id
    ctx.audit("settlement.document", s)
    ctx.db.commit()
    return s


class EntryIn(BaseModel):
    party: Literal["employer", "employee", "adviser"]
    text: str = Field(min_length=1, max_length=20_000)
    amount: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    without_prejudice: bool = True
    occurred_at: AwareDatetime | None = None


@router.get("/settlements/{id}/negotiation", response_model=list[EntryOut], tags=["settlements"])
def negotiation(id: uuid.UUID, ctx: Context):
    ctx.get(m.Settlement, id)
    return ctx.db.scalars(select(m.NegotiationEntry).where(m.NegotiationEntry.settlement_id == id).order_by(m.NegotiationEntry.occurred_at, m.NegotiationEntry.created_at)).all()


@router.post("/settlements/{id}/negotiation", response_model=EntryOut, status_code=201, tags=["settlements"])
def add_entry(id: uuid.UUID, body: EntryIn, ctx: Context):
    s = ctx.get(m.Settlement, id)
    row = m.NegotiationEntry(client_id=s.client_id, settlement_id=id, **{**body.model_dump(), "occurred_at": body.occurred_at or m.now()})
    ctx.db.add(row)
    ctx.db.flush()
    ctx.audit("settlement.negotiation", row)
    ctx.db.commit()
    return row


# --- Statutory rates --------------------------------------------------------------------------------------------
def _rate(ctx: Ctx, r: m.StatutoryRate, changes: dict[str, Any] | None = None) -> None:
    ctx.require_owner()
    if not (changes or {}).get("source_url", r.source_url).startswith("https://"):
        raise invalid("Give the official web address for this figure", source_url="Must start with https://")
    if changes:
        r.verified_at = None


RATE = ["amount", "effective_from", "effective_to", "source_url"]
Resource(m.StatutoryRate, "/statutory-rates", create=["name", "jurisdiction", *RATE], update=RATE, filters=["name", "jurisdiction"], order="effective_from", before_create=_rate,
         before_update=_rate, before_archive=_rate).install(router)  # fmt: skip


@router.post("/statutory-rates/{id}/verify", response_model=RateOut, tags=["statutory-rates"])
def verify_rate(id: uuid.UUID, ctx: Owner, if_match: IfMatch = None):
    row = ctx.get(m.StatutoryRate, id, lock=True)
    check_version(row, if_match)
    row.verified_at = m.now()
    ctx.audit("statutory_rate.verified", row)
    ctx.db.commit()
    return row
