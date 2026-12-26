from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import func, select, text

from .. import models as m
from ..context import Context, Ctx, Owner
from ..crud import IfMatch, Resource, check_version, read_schema
from ..errors import conflict, invalid
from ..services import workflow

router = APIRouter()
MatterOut = read_schema(m.Matter, name="MatterDetail")
HistoryOut = read_schema(m.MatterStageHistory)
ChronologyOut = read_schema(m.ChronologyEvent)
AssignmentOut = read_schema(m.Assignment, name="AssignmentDetail")
TaskOut = read_schema(m.Task, name="TaskDetail")


def _new_matter(ctx: Ctx, x: m.Matter) -> None:
    ctx.full_client(x.client_id)
    x.reference = workflow.next_reference(ctx.db)
    x.stage = workflow.stages(ctx.db, x.type, x.subtype or "general")[0]
    x.owner_id = x.owner_id or ctx.user.id


def _matter_created(ctx: Ctx, x: m.Matter) -> None:
    workflow.history(ctx, x, "stage", None, x.stage, None)
    if x.type == "assignment":
        role = {"hearing": "hearing_chair", "appeal": "appeal_chair", "mediation": "mediator"}.get(x.subtype, "investigator")
        ctx.db.add(m.Assignment(client_id=x.client_id, matter_id=x.id, role=role))


Resource(
    m.Matter, "/matters",
    create=["client_id", "type", "subtype", "title", "summary", "role", "jurisdiction", "owner_id", "next_action", "next_action_due"],
    update=["title", "summary", "role", "jurisdiction", "owner_id", "next_action", "next_action_due", "handover_notes"],
    filters=["client_id", "type", "subtype", "status", "stage"], search=["title", "reference", "summary"],
    before_create=_new_matter, after_create=_matter_created,
).install(router)  # fmt: skip


class StageIn(BaseModel):
    stage: str = Field(max_length=60)
    reason: str | None = Field(None, max_length=2000)


class ReasonIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


class CloseIn(ReasonIn):
    acknowledge_open: bool = False


class ConvertIn(BaseModel):
    subtype: str = Field(max_length=40)
    reason: str | None = Field(None, max_length=2000)


class HandoverIn(BaseModel):
    owner_id: uuid.UUID | None = None
    notes: str = Field(min_length=3, max_length=20000)


class StagesOut(BaseModel):
    stages: list[str]
    current: str
    history: list[HistoryOut]  # type: ignore[valid-type]


def _locked(ctx: Ctx, id: uuid.UUID, if_match: str | None) -> m.Matter:
    matter = ctx.get(m.Matter, id, lock=True)
    check_version(matter, if_match)
    return matter


@router.get("/matters/{id}/stages", response_model=StagesOut, tags=["matters"])
def matter_stages(id: uuid.UUID, ctx: Context):
    matter = ctx.get(m.Matter, id)
    rows = ctx.all(m.MatterStageHistory, m.MatterStageHistory.matter_id == id, order=m.MatterStageHistory.created_at)
    return {"stages": workflow.stages(ctx.db, matter.type, matter.subtype), "current": matter.stage, "history": rows}


@router.post("/matters/{id}/stage", response_model=MatterOut, tags=["matters"])
def set_stage(id: uuid.UUID, body: StageIn, ctx: Context, if_match: IfMatch = None):
    matter = _locked(ctx, id, if_match)
    workflow.move(ctx, matter, body.stage, body.reason)
    ctx.audit("matter.stage", matter, details={"to": body.stage})
    ctx.db.commit()
    return matter


@router.post("/matters/{id}/close", response_model=MatterOut, tags=["matters"])
def close_matter(id: uuid.UUID, body: CloseIn, ctx: Context, if_match: IfMatch = None):
    matter = _locked(ctx, id, if_match)
    workflow.close(ctx, matter, body.reason, body.acknowledge_open)
    ctx.audit("matter.closed", matter)
    ctx.db.commit()
    return matter


@router.post("/matters/{id}/reopen", response_model=MatterOut, tags=["matters"])
def reopen_matter(id: uuid.UUID, body: ReasonIn, ctx: Context, if_match: IfMatch = None):
    matter = _locked(ctx, id, if_match)
    workflow.reopen(ctx, matter, body.reason)
    ctx.audit("matter.reopened", matter)
    ctx.db.commit()
    return matter


