"""Approved outbound email. One approval sends one exact message at most once."""

from __future__ import annotations

import uuid
from email.message import EmailMessage
from email.utils import format_datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import approvals, storage
from .. import models as m
from ..context import Ctx
from ..crypto import canonical_hash
from ..errors import conflict, invalid
from ..events import emit
from ..integrations import google
from ..integrations.base import AuthExpired, ProviderError, Temporary, Uncertain, require
from ..jobs import Permanent, Retry, enqueue, job
from . import ingestion

ACTION = "email.send"


def google_account(db: Session, draft: m.OutboundDraft) -> m.IntegrationAccount:
    thread = db.get(m.Email, draft.email_id) if draft.email_id else None
    stmt = select(m.IntegrationAccount).where(m.IntegrationAccount.provider == "google", m.IntegrationAccount.status.in_(("connected", "error")), m.IntegrationAccount.archived_at.is_(None))
    if thread and thread.account_id:
        stmt = stmt.where(m.IntegrationAccount.id == thread.account_id)
    # "error" describes the last synchronisation, perhaps of the calendar. An account that may not send mail is only a last resort.
    can_send = m.IntegrationAccount.capabilities["mail_send"].astext == "true"
    account = db.scalar(stmt.order_by(can_send.desc().nulls_last(), m.IntegrationAccount.created_at).limit(1))
    if account is None:
        raise conflict("not_connected", "Connect Google Workspace before sending")
    require(account, "mail_send", "send mail")
    return account


def payload(db: Session, draft: m.OutboundDraft) -> dict[str, Any]:
    files = []
    for vid in draft.attachment_version_ids:
        v = db.get(m.SourceVersion, uuid.UUID(vid))
        if v is None or v.client_id != draft.client_id:
            raise invalid("An attachment is not available for this client", attachment_version_ids="Not available")
        if not ingestion.usable(v):
            raise conflict("quarantined", f"“{v.filename}” has not passed the malware scan")
        files.append({"version_id": vid, "filename": v.filename, "sha256": v.sha256, "size": v.size})
    return {
        "to": draft.recipients, "cc": draft.cc, "subject": draft.subject, "body": draft.body, "attachments": files,
        "from": google_account(db, draft).external_account, "thread": str(draft.email_id) if draft.email_id else None,
    }  # fmt: skip


def request_approval(ctx: Ctx, draft: m.OutboundDraft) -> m.Approval:
    if draft.status not in ("draft", "reviewed", "approved", "failed"):
        raise conflict("draft_locked", f"This email is already {draft.status}")
    if not draft.recipients:
        raise invalid("Add at least one recipient", recipients="Required")
    if not draft.subject.strip() or not draft.body.strip():
        raise invalid("Add a subject and a message", subject="Required", body="Required")
    data = payload(ctx.db, draft)
    row = approvals.request(ctx, ACTION, draft.id, data, data, draft.client_id)
    draft.approval_id, draft.status = row.id, "reviewed"
    return row


def execute(ctx: Ctx, draft: m.OutboundDraft) -> m.Job:
    if draft.status in ("sending", "sent", "uncertain"):
        raise conflict("already_sending", f"This email is already {draft.status}")
    data = payload(ctx.db, draft)
    approvals.consume(ctx.db, draft.approval_id, ACTION, draft.id, data)
    draft.status = "sending"
    draft.message_id_header = f"<{uuid.uuid4().hex}@stratum.{data['from'].split('@')[1]}>"
    ctx.db.add(m.Outbox(topic=ACTION, idempotency_key=f"{ACTION}:{draft.approval_id}", payload={"draft_id": str(draft.id), "payload_hash": canonical_hash(data)}))
    ctx.audit("email.approved_send", draft, details={"recipients": len(draft.recipients) + len(draft.cc), "payload_hash": canonical_hash(data)})
    return enqueue(ctx.db, "email.send", {"draft_id": str(draft.id)}, priority="interactive", client_id=draft.client_id, matter_id=draft.matter_id,
                   idempotency_key=f"send:{draft.approval_id}", max_attempts=6)  # fmt: skip


