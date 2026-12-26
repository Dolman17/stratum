"""Matter lifecycle. Stages are configurable; the gates below are not."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select, text

from .. import models as m
from ..context import Ctx
from ..errors import ApiError, conflict, invalid
from ..events import emit

DEFAULTS: dict[tuple[str, str], list[str]] = {
    ("advisory", "*"): ["question", "research", "advice_draft", "approved", "delivered", "follow_up"],
    ("er_case", "*"): ["referral", "scope", "plan", "evidence", "meetings", "review", "human_decision", "outcome", "follow_up"],
    ("er_case", "settlement"): ["referral", "terms", "calculation", "negotiation", "independent_advice", "legal_review", "approval", "follow_up"],
    ("er_case", "mediation"): ["referral", "agreement_to_mediate", "sessions", "outcome", "follow_up"],
    ("er_case", "tribunal_support"): ["notification", "response", "disclosure", "witness_statements", "hearing", "outcome", "follow_up"],
    ("er_case", "redundancy"): ["business_case", "scope", "consultation", "selection", "alternatives", "human_decision", "outcome", "follow_up"],
    ("er_case", "tupe"): ["scope", "information", "consultation", "transfer", "integration", "follow_up"],
    ("er_case", "absence"): ["referral", "scope", "medical_evidence", "adjustments", "meetings", "human_decision", "outcome", "follow_up"],
    ("er_case", "flexible_working"): ["request", "consultation", "review", "human_decision", "outcome", "appeal"],
    ("assignment", "*"): ["appointment", "conflict_check", "terms", "plan", "evidence", "findings", "report", "approved_handover"],
    ("assignment", "hearing"): ["appointment", "conflict_check", "terms", "preparation", "hearing", "adjournment", "human_decision", "outcome", "approved_handover"],
    ("assignment", "appeal"): ["appointment", "conflict_check", "terms", "preparation", "hearing", "adjournment", "human_decision", "outcome", "approved_handover"],
    ("retained", "*"): ["onboarding", "active", "review"],
}  # fmt: skip
SANCTION_ROLES = {"hearing_chair": "hearing_decision", "appeal_chair": "appeal_decision"}


def stages(db: Any, matter_type: str, subtype: str) -> list[str]:
    rows = {
        r.subtype: r.stages
        for r in db.scalars(select(m.WorkflowDefinition).where(m.WorkflowDefinition.matter_type == matter_type, m.WorkflowDefinition.archived_at.is_(None)))
    }
    for key in (subtype, "*"):
        if rows.get(key):
            return list(rows[key])
        if (matter_type, key) in DEFAULTS:
            return DEFAULTS[(matter_type, key)]
    raise invalid("No workflow is defined for this kind of matter")


def next_reference(db: Any) -> str:
    db.execute(text("SELECT pg_advisory_xact_lock(7202)"))
    prefix = f"STR-{m.now().year}-"
    last = db.scalar(select(func.max(m.Matter.reference)).where(m.Matter.reference.like(prefix + "%")))
    return f"{prefix}{int(last.rsplit('-', 1)[1]) + 1 if last else 1:04d}"


def history(ctx: Ctx, matter: m.Matter, change: str, old: str | None, new: str | None, reason: str | None) -> None:
    ctx.db.add(
        m.MatterStageHistory(client_id=matter.client_id, matter_id=matter.id, change=change, from_value=old, to_value=new, reason=reason, actor_id=ctx.user.id)
    )
    emit(ctx.db, "matter", {"id": str(matter.id), "change": change}, matter.client_id, matter.id)


def assignment_for(db: Any, matter_id: Any) -> m.Assignment | None:
    return db.scalar(select(m.Assignment).where(m.Assignment.matter_id == matter_id))


def move(ctx: Ctx, matter: m.Matter, stage: str, reason: str | None) -> None:
    if matter.status == "closed":
        raise conflict("matter_closed", "Reopen the matter before changing its stage")
    order = stages(ctx.db, matter.type, matter.subtype)
    if stage not in order:
        raise invalid("That stage is not part of this workflow", stage="Unknown stage")
    here, there = order.index(matter.stage) if matter.stage in order else -1, order.index(stage)
    if there != here + 1 and not (reason or "").strip():
        raise invalid("Give a reason for skipping or returning to a stage", reason="Required")
    if matter.type == "assignment":
        _assignment_gates(ctx, matter, order, there)
    if matter.type == "er_case" and "human_decision" in order and there > order.index("human_decision"):
        decided = ctx.db.scalar(select(m.Finding.id).where(m.Finding.matter_id == matter.id, m.Finding.status == "final").limit(1))
        if not decided and not (reason or "").strip():
            raise conflict("decision_missing", "Record the human decision first, or give a reason why none applies")
    history(ctx, matter, "stage", matter.stage, stage, reason)
    matter.stage = stage


def _assignment_gates(ctx: Ctx, matter: m.Matter, order: list[str], there: int) -> None:
    a = assignment_for(ctx.db, matter.id)

    def beyond(stage: str) -> bool:
        return stage in order and there > order.index(stage)

    if beyond("conflict_check") and (a is None or a.conflict_status not in ("clear", "resolved")):
        raise conflict("conflict_check_missing", "Record a clear or resolved conflict check first")
    if beyond("terms") and (a is None or a.terms_approved_at is None):
        raise conflict("terms_not_approved", "Approve the terms of reference first")
    if order[there] == "approved_handover" and (a is None or a.handover_approved_at is None):
        raise conflict("handover_not_approved", "Approve the handover first")


def close(ctx: Ctx, matter: m.Matter, reason: str, acknowledge_open: bool) -> None:
    if matter.status == "closed":
        raise conflict("matter_closed", "This matter is already closed")
    db = ctx.db
    open_items = (
        (db.scalar(select(func.count()).select_from(m.Deadline).where(m.Deadline.matter_id == matter.id, m.Deadline.state == "open", m.Deadline.archived_at.is_(None))) or 0)
        + (db.scalar(select(func.count()).select_from(m.Task).where(m.Task.matter_id == matter.id, m.Task.state.in_(("open", "waiting")), m.Task.archived_at.is_(None))) or 0)
    )
    if open_items and not acknowledge_open:
        raise conflict("open_items", f"{open_items} open tasks or deadlines remain. Finish them, or confirm that you want to close anyway")
    history(ctx, matter, "status", matter.status, "closed", reason)
    matter.status, matter.closed_at = "closed", m.now()


def reopen(ctx: Ctx, matter: m.Matter, reason: str) -> None:
    if matter.status != "closed":
        raise conflict("matter_open", "This matter is not closed")
    history(ctx, matter, "status", "closed", "open", reason)
    matter.status, matter.closed_at = "open", None


def convert(ctx: Ctx, matter: m.Matter, subtype: str, reason: str | None) -> None:
    """Advisory work becomes a case in place, so sources, advice, tasks and history stay attached."""
    if matter.type != "advisory":
        raise conflict("not_advisory", "Only advisory matters can be converted to a case")
    if matter.status == "closed":
        raise conflict("matter_closed", "Reopen the matter first")
    order = stages(ctx.db, "er_case", subtype)
    history(ctx, matter, "convert", f"advisory:{matter.subtype}", f"er_case:{subtype}", reason)
    matter.converted_from, matter.type, matter.subtype, matter.stage = "advisory", "er_case", subtype, order[0]


def check_finding(ctx: Ctx, finding: m.Finding) -> None:
    """Role boundaries: an investigator finds facts; only a chair's workflow records a decision."""
    matter = ctx.get(m.Matter, finding.matter_id)
    a = assignment_for(ctx.db, matter.id)
    if finding.finding_type == "finding":
        if finding.outcome not in ("substantiated", "partially_substantiated", "not_substantiated", "inconclusive"):
            raise invalid("Choose a finding outcome", outcome="Use substantiated, partially_substantiated, not_substantiated or inconclusive")
        if finding.allegation_id is None:
            raise invalid("Link the finding to an allegation", allegation_id="Required")
        return
    if matter.type == "assignment" and (a is None or SANCTION_ROLES.get(a.role) != finding.finding_type):
        raise ApiError(409, "outside_role", "This assignment's role does not include a hearing decision or sanction")