@router.post("/matters/{id}/convert", response_model=MatterOut, tags=["matters"])
def convert_matter(id: uuid.UUID, body: ConvertIn, ctx: Context, if_match: IfMatch = None):
    if body.subtype not in m.core.SUBTYPES:  # type: ignore[attr-defined]
        raise invalid("Choose a case type", subtype="Unknown")
    matter = _locked(ctx, id, if_match)
    workflow.convert(ctx, matter, body.subtype, body.reason)
    ctx.audit("matter.converted", matter, details={"to": body.subtype})
    ctx.db.commit()
    return matter


@router.post("/matters/{id}/handover", response_model=MatterOut, tags=["matters"])
def handover(id: uuid.UUID, body: HandoverIn, ctx: Context, if_match: IfMatch = None):
    matter = _locked(ctx, id, if_match)
    if body.owner_id:
        ctx.get(m.User, body.owner_id)
    workflow.history(ctx, matter, "handover", str(matter.owner_id), str(body.owner_id or matter.owner_id), body.notes[:500])
    matter.owner_id, matter.handover_notes = body.owner_id or matter.owner_id, body.notes
    ctx.audit("matter.handover", matter)
    ctx.db.commit()
    return matter


# --- Workflow configuration ------------------------------------------------------------------------------------
def _check_workflow(ctx: Ctx, x: m.WorkflowDefinition, changes: dict[str, Any] | None = None) -> None:
    ctx.require_owner()
    items = (changes or {}).get("stages", x.stages) or []
    if len(items) < 2 or len(set(items)) != len(items) or not all(isinstance(s, str) and 0 < len(s) <= 60 for s in items):
        raise invalid("A workflow needs at least two different stage names", stages="Invalid")
    if x.matter_type == "assignment" and not {"conflict_check", "terms"} <= set(items):
        raise invalid("Assignment workflows must keep conflict_check and terms", stages="Missing a required stage")


Resource(m.WorkflowDefinition, "/workflows", create=["matter_type", "subtype", "stages"], update=["stages"], filters=["matter_type"],
         before_create=lambda c, x: _check_workflow(c, x), before_update=_check_workflow).install(router)  # fmt: skip
Resource(m.Participant, "/participants", create=["matter_id", "contact_id", "name", "pseudonym", "role", "adjustments", "notes"],
         update=["contact_id", "name", "pseudonym", "role", "adjustments", "notes"], filters=["matter_id", "client_id", "role"], search=["name"],
         order="created_at", descending=False).install(router)  # fmt: skip


# --- Assignments ------------------------------------------------------------------------------------------------
def _assignment_update(ctx: Ctx, x: m.Assignment, changes: dict[str, Any]) -> None:
    if x.terms_approved_at and {"terms_of_reference", "in_scope", "out_of_scope", "role"} & set(changes):
        x.terms_approved_at = None  # Changed terms need approval again.
    if "handover" in changes:
        x.handover_approved_at = None
    status = changes.get("conflict_status")
    if status:
        if status in ("declared", "resolved") and not (changes.get("conflict_details") or x.conflict_details):
            raise invalid("Describe the conflict and how it was handled", conflict_details="Required")
        x.conflict_checked_at = m.now()


Resource(m.Assignment, "/assignments", create=[], creatable=False,
         update=["role", "appointed_by", "terms_of_reference", "in_scope", "out_of_scope", "conflict_status", "conflict_details", "plan", "script", "deliverables", "handover", "due_at"],
         filters=["matter_id", "client_id", "role"], before_update=_assignment_update).install(router)  # fmt: skip


@router.post("/assignments/{id}/approve-terms", response_model=AssignmentOut, tags=["assignments"])
def approve_terms(id: uuid.UUID, ctx: Owner, if_match: IfMatch = None):
    a = ctx.get(m.Assignment, id, lock=True)
    check_version(a, if_match)
    if not (a.terms_of_reference and a.in_scope):
        raise invalid("Complete the terms of reference and scope first", terms_of_reference="Required", in_scope="Required")
    a.terms_approved_at = m.now()
    ctx.audit("assignment.terms_approved", a)
    ctx.db.commit()
    return a


@router.post("/assignments/{id}/approve-handover", response_model=AssignmentOut, tags=["assignments"])
def approve_handover(id: uuid.UUID, ctx: Owner, if_match: IfMatch = None):
    a = ctx.get(m.Assignment, id, lock=True)
    check_version(a, if_match)
    if not a.handover:
        raise invalid("Write the handover first", handover="Required")
    a.handover_approved_at = m.now()
    ctx.audit("assignment.handover_approved", a)
    ctx.db.commit()
    return a


