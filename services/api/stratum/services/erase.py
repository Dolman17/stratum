"""Permanent removal of a closed matter, or of one archived record, with everything that belongs to it.

What to remove is worked out from the database's own links, so a table added later is included without a change here.
Four kinds of row need care and are handled by name: files and email threads may belong to other matters too, hours
worked are business records, and AI spending counts towards the monthly limit.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Text, cast, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from .. import approvals, storage
from .. import models as m
from ..context import Ctx
from ..crypto import canonical_hash
from ..errors import conflict, invalid
from ..jobs import set_purge_mode

ACTION = "record.erase"
ERASED = "[Permanently removed]"
KINDS: dict[str, Any] = {
    "matters": m.Matter, "meetings": m.Meeting, "documents": m.Document, "tasks": m.Task, "deadlines": m.Deadline, "commitments": m.Commitment, "contacts": m.Contact,
    "participants": m.Participant, "allegations": m.Allegation, "findings": m.Finding, "evidence-links": m.EvidenceLink, "evidence-gaps": m.EvidenceGap, "questions": m.MeetingQuestion,
    "advice": m.Advice, "intake": m.Email, "drafts": m.OutboundDraft, "notes": m.KnowledgeNote, "research": m.ResearchSession, "captures": m.Capture, "time/entries": m.TimeEntry,
}  # fmt: skip
LABELS = {
    "matters": "Matter", "meetings": "Meetings", "documents": "Documents", "document_versions": "Document versions", "document_exports": "Exported files", "tasks": "Tasks", "deadlines": "Deadlines",
    "commitments": "Commitments", "contacts": "Contacts", "participants": "People in the matter", "allegations": "Allegations", "findings": "Findings", "evidence_links": "Evidence links",
    "evidence_gaps": "Evidence gaps", "meeting_questions": "Meeting questions", "advice": "Advice", "outbound_drafts": "Email drafts and sent replies", "knowledge_notes": "Notes",
    "research_sessions": "Research", "captures": "Quick notes", "time_entries": "Time entries", "timers": "Timers", "chronology_events": "Chronology entries", "recordings": "Recordings",
    "transcript_versions": "Transcripts", "settlements": "Settlements", "negotiation_entries": "Negotiation entries", "bundles": "Bundles", "calendar_events": "Calendar entries",
    "assignments": "Assignment details", "client_access": "Access given to other people", "legal_holds": "Ended legal holds", "emails": "Logged calls and messages",
    "folder_links": "Linked folders", "folder_items": "Files of linked folders", "case_documents": "Document register", "case_suggestions": "Suggestions from documents", "citations": "References to documents",
    "hearing_plans": "Hearings", "script_versions": "Hearing scripts", "hearing_record_versions": "Hearing records", "chair_reviews": "Private reviews by the chair",
}  # fmt: skip
T = m.Base.metadata.tables
# Rows with a matter that are not simply deleted with it.
CAREFUL = {"sources", "emails", "time_entries", "ai_jobs", "jobs", "events"}
# A link that may be empty, where the row still belongs to what it points at.
BELONGS = {("meeting_questions", "meeting_id"), ("outbound_drafts", "email_id"), ("outbound_drafts", "advice_id")}
# The rows that carry a file of their own, as opposed to rows that only cite one.
CARRIERS = [
    ("recordings", "source_version_id"), ("recordings", "normalised_version_id"), ("transcript_versions", "source_version_id"), ("captures", "audio_version_id"), ("bundles", "output_version_id"),
    ("email_messages", "source_version_id"), ("attachments", "source_version_id"), ("documents", "imported_version_id"),
]  # fmt: skip
NOT_USE = {"source_chunks", "ai_context_items", "source_versions", "source_layouts", "document_analyses", "folder_items", "case_documents", "transcript_intakes", "citations"}
UUIDS = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
BACKUPS = "Copies stay in earlier backups until those are replaced: 14 nightly and 3 for a computer on the server, and as many as you keep on your computer."


@dataclass
class Plan:
    kind: str
    root: Any
    rows: dict[str, set[uuid.UUID]] = field(default_factory=lambda: defaultdict(set))
    detach: dict[tuple[str, str], set[uuid.UUID]] = field(default_factory=lambda: defaultdict(set))
    sources: set[uuid.UUID] = field(default_factory=set)
    threads: set[uuid.UUID] = field(default_factory=set)  # Synchronised email: emptied, so that it is not fetched again.
    hours: set[uuid.UUID] = field(default_factory=set)
    ai: set[uuid.UUID] = field(default_factory=set)
    kept_sources: dict[uuid.UUID, str] = field(default_factory=dict)
    moved: dict[tuple[str, uuid.UUID], uuid.UUID | None] = field(default_factory=dict)  # Kept, but filed under another matter now.
    files: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)

    @property
    def matter_id(self) -> uuid.UUID | None:
        return self.root.id if self.kind == "matters" else None

    def ids(self) -> set[uuid.UUID]:
        return set().union(*self.rows.values(), self.sources, self.threads, self.ai)

    def payload(self) -> dict[str, Any]:
        lists = {"files": self.sources, "threads": self.threads, "hours": self.hours, "ai": self.ai}
        return {"kind": self.kind, "id": str(self.root.id), "rows": {k: sorted(map(str, v)) for k, v in sorted(self.rows.items()) if v}, **{k: sorted(map(str, v)) for k, v in lists.items()}}

    def digest(self) -> str:
        return canonical_hash(self.payload())

    def counts(self) -> dict[str, int]:
        out = {LABELS[k]: len(v) for k, v in self.rows.items() if v and k in LABELS and k != "matters"}
        if self.threads:
            out["Email threads"] = len(self.threads)
        if self.ai:
            out["AI requests"] = len(self.ai)
        rest = sum(len(v) for k, v in self.rows.items() if k not in LABELS)
        return dict(sorted(out.items())) | ({"Supporting details": rest} if rest else {})


def _name(row: Any) -> str:
    if isinstance(row, m.Matter):
        return f"{row.reference} {row.title}"
    for f in ("title", "name", "subject", "question", "text", "description", "quote", "body", "outcome"):
        if value := getattr(row, f, None):
            return str(value)[:200]
    return "This record"


def plan(db: Session, kind: str, root: Any) -> Plan:
    p = Plan(kind, root)
    _collect(db, p, root)
    _files(db, p)
    if p.sources:
        # A general AI answer that was based on a removed file goes with it.
        versions = select(m.SourceVersion.id).where(m.SourceVersion.source_id.in_(p.sources))
        used = select(m.AiContextItem.ai_job_id).where(m.AiContextItem.source_version_id.in_(versions))
        _ai(db, p, m.AiJob.id.in_(used), m.AiJob.matter_id.is_(None))
    targets = [str(x) for x in p.ids()]
    _ai(db, p, m.AiJob.target["id"].astext.in_(targets))
    return p


def _ai(db: Session, p: Plan, *where: Any) -> None:
    found = set(db.scalars(select(m.AiJob.id).where(*where))) - p.ai
    p.ai |= found
    for model in (m.AiOutput, m.AiContextItem):
        p.rows[model.__tablename__] |= set(db.scalars(select(model.id).where(model.ai_job_id.in_(found))))


def _collect(db: Session, p: Plan, root: Any) -> None:
    queue: list[tuple[str, set[uuid.UUID]]] = []

    def add(table: str, ids: set[uuid.UUID]) -> None:
        new = ids - p.rows[table]
        if new:
            p.rows[table] |= new
            queue.append((table, new))

    def thread(ids: set[uuid.UUID]) -> None:
        synced = set(db.scalars(select(m.Email.id).where(m.Email.id.in_(ids), m.Email.external_thread_id.is_not(None))))
        add("emails", ids - synced)
        if synced - p.threads:
            p.threads |= synced
            queue.append(("emails", synced))

    if p.kind == "intake":
        thread({root.id})
    else:
        add(root.__tablename__, {root.id})
    if mid := p.matter_id:
        for t in T.values():
            if "matter_id" in t.c and t.name not in CAREFUL:
                add(t.name, set(db.scalars(select(t.c.id).where(t.c.matter_id == mid))))
        _ai(db, p, m.AiJob.matter_id == mid)
        time = db.execute(select(m.TimeEntry.id, m.TimeEntry.status).where(m.TimeEntry.matter_id == mid)).all()
        p.hours = {i for i, status in time if status == "approved"}
        add("time_entries", {i for i, status in time if status != "approved"})
        linked = select(m.MatterEmail.email_id).where(m.MatterEmail.matter_id == mid)
        mine = set()
        for e in db.scalars(select(m.Email).where(or_(m.Email.matter_id == mid, m.Email.id.in_(linked)))):
            other = db.scalar(select(m.MatterEmail.matter_id).where(m.MatterEmail.email_id == e.id, m.MatterEmail.matter_id != mid).limit(1)) or (e.matter_id if e.matter_id != mid else None)
            if other is None:
                mine.add(e.id)
                continue
            p.kept.append(f"{e.subject or 'Email thread'}: also filed under another matter")
            if e.matter_id == mid:
                p.moved["emails", e.id] = other
        thread(mine)
    while queue:
        name, ids = queue.pop()
        add("evidence_edges", set(db.scalars(select(m.EvidenceEdge.id).where(or_(m.EvidenceEdge.from_id.in_(ids), m.EvidenceEdge.to_id.in_(ids))))))
        if name == "meetings":
            events = set(db.scalars(select(m.Meeting.calendar_event_id).where(m.Meeting.id.in_(ids), m.Meeting.calendar_event_id.is_not(None))))
            add("calendar_events", {i for i in events if i})
        if name == "calendar_events":  # The same meeting in another calendar, unless another client or another meeting record has it.
            E, S = m.CalendarEvent, aliased(m.CalendarEvent)
            same = select(E.id).join(S, (E.ical_uid == S.ical_uid) & E.original_start.is_not_distinct_from(S.original_start)).where(S.id.in_(ids))
            kept = select(m.Meeting.calendar_event_id).where(m.Meeting.calendar_event_id.is_not(None), m.Meeting.id.not_in(p.rows["meetings"]))
            add(name, set(db.scalars(same.where(or_(E.client_id.is_(None), E.client_id == root.client_id), E.id.not_in(kept)))))
            L = m.CalendarLink  # Copies that Stratum made.
            copies = select(E.id).join(L, (L.target_calendar_id == E.calendar_id) & (L.target_external_id == E.external_id)).join(S, (S.calendar_id == L.source_calendar_id) & (S.external_id == L.source_external_id))
            add(name, set(db.scalars(copies.where(S.id.in_(ids)))))
        for child in T.values():
            for key in child.foreign_key_constraints:
                link = next((e for e in key.elements if e.column is T[name].c.id), None)
                if link is None:
                    continue
                column = link.parent
                if name == "emails" and child.name == "email_messages":
                    synced = ids & p.threads
                    add("attachments", set(db.scalars(select(m.Attachment.id).join(m.EmailMessage, m.EmailMessage.id == m.Attachment.message_id).where(m.EmailMessage.email_id.in_(synced)))))
                    add(child.name, set(db.scalars(select(child.c.id).where(column.in_(ids - synced)))))
                elif not column.nullable or (child.name, column.name) in BELONGS:
                    add(child.name, set(db.scalars(select(child.c.id).where(column.in_(ids)))))
                elif not (name == "matters" or name == "emails" and child.name == "emails" and ids <= p.threads):
                    p.detach[child.name, column.name] |= ids


def _files(db: Session, p: Plan) -> None:
    versions: set[uuid.UUID] = set()
    for table, column in CARRIERS:
        t = T[table]
        where: Any = t.c.id.in_(p.rows[table])
        if table == "email_messages":
            where = or_(where, t.c.email_id.in_(p.threads))
        versions |= {v for v in db.scalars(select(t.c[column]).where(where)) if v}
    names = [name for x in p.rows["meetings"] for name in (f"transcript:{x}", f"hearing-record:{x}", *(f"transcript:{x}:{n}" for n in range(2, 21)))]
    owned: Any = or_(m.Source.id.in_(select(m.SourceVersion.source_id).where(m.SourceVersion.id.in_(versions))), m.Source.external_id.in_(names))
    if mid := p.matter_id:
        owned = or_(owned, m.Source.matter_id == mid, m.Source.id.in_(select(m.MatterSource.source_id).where(m.MatterSource.matter_id == mid)))
    for s in db.scalars(select(m.Source).where(owned).order_by(m.Source.title)):
        if s.state == "purged":
            if s.matter_id == p.matter_id and p.matter_id:
                p.moved["sources", s.id] = None
            continue
        other = _other_matter(db, p, s)
        reason = "also used in another matter" if other else _used(db, p, s)
        if reason is None:
            p.sources.add(s.id)
            p.files.append(s.title)
            continue
        p.kept.append(f"{s.title}: {reason}")
        if p.matter_id and s.matter_id == p.matter_id:
            p.moved["sources", s.id] = other
    p.rows["matter_sources"] |= set(db.scalars(select(m.MatterSource.id).where(m.MatterSource.source_id.in_(p.sources))))


def _other_matter(db: Session, p: Plan, s: m.Source) -> uuid.UUID | None:
    if not p.matter_id:
        return None
    if s.matter_id and s.matter_id != p.matter_id:
        return s.matter_id
    return db.scalar(select(m.MatterSource.matter_id).where(m.MatterSource.source_id == s.id, m.MatterSource.matter_id != p.matter_id).limit(1))


def _used(db: Session, p: Plan, s: m.Source) -> str | None:
    """Another record that needs this file: a policy, a template, evidence or a document outside what is being removed."""
    versions = select(m.SourceVersion.id).where(m.SourceVersion.source_id == s.id)
    for t in T.values():
        if t.name in NOT_USE:
            continue
        for key in t.foreign_key_constraints:
            for e in key.elements:
                if e.column is not T["source_versions"].c.id:
                    continue
                stmt = select(t.c.id).where(e.parent.in_(versions), t.c.id.not_in(p.rows[t.name]))
                if t.name == "email_messages":
                    stmt = stmt.where(t.c.email_id.not_in(p.threads))
                if db.scalar(stmt.limit(1)):
                    return {"client_policy_versions": "a client policy", "template_versions": "a template"}.get(t.name, "used by another record")
    return None


def blocked(db: Session, p: Plan) -> str | None:
    """Why this may not be removed now."""
    from .ops import held

    clients, matters = held(db)
    touched = {p.matter_id} | {x for x in db.scalars(select(m.MatterSource.matter_id).where(m.MatterSource.source_id.in_(p.sources)))}
    for name, ids in [*p.rows.items(), ("sources", p.sources), ("emails", p.threads)]:
        if ids and "matter_id" in T[name].c:
            touched |= set(db.scalars(select(T[name].c.matter_id).where(T[name].c.id.in_(ids)).distinct()))
    if p.root.client_id in clients or touched & matters:
        return "A legal hold is in place. End the hold first"
    if p.kind == "matters" and p.root.status != "closed":
        return "Close this matter first"
    if p.kind != "matters" and p.root.archived_at is None:
        return "Archive this record first"
    if db.scalar(select(m.OutboundDraft.id).where(m.OutboundDraft.id.in_(p.rows["outbound_drafts"]), m.OutboundDraft.status == "sending").limit(1)):
        return "An email is being sent. Try again when it has finished"
    if any(job.status == "running" for job in _jobs(db, p)) or db.scalar(select(m.AiJob.id).where(m.AiJob.id.in_(p.ai), m.AiJob.status == "running").limit(1)):
        return "Work on this record is still running. Try again when it has finished"
    return None


def _jobs(db: Session, p: Plan) -> list[m.Job]:
    versions = set(db.scalars(select(m.SourceVersion.id).where(m.SourceVersion.source_id.in_(p.sources))))
    ids = {str(x) for x in p.ids() | versions}
    client = m.Job.client_id == p.root.client_id if p.root.client_id else m.Job.client_id.is_(None)
    return [j for j in db.scalars(select(m.Job).where(or_(client, m.Job.client_id.is_(None)))) if (p.matter_id and j.matter_id == p.matter_id) or ids & set(UUIDS.findall(str([j.payload, j.checkpoint, j.result])))]


def _root(ctx: Ctx, kind: str, id_: uuid.UUID) -> Any:
    ctx.require_owner()
    if kind not in KINDS:
        raise invalid("Records of this kind cannot be removed here", kind="Not supported")
    return ctx.get(KINDS[kind], id_, lock=True)


def request(ctx: Ctx, kind: str, id_: uuid.UUID) -> m.Approval:
    root = _root(ctx, kind, id_)
    p = plan(ctx.db, kind, root)
    if reason := blocked(ctx.db, p):
        raise conflict("cannot_erase", reason)
    summary: dict[str, Any] = {"record": _name(root), "removed": p.counts(), "files": p.files, "kept": p.kept}
    if p.hours:
        summary["time_entries"] = f"Approved time entries: {len(p.hours)}. Date, hours and category are kept. Descriptions are removed"
    summary["backups"] = BACKUPS
    return approvals.request(ctx, ACTION, f"{kind}:{id_}", p.payload(), summary, root.client_id)


def execute(ctx: Ctx, approval: m.Approval) -> m.PurgeRun:
    kind, _, id_ = approval.target_id.rpartition(":")
    root = _root(ctx, kind, uuid.UUID(id_))
    p = plan(ctx.db, kind, root)
    if reason := blocked(ctx.db, p):
        raise conflict("cannot_erase", reason)
    used = approvals.consume(ctx.db, approval.id, ACTION, approval.target_id, p.payload())
    run = m.PurgeRun(approval_id=used.id, status="completed", completed_at=m.now(),
                     manifest={"removed": [{"kind": kind, "id": id_, "rule": None, "client_id": str(root.client_id) if root.client_id else None}], "counts": p.counts(), "files": len(p.sources)})  # fmt: skip
    client_id, total = root.client_id, len(p.ids())
    used.summary = {"removed": p.counts(), "files": len(p.sources)}  # The names go with the record.
    ctx.db.add(run)
    ctx.db.flush()
    pointers = apply(ctx.db, p)
    ctx.audit("record.erased", run, client_id=client_id, details={"kind": kind, "id": id_, "records": total, "files": len(p.sources)})
    ctx.db.commit()
    for x in pointers:
        storage.delete(x)
    return run


def apply(db: Session, p: Plan) -> list[str]:
    """Remove what the plan lists. The caller commits, and only then deletes the returned files."""
    from .ops import purge_source

    ids, words = p.ids(), _words(db, p)
    jobs = [j.id for j in _jobs(db, p)]
    matter_id, client_id = p.matter_id, p.root.client_id
    db.flush()
    db.expire_all()
    set_purge_mode(db)
    pointers = [x for name, found in p.rows.items() if found and "pointer" in T[name].c for x in db.scalars(select(T[name].c.pointer).where(T[name].c.id.in_(found)))]
    for (name, column), targets in p.detach.items():
        db.execute(update(T[name]).where(T[name].c[column].in_(targets), T[name].c.id.not_in(p.rows[name])).values({column: None}))
    for (name, id_), other in p.moved.items():
        db.execute(update(T[name]).where(T[name].c.id == id_).values(matter_id=other))

    bump = {"version": m.AiJob.version + 1}
    pending = m.AiJob.status.in_(("draft", "awaiting_approval", "queued", "awaiting_import"))
    db.execute(update(m.AiJob).where(m.AiJob.id.in_(p.ai), pending).values(status="cancelled"))
    db.execute(update(m.AiJob).where(m.AiJob.id.in_(p.ai)).values(matter_id=None, instruction="", redaction_map=None, redacted_context=None, context_hash=None, target={}, omitted=[], error=None, route_reason=None, archived_at=m.now(), **bump))
    db.execute(update(m.TimeEntry).where(m.TimeEntry.id.in_(p.hours)).values(matter_id=None, description="", overlap_reason=None, version=m.TimeEntry.version + 1))
    db.execute(update(m.EmailMessage).where(m.EmailMessage.email_id.in_(p.threads)).values(rfc_message_id=None, sender="", recipients=[], cc=[], body_text="", source_version_id=None))
    db.execute(update(m.Email).where(m.Email.id.in_(p.threads)).values(
        matter_id=None, subject=ERASED, participants=[], classification=None, classification_basis=None, match_candidates=[], status="closed", archived_at=m.now(), version=m.Email.version + 1))  # fmt: skip
    db.execute(update(m.Source).where(m.Source.id.in_(p.sources)).values(matter_id=None))

    _remember_events(db, p.rows["calendar_events"])
    for t in reversed(m.Base.metadata.sorted_tables):
        if found := p.rows.get(t.name):
            db.execute(delete(t).where(t.c.id.in_(found)))
    for s in db.scalars(select(m.Source).where(m.Source.id.in_(p.sources))).all():
        pointers += purge_source(db, s, ERASED)
    db.flush()

    # Traces in the workings: queued work, live updates, notifications, approval previews and saved summaries.
    gone = {str(x) for x in ids}
    db.execute(delete(m.Job).where(m.Job.id.in_(jobs)))
    for model, columns in ((m.LiveEvent, (m.LiveEvent.data,)), (m.Notification, (m.Notification.link, m.Notification.dedupe_key))):
        text = func.concat_ws(" ", *(cast(c, Text) for c in columns))
        traces = [i for i, value in db.execute(select(model.id, text)) if gone & set(UUIDS.findall(value))]
        db.execute(delete(model).where(model.id.in_(traces)))
    if matter_id:
        db.execute(delete(m.LiveEvent).where(m.LiveEvent.matter_id == matter_id))
    for a in db.scalars(select(m.Approval)):
        if a.target_id.rpartition(":")[2] in gone and a.status != "used" or a.target_id in gone:
            a.summary = {"removed": ERASED}
            if a.status in ("pending", "approved"):
                a.status = "expired"
    for r in db.scalars(select(m.Report)):
        if _leaves(r.content) & words or gone & set(UUIDS.findall(str(r.content))):
            db.delete(r)
    for pack in db.scalars(select(m.PrepPack).where(m.PrepPack.client_id == client_id)):  # Of other meetings. A pack can be prepared again.
        if _leaves(pack.content) & words or gone & set(UUIDS.findall(str(pack.content))):
            db.delete(pack)
    db.flush()
    return pointers


def event_keys(account_id: uuid.UUID | None, external_id: str, ical_uid: str | None, original_start: datetime | None) -> list[str]:
    """Fingerprints of one event: as this account knows it, and as any other calendar that holds the same meeting does."""
    keys = [["id", str(account_id), external_id]]
    if ical_uid:
        keys.append(["uid", ical_uid, original_start.astimezone(UTC).isoformat() if original_start else ""])
    return [canonical_hash(k) for k in keys]


def event_erased(db: Session, account_id: uuid.UUID, item: dict[str, Any]) -> bool:
    keys = event_keys(account_id, item["external_id"], item.get("ical_uid"), item.get("original_start"))
    return db.scalar(select(m.CalendarErasure.id).where(m.CalendarErasure.key.in_(keys)).limit(1)) is not None


def _remember_events(db: Session, ids: set[uuid.UUID]) -> None:
    E, L = m.CalendarEvent, m.CalendarLink
    ends = ((E.calendar_id == L.source_calendar_id) & (E.external_id == L.source_external_id)) | ((E.calendar_id == L.target_calendar_id) & (E.external_id == L.target_external_id))
    syncs = [str(x) for x in db.scalars(select(L.sync_id).join(E, ends).where(E.id.in_(ids), L.sync_id.is_not(None)).distinct())]
    for listed in db.scalars(select(m.Approval).where(m.Approval.action == "calendar.remove_copies", m.Approval.target_id.in_(syncs))):  # They name the copies.
        listed.summary = {"removed": ERASED}
        if listed.status in ("pending", "approved"):
            listed.status = "expired"
    for calendar_id, account_id, external_id, uid, original in db.execute(select(E.calendar_id, E.account_id, E.external_id, E.ical_uid, E.original_start).where(E.id.in_(ids), E.account_id.is_not(None))).all():
        for key in event_keys(account_id, external_id, uid, original):
            db.execute(insert(m.CalendarErasure).values(key=key).on_conflict_do_nothing(index_elements=["key"]))
        # Changes that were made or prepared here, with their previews.
        for box in db.scalars(select(m.Outbox).where(m.Outbox.topic == "calendar.write", m.Outbox.payload["calendar_id"].astext == str(calendar_id), m.Outbox.payload["external_id"].astext == external_id)):
            box.payload = {**box.payload, "fields": {}}
            if box.state != "delivered":
                box.state = "failed"
            if (approval := db.get(m.Approval, uuid.UUID(box.idempotency_key.rpartition(":")[2]))) is not None:
                approval.summary = {"removed": ERASED}
                if approval.status in ("pending", "approved"):
                    approval.status = "expired"


def _leaves(value: Any) -> set[str]:
    if isinstance(value, str):
        return {value}
    parts = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return set().union(*(_leaves(x) for x in parts))


def _words(db: Session, p: Plan) -> set[str]:
    """Titles and texts of what is removed. A saved summary that repeats one of them is removed as well."""
    out: set[str] = set(p.files)
    for name, ids in [*p.rows.items(), ("emails", p.threads), ("matters", {p.root.id} if p.matter_id else set())]:
        for f in ("reference", "title", "subject", "question", "text", "name"):
            if ids and f in T[name].c:
                out |= {str(x) for x in db.scalars(select(T[name].c[f]).where(T[name].c.id.in_(ids))) if x and len(x) > 3}
    return out