def build(db: Session, draft: m.OutboundDraft, sender: str) -> bytes:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, ", ".join(draft.recipients), draft.subject
    if draft.cc:
        msg["Cc"] = ", ".join(draft.cc)
    msg["Date"], msg["Message-ID"] = format_datetime(m.now()), draft.message_id_header
    if draft.email_id:
        last = db.scalar(select(m.EmailMessage.rfc_message_id).where(m.EmailMessage.email_id == draft.email_id, m.EmailMessage.rfc_message_id.is_not(None)).order_by(m.EmailMessage.received_at.desc()).limit(1))
        if last:
            msg["In-Reply-To"] = msg["References"] = last
    msg.set_content(draft.body)
    for vid in draft.attachment_version_ids:
        v = db.get(m.SourceVersion, uuid.UUID(vid))
        assert v is not None
        main, _, sub = v.mime.partition("/")
        msg.add_attachment(storage.read(v.pointer, v.size), maintype=main, subtype=sub or "octet-stream", filename=v.filename)
    return msg.as_bytes()


def _sent(db: Session, draft: m.OutboundDraft, box: m.Outbox, external_id: str) -> dict[str, Any]:
    draft.status, draft.external_id, draft.sent_at = "sent", external_id, m.now()
    box.state, box.delivered_at = "delivered", m.now()
    if draft.email_id and (thread := db.get(m.Email, draft.email_id)):
        thread.status = "sent"
    if draft.advice_id and (advice := db.get(m.Advice, draft.advice_id)) and advice.status == "approved":
        advice.status, advice.delivered_at = "delivered", m.now()
    emit(db, "email", {"id": str(draft.id), "status": "sent"}, draft.client_id, draft.matter_id)
    return {"sent": True}


@job("email.send", "interactive")
def deliver(db: Session, row: m.Job) -> dict[str, Any]:
    from ..integrations.sync import api_for

    draft = db.get(m.OutboundDraft, uuid.UUID(row.payload["draft_id"]))
    if draft is None or draft.status == "sent":
        return {"skipped": True}
    box = db.scalar(select(m.Outbox).where(m.Outbox.idempotency_key == f"{ACTION}:{draft.approval_id}").with_for_update())
    if box is None:
        raise Permanent("This email has no approved delivery record")
    data = payload(db, draft)
    if canonical_hash(data) != box.payload["payload_hash"]:
        draft.status = "failed"
        raise Permanent("The email changed after approval")
    api = api_for(db, google_account(db, draft))
    calling = False
    try:
        if box.attempts:  # A previous attempt may have got through. Look before sending again.
            found = google.find_sent(api, draft.message_id_header or "")
            if found:
                return _sent(db, draft, box, found)
            if box.state == "uncertain" and not (row.payload.get("resend_confirmed") and row.attempts == 1):
                draft.status = "uncertain"
                emit(db, "email", {"id": str(draft.id), "status": "uncertain"}, draft.client_id, draft.matter_id)
                return {"uncertain": True}
        raw = build(db, draft, data["from"])
        box.attempts += 1
        box.state = "uncertain"  # Stays so if this process dies during the call.
        db.commit()
        thread = db.get(m.Email, draft.email_id) if draft.email_id else None
        calling = True
        reply = google.send(api, raw, thread.external_thread_id if thread else None)
        return _sent(db, draft, box, reply["id"])
    except Uncertain as exc:
        raise Retry(str(exc), after=60) from exc
    except Temporary as exc:
        if calling:  # Gmail answered and refused, so nothing was sent.
            box.state = "pending"
        if row.attempts >= row.max_attempts:
            draft.status = "uncertain" if box.state == "uncertain" else "failed"
        db.commit()
        raise Retry(str(exc), exc.after) from exc
    except (AuthExpired, ProviderError) as exc:
        box.state, draft.status = "failed", "failed"
        db.commit()
        raise Permanent(str(exc)) from exc


def resolve_uncertain(ctx: Ctx, draft: m.OutboundDraft, resend: bool) -> m.Job:
    """After a person has checked the Sent folder: look again, and resend only if they say it did not arrive."""
    if draft.status != "uncertain":
        raise conflict("not_uncertain", "This email's delivery is not in doubt")
    draft.status = "sending"
    ctx.audit("email.reconcile", draft, details={"resend_confirmed": resend})
    return enqueue(ctx.db, "email.send", {"draft_id": str(draft.id), "resend_confirmed": resend}, priority="interactive", client_id=draft.client_id, matter_id=draft.matter_id)