# --- Allegations -----------------------------------------------------------------------------------------------
def _number_allegation(ctx: Ctx, x: m.Allegation) -> None:
    ctx.get(m.Matter, x.matter_id)
    ctx.db.execute(text("SELECT pg_advisory_xact_lock(7203)"))
    x.number = (ctx.db.scalar(select(func.max(m.Allegation.number)).where(m.Allegation.matter_id == x.matter_id)) or 0) + 1


Resource(m.Allegation, "/allegations", create=["matter_id", "text", "policy_reference"], update=["text", "policy_reference", "status"],
         filters=["matter_id", "client_id", "status"], order="number", descending=False, before_create=_number_allegation).install(router)  # fmt: skip


# --- Tasks, deadlines, commitments ------------------------------------------------------------------------------
def _task_rules(ctx: Ctx, x: m.Task, changes: dict[str, Any]) -> None:
    state = changes.get("state")
    if state == "waiting" and not (changes.get("waiting_for") or x.waiting_for):
        raise invalid("Say who or what you are waiting for", waiting_for="Required")
    if state == "done":
        blocker = ctx.db.get(m.Task, x.depends_on_id) if x.depends_on_id else None
        if blocker and blocker.state not in ("done", "cancelled"):
            raise conflict("dependency_open", "Finish the task this one depends on first")
        x.completed_at = m.now()
    elif state:
        x.completed_at = None
    dep = changes.get("depends_on_id")
    seen = {x.id}
    while dep:
        if dep in seen:
            raise invalid("Tasks cannot depend on each other in a loop", depends_on_id="Creates a loop")
        seen.add(dep)
        parent = ctx.db.get(m.Task, dep)
        dep = parent.depends_on_id if parent else None


def _new_task(ctx: Ctx, x: m.Task) -> None:
    x.owner_id = x.owner_id or ctx.user.id
    if x.state == "waiting" and not x.waiting_for:
        raise invalid("Say who or what you are waiting for", waiting_for="Required")


TASK = ["title", "details", "owner_id", "due_at", "reminder_at", "priority", "state", "waiting_for", "depends_on_id", "basis"]
Resource(m.Task, "/tasks", create=["client_id", "matter_id", *TASK], update=TASK, filters=["client_id", "matter_id", "state", "priority", "owner_id"],
         search=["title", "details"], before_create=_new_task, before_update=_task_rules).install(router)  # fmt: skip


def _new_deadline(ctx: Ctx, x: m.Deadline) -> None:
    if x.basis == "statutory" and not x.jurisdiction:
        raise invalid("Choose the jurisdiction for a statutory deadline", jurisdiction="Required")


def _deadline_rules(ctx: Ctx, x: m.Deadline, changes: dict[str, Any]) -> None:
    if {"due_at", "basis", "source", "jurisdiction"} & set(changes):
        if x.verified_at and not changes.get("override_reason"):
            raise invalid("Say why a verified deadline is changing", override_reason="Required")
        x.verified_at = x.verified_by = None
    if "state" in changes:
        x.completed_at = m.now() if changes["state"] == "met" else None


DEADLINE = ["title", "due_at", "reminder_at", "basis", "jurisdiction", "source", "source_url", "override_reason"]
Resource(m.Deadline, "/deadlines", create=["matter_id", *DEADLINE], update=[*DEADLINE, "state"], filters=["client_id", "matter_id", "state", "basis"],
         order="due_at", descending=False, before_create=_new_deadline, before_update=_deadline_rules).install(router)  # fmt: skip
DeadlineOut = read_schema(m.Deadline, name="DeadlineDetail")


@router.post("/deadlines/{id}/verify", response_model=DeadlineOut, tags=["deadlines"])
def verify_deadline(id: uuid.UUID, ctx: Context, if_match: IfMatch = None):
    row = ctx.get(m.Deadline, id, lock=True)
    check_version(row, if_match)
    row.verified_at, row.verified_by = m.now(), ctx.user.id
    ctx.audit("deadline.verified", row)
    ctx.db.commit()
    return row


def _commitment_rules(ctx: Ctx, x: m.Commitment, changes: dict[str, Any]) -> None:
    if "state" in changes:
        x.completed_at = m.now() if changes["state"] == "done" else None


Resource(m.Commitment, "/commitments", create=["client_id", "matter_id", "direction", "text", "source", "due_at"],
         update=["direction", "text", "source", "due_at", "state"], filters=["client_id", "matter_id", "direction", "state"],
         before_update=_commitment_rules).install(router)  # fmt: skip


# --- Chronology: append-only with versioned correction ----------------------------------------------------------
Precision = Literal["exact", "day", "approximate"]
EventType = Literal["event", "email", "meeting", "document", "call", "decision", "allegation", "note"]


