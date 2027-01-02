from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from .. import models as m
from ..context import Ctx
from ..errors import conflict
from . import ingestion, workflow

TO_ASSESS = ("new", "triaged")  # Nobody has decided yet what happens with the thread: a matter, a reply, or nothing more.


def settle(ctx: Ctx, email: m.Email, without: m.OutboundDraft | None = None) -> None:
    """Put a thread back among those to assess when the matter or reply that settled it is gone."""
    if email.status not in ("linked", "draft"):
        return
    ctx.db.flush()
    D = m.OutboundDraft
    drafts = select(D.id).where(D.email_id == email.id, D.archived_at.is_(None), D.status != "sent")
    if without:
        drafts = drafts.where(D.id != without.id)
    if ctx.db.scalar(select(m.MatterEmail.id).where(m.MatterEmail.email_id == email.id).limit(1)):
        email.status = "linked"
    elif ctx.db.scalar(drafts.limit(1)):
        email.status = "draft"
    else:
        email.status = "triaged"


def sources_of(ctx: Ctx, email: m.Email) -> list[m.Source]:
    V, M, A = m.SourceVersion, m.EmailMessage, m.Attachment
    messages = select(M.id).where(M.email_id == email.id)
    ids = select(V.source_id).where(V.id.in_(select(M.source_version_id).where(M.email_id == email.id)) | V.id.in_(select(A.source_version_id).where(A.message_id.in_(messages))))
    return list(ctx.db.scalars(select(m.Source).where(m.Source.id.in_(ids))))


def assign(ctx: Ctx, email: m.Email, client_id: uuid.UUID | None) -> None:
    """File a thread under a client, or return it to unfiled. All of its messages and files move together."""
    db = ctx.db
    if client_id:
        ctx.full_client(client_id)
    if email.client_id == client_id:
        email.match_status = "confirmed" if client_id else "unmatched"
        return
    if db.scalar(select(m.MatterEmail.id).where(m.MatterEmail.email_id == email.id).limit(1)):
        raise conflict("thread_in_use", "Unlink this thread from its matters before changing the client")
    if db.scalar(select(m.OutboundDraft.id).where(m.OutboundDraft.email_id == email.id, m.OutboundDraft.archived_at.is_(None)).limit(1)):
        raise conflict("thread_in_use", "This thread has a draft reply, so its client cannot change")
    for source in sources_of(ctx, email):
        if source.client_id and client_id and source.client_id != client_id:
            ingestion.assign_client(db, source, None)
        ingestion.assign_client(db, source, client_id)
    messages = list(db.scalars(select(m.EmailMessage).where(m.EmailMessage.email_id == email.id)))
    for a in db.scalars(select(m.Attachment).where(m.Attachment.message_id.in_([x.id for x in messages]))):
        a.client_id = client_id
    for x in messages:
        x.client_id = client_id
    email.client_id, email.match_status = client_id, "confirmed" if client_id else "unmatched"
    if email.status == "new" and client_id:
        email.status = "triaged"
    db.flush()


def link(ctx: Ctx, email: m.Email, matter: m.Matter) -> None:
    if email.client_id is None:
        assign(ctx, email, matter.client_id)
    if email.client_id != matter.client_id:
        raise conflict("different_client", "That matter belongs to a different client")
    if not ctx.db.scalar(select(m.MatterEmail.id).where(m.MatterEmail.email_id == email.id, m.MatterEmail.matter_id == matter.id)):
        ctx.db.add(m.MatterEmail(client_id=matter.client_id, matter_id=matter.id, email_id=email.id))
    for source in sources_of(ctx, email):
        ingestion.link_matter(ctx.db, source, matter)
    if email.status in ("new", "triaged"):
        email.status = "linked"
    ctx.db.flush()


def unlink(ctx: Ctx, email: m.Email, matter: m.Matter) -> None:
    ids = [s.id for s in sources_of(ctx, email)]
    used = ctx.db.scalar(select(m.EvidenceLink.id).join(m.SourceVersion, m.SourceVersion.id == m.EvidenceLink.source_version_id).where(m.SourceVersion.source_id.in_(ids), m.EvidenceLink.matter_id == matter.id, m.EvidenceLink.archived_at.is_(None)).limit(1))
    if used:
        raise conflict("source_in_use", "This thread is cited as evidence in the matter. Remove those links first")
    for row in ctx.db.scalars(select(m.MatterEmail).where(m.MatterEmail.email_id == email.id, m.MatterEmail.matter_id == matter.id)):
        ctx.db.delete(row)
    for link_row in ctx.db.scalars(select(m.MatterSource).where(m.MatterSource.matter_id == matter.id, m.MatterSource.source_id.in_(ids))):
        ctx.db.delete(link_row)
    settle(ctx, email)
    ctx.db.flush()


def convert(ctx: Ctx, email: m.Email, values: dict[str, Any], question: str | None) -> tuple[m.Matter, m.Advice | None]:
    """Open a matter from a thread. The thread, its files and the first question carry over."""
    client_id = values.pop("client_id", None) or email.client_id
    if client_id is None:
        raise conflict("client_required", "Confirm which client this is from first")
    ctx.full_client(client_id)
    matter = m.Matter(client_id=client_id, reference=workflow.next_reference(ctx.db), stage=workflow.stages(ctx.db, values["type"], values["subtype"])[0], owner_id=ctx.user.id, **values)
    ctx.db.add(matter)
    ctx.db.flush()
    workflow.history(ctx, matter, "stage", None, matter.stage, "Opened from intake")
    if matter.type == "assignment":
        role = {"hearing": "hearing_chair", "appeal": "appeal_chair", "mediation": "mediator"}.get(matter.subtype, "investigator")
        ctx.db.add(m.Assignment(client_id=client_id, matter_id=matter.id, role=role))
    link(ctx, email, matter)
    advice = None
    if question:
        advice = m.Advice(client_id=client_id, matter_id=matter.id, question=question, jurisdiction=matter.jurisdiction)
        ctx.db.add(advice)
        ctx.db.flush()
    return matter, advice
