from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter
from pydantic import AwareDatetime, BaseModel, EmailStr, Field, TypeAdapter, ValidationError
from sqlalchemy import select

from .. import models as m
from ..context import Context, Ctx
from ..crud import IfMatch, Resource, check_version, read_schema
from ..errors import conflict, invalid
from ..services import intake, sending

router = APIRouter()
EmailOut = read_schema(m.Email, name="EmailDetail")
MessageOut = read_schema(m.EmailMessage)
AttachmentOut = read_schema(m.Attachment)
DraftOut = read_schema(m.OutboundDraft, name="DraftDetail")
MatterOut = read_schema(m.Matter, name="IntakeMatter")
AdviceOut = read_schema(m.Advice, name="IntakeAdvice")
ApprovalOut = read_schema(m.Approval, name="ApprovalDetail")
JobRef = read_schema(m.Job, exclude=("payload", "checkpoint", "result", "idempotency_key"), name="JobRef")


def _manual(ctx: Ctx, x: m.Email) -> None:
    if x.channel == "gmail":
        raise invalid("Email arrives through synchronisation. Choose phone, in person or other", channel="Not allowed")
    if x.client_id:
        x.match_status, x.status = "confirmed", "triaged"


Resource(m.Email, "/intake", create=["client_id", "channel", "subject", "participants", "urgency", "classification"], update=["status", "classification", "urgency"],
         filters=["client_id", "status", "urgency", "match_status", "channel"], search=["subject"], order="last_message_at", before_create=_manual,
         before_update=lambda c, x, ch: ch.update(classification_basis="Set by hand") if "classification" in ch else None).install(router)  # fmt: skip


class ThreadOut(BaseModel):
    email: EmailOut  # type: ignore[valid-type]
    messages: list[MessageOut]  # type: ignore[valid-type]
    attachments: list[AttachmentOut]  # type: ignore[valid-type]
    drafts: list[DraftOut]  # type: ignore[valid-type]
    matters: list[MatterOut]  # type: ignore[valid-type]
    suggested_reply: str | None = None
    suggestion_job_id: uuid.UUID | None = None


@router.get("/intake/{id}/thread", response_model=ThreadOut, tags=["intake"])
def thread(id: uuid.UUID, ctx: Context):
    email = ctx.get(m.Email, id)
    messages = ctx.db.scalars(select(m.EmailMessage).where(m.EmailMessage.email_id == id).order_by(m.EmailMessage.received_at)).all()
    files = ctx.db.scalars(select(m.Attachment).where(m.Attachment.message_id.in_([x.id for x in messages]))).all()
    matters = ctx.all(m.Matter, m.Matter.id.in_(select(m.MatterEmail.matter_id).where(m.MatterEmail.email_id == id)))
    drafts = ctx.all(m.OutboundDraft, m.OutboundDraft.email_id == id, m.OutboundDraft.archived_at.is_(None), order=m.OutboundDraft.created_at)
    ai = ctx.db.scalar(select(m.AiJob).where(m.AiJob.target.contains({"kind": "email", "id": str(id)}), m.AiJob.client_id.is_not_distinct_from(email.client_id)).order_by(m.AiJob.created_at.desc()).limit(1))
    out = ctx.db.scalar(select(m.AiOutput).where(m.AiOutput.ai_job_id == ai.id)) if ai else None
    return {"email": email, "messages": messages, "attachments": files, "drafts": drafts, "matters": matters,
            "suggested_reply": out.content.get("draft") or None if out else None, "suggestion_job_id": ai.id if ai else None}  # fmt: skip


class NoteIn(BaseModel):
    sender: str = Field("", max_length=500)
    body_text: str = Field(min_length=1, max_length=100_000)
    received_at: AwareDatetime | None = None


@router.post("/intake/{id}/notes", response_model=MessageOut, status_code=201, tags=["intake"])
def add_note(id: uuid.UUID, body: NoteIn, ctx: Context):
    """Record what was said in a phone call or conversation."""
    email = ctx.get(m.Email, id, lock=True)
    if email.channel == "gmail":
        raise conflict("read_only", "Email messages cannot be added by hand")
    row = m.EmailMessage(email_id=id, client_id=email.client_id, sender=body.sender, body_text=body.body_text, received_at=body.received_at or m.now())
    ctx.db.add(row)
    email.last_message_at = max(email.last_message_at, row.received_at)
    ctx.db.flush()
    ctx.audit("intake.note", email)
    ctx.db.commit()
    return row


class ClientIn(BaseModel):
    client_id: uuid.UUID | None


@router.post("/intake/{id}/client", response_model=EmailOut, tags=["intake"])
def confirm_client(id: uuid.UUID, body: ClientIn, ctx: Context, if_match: IfMatch = None):
    email = ctx.get(m.Email, id, lock=True)
    check_version(email, if_match)
    intake.assign(ctx, email, body.client_id)
    ctx.audit("intake.client_confirmed", email, details={"client_id": str(body.client_id) if body.client_id else None})
    ctx.db.commit()
    return email


@router.post("/intake/{id}/matters/{matter_id}", status_code=204, tags=["intake"])
def link(id: uuid.UUID, matter_id: uuid.UUID, ctx: Context) -> None:
    email, matter = ctx.get(m.Email, id, lock=True), ctx.get(m.Matter, matter_id)
    intake.link(ctx, email, matter)
    ctx.audit("intake.linked", email, details={"matter_id": str(matter_id)})
    ctx.db.commit()


@router.delete("/intake/{id}/matters/{matter_id}", status_code=204, tags=["intake"])
def unlink(id: uuid.UUID, matter_id: uuid.UUID, ctx: Context) -> None:
    email, matter = ctx.get(m.Email, id, lock=True), ctx.get(m.Matter, matter_id)
    intake.unlink(ctx, email, matter)
    ctx.audit("intake.unlinked", email, details={"matter_id": str(matter_id)})
    ctx.db.commit()