class ChronologyIn(BaseModel):
    matter_id: uuid.UUID
    occurred_at: AwareDatetime
    precision: Precision = "exact"
    event_type: EventType = "event"
    text: str = Field(min_length=1, max_length=20000)
    source_version_id: uuid.UUID | None = None
    locator: dict[str, Any] = {}


class CorrectionIn(BaseModel):
    occurred_at: AwareDatetime | None = None
    precision: Precision | None = None
    event_type: EventType | None = None
    text: str | None = Field(None, min_length=1, max_length=20000)
    source_version_id: uuid.UUID | None = None
    locator: dict[str, Any] | None = None
    reason: str = Field(min_length=3, max_length=2000)


class ChronologyItem(ChronologyOut):  # type: ignore[valid-type,misc]
    superseded: bool = False


@router.get("/chronology", response_model=list[ChronologyItem], tags=["chronology"])
def chronology(matter_id: uuid.UUID, ctx: Context, history: bool = False, before: datetime | None = None):
    ctx.get(m.Matter, matter_id)
    E = m.ChronologyEvent
    old = set(ctx.db.scalars(select(E.supersedes_id).where(E.matter_id == matter_id, E.supersedes_id.is_not(None))))
    where = [E.matter_id == matter_id] + ([E.occurred_at < before] if before else [])
    out = []
    for row in ctx.all(E, *where, order=E.occurred_at, limit=5000):
        if history or row.id not in old:
            item = ChronologyItem.model_validate(row)
            item.superseded = row.id in old  # type: ignore[attr-defined]
            out.append(item)
    return out


def _chronology_values(values: dict[str, Any]) -> None:
    for key, allowed in (("precision", m.ChronologyEvent.precision), ("event_type", m.ChronologyEvent.event_type)):
        if values.get(key) is not None and values[key] not in allowed.type.enums:  # type: ignore[attr-defined]
            raise invalid("Choose one of the listed values", **{key: "Not a listed value"})


@router.post("/chronology", response_model=ChronologyOut, status_code=201, tags=["chronology"])
def add_event(body: ChronologyIn, ctx: Context):
    _chronology_values(body.model_dump())
    row = m.ChronologyEvent(**body.model_dump(), author_id=ctx.user.id)
    ctx.check_refs(row)
    ctx.db.add(row)
    ctx.db.flush()
    ctx.audit("chronology.created", row)
    ctx.db.commit()
    return row


@router.post("/chronology/{id}/correct", response_model=ChronologyOut, status_code=201, tags=["chronology"])
def correct_event(id: uuid.UUID, body: CorrectionIn, ctx: Context):
    old = ctx.get(m.ChronologyEvent, id, lock=True)
    if ctx.db.scalar(select(m.ChronologyEvent.id).where(m.ChronologyEvent.supersedes_id == id)):
        raise conflict("already_corrected", "This entry was already corrected. Correct the latest version")
    changes = body.model_dump(exclude_none=True, exclude={"reason"})
    _chronology_values(changes)
    keep = ("occurred_at", "precision", "event_type", "text", "source_version_id", "locator")
    row = m.ChronologyEvent(
        client_id=old.client_id, matter_id=old.matter_id, supersedes_id=old.id, correction_reason=body.reason, author_id=ctx.user.id,
        **{k: changes.get(k, getattr(old, k)) for k in keep},
    )  # fmt: skip
    ctx.check_refs(row)
    ctx.db.add(row)
    ctx.db.flush()
    ctx.audit("chronology.corrected", row, details={"supersedes": str(old.id)})
    ctx.db.commit()
    return row


class VerificationIn(BaseModel):
    verification: str


@router.post("/chronology/{id}/verification", response_model=ChronologyOut, tags=["chronology"])
def verify_event(id: uuid.UUID, body: VerificationIn, ctx: Context):
    row = ctx.get(m.ChronologyEvent, id, lock=True)
    if body.verification not in m.ChronologyEvent.verification.type.enums:  # type: ignore[attr-defined]
        raise invalid("Choose a verification state", verification="Not a listed value")
    row.verification = body.verification
    ctx.audit("chronology.verification", row, details={"to": body.verification})
    ctx.db.commit()
    return row


Resource(m.MeetingQuestion, "/questions", create=["matter_id", "client_id", "meeting_id", "allegation_id", "participant_id", "position", "text"],
         update=["position", "text", "allegation_id", "participant_id", "meeting_id", "covered", "covered_at_ms", "response"],
         filters=["matter_id", "meeting_id", "client_id", "allegation_id"], order="position", descending=False).install(router)  # fmt: skip