class ConvertIn(BaseModel):
    type: str
    subtype: str = "general"
    title: str = Field(min_length=1, max_length=300)
    summary: str | None = Field(None, max_length=20_000)
    question: str | None = Field(None, max_length=20_000)


class ConvertOut(BaseModel):
    matter: MatterOut  # type: ignore[valid-type]
    advice: AdviceOut | None  # type: ignore[valid-type]


@router.post("/intake/{id}/convert", response_model=ConvertOut, status_code=201, tags=["intake"])
def convert(id: uuid.UUID, body: ConvertIn, ctx: Context):
    if body.type not in m.core.MATTER_TYPES or body.subtype not in m.core.SUBTYPES:  # type: ignore[attr-defined]
        raise invalid("Choose a listed matter type", type="Unknown")
    email = ctx.get(m.Email, id, lock=True)
    matter, advice = intake.convert(ctx, email, body.model_dump(exclude={"question"}), body.question)
    ctx.audit("intake.converted", email, details={"matter_id": str(matter.id)})
    ctx.db.commit()
    return {"matter": matter, "advice": advice}


@router.post("/intake/{id}/triage", status_code=202, tags=["intake"])
def triage(id: uuid.UUID, ctx: Context) -> dict[str, str]:
    """Ask the AI chosen in Settings for a classification, urgency and suggested reply. Nothing is sent or filed."""
    from ..ai import runner

    email = ctx.get(m.Email, id)
    messages = ctx.db.scalars(select(m.EmailMessage).where(m.EmailMessage.email_id == id).order_by(m.EmailMessage.received_at)).all()
    job = runner.create(ctx, client_id=email.client_id, task="intake_triage", mode="hr_adviser", instruction=f"Subject: {email.subject}",
                        inline=[(f"Message from {x.sender or 'unknown'}", x.body_text) for x in messages[-10:] if x.body_text.strip()], target={"kind": "email", "id": str(id)})  # fmt: skip
    ctx.db.commit()
    return {"ai_job_id": str(job.id)}


# --- Outbound drafts --------------------------------------------------------------------------------------------
_address = TypeAdapter(EmailStr)


def _addresses(values: list[str], field: str) -> list[str]:
    out = []
    for v in values:
        try:
            out.append(_address.validate_python(v.strip()).lower())
        except ValidationError as exc:
            raise invalid(f"“{v[:80]}” is not an email address", **{field: "Not an email address"}) from exc
    return list(dict.fromkeys(out))


def _check_draft(ctx: Ctx, x: m.OutboundDraft, changes: dict[str, Any] | None = None) -> None:
    values: dict[str, Any] = changes if changes is not None else {"recipients": x.recipients, "cc": x.cc, "subject": x.subject, "attachment_version_ids": x.attachment_version_ids}
    fixed = {f: _addresses(values[f], f) for f in ("recipients", "cc") if values.get(f)}
    if values.get("subject") and ("\n" in values["subject"] or "\r" in values["subject"]):
        raise invalid("The subject must be one line", subject="One line only")
    for vid in values.get("attachment_version_ids") or []:
        version = ctx.get(m.SourceVersion, vid)
        if version.client_id != x.client_id:
            raise invalid("An attachment belongs to a different client", attachment_version_ids="Different client")
        ctx.check_source_for_matter(version, x.matter_id, "attachment_version_ids")
    if changes is None:
        for k, v in fixed.items():
            setattr(x, k, v)
        if x.email_id and (email := ctx.get(m.Email, x.email_id)).status in ("new", "triaged", "linked"):
            if email.client_id is None:
                raise conflict("client_required", "Confirm which client this thread belongs to first")
            email.status = "draft"
        return
    if x.status in ("sending", "sent", "uncertain") and changes:
        raise conflict("draft_locked", f"This email is already {x.status}")
    changes.update(fixed)
    if changes:  # Any edit ends an approval: it covered the earlier text only.
        changes.update(status="draft", approval_id=None)


def _remove_draft(ctx: Ctx, x: m.OutboundDraft) -> None:
    if x.email_id:
        intake.settle(ctx, ctx.get(m.Email, x.email_id, lock=True), without=x)


DRAFT = ["recipients", "cc", "subject", "body", "attachment_version_ids"]
Resource(m.OutboundDraft, "/drafts", create=["client_id", "matter_id", "email_id", "advice_id", "ai_generated", *DRAFT], update=DRAFT, filters=["client_id", "matter_id", "email_id", "status"],
         search=["subject"], before_create=_check_draft, before_update=_check_draft, before_archive=_remove_draft).install(router)  # fmt: skip


@router.post("/drafts/{id}/request-approval", response_model=ApprovalOut, status_code=201, tags=["drafts"])
def request_approval(id: uuid.UUID, ctx: Context, if_match: IfMatch = None):
    draft = ctx.get(m.OutboundDraft, id, lock=True)
    check_version(draft, if_match)
    row = sending.request_approval(ctx, draft)
    ctx.db.commit()
    return row


class ResolveIn(BaseModel):
    resend: bool = Field(description="True only if you checked the Sent folder and the email is not there")


@router.post("/drafts/{id}/resolve", response_model=JobRef, status_code=202, tags=["drafts"])
def resolve(id: uuid.UUID, body: ResolveIn, ctx: Context):
    ctx.require_owner()
    draft = ctx.get(m.OutboundDraft, id, lock=True)
    job = sending.resolve_uncertain(ctx, draft, body.resend)
    ctx.db.commit()
    return job
