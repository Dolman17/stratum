"""Everything held about one person in one client's records, for a request from that person."""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import Column, Enum, String, Table, Text, cast, or_, select
from sqlalchemy.dialects.postgresql import JSONB

from .. import models as m
from ..context import Ctx
from ..errors import ApiError

T = m.Base.metadata.tables
# Tables that are left out on purpose, with the reason. Every other table with a client is searched.
NOT_SEARCHED = {
    "source_chunks": "Searched separately, with the name of the file",
    "transcript_segments": "Searched separately, by who spoke",
    "ai_context_items": "Copies of file text that is already searched",
    "source_versions": "Technical details of a file. Its name is searched with the file",
    "jobs": "Work in progress. Deleted after 30 days",
    "events": "Live updates. Deleted after three days",
    "source_layouts": "Where words stand on a page. The words are searched with the file", "recording_chunks": "Parts of an upload", "ai_runs": "Costs and model names", "legal_holds": "A hold is about a matter and not a person",
}  # fmt: skip
TECHNICAL = {
    "sha256", "pointer", "mime", "external_id", "external_thread_id", "recurring_event_id", "ical_uid", "change_version", "label", "rfc_message_id", "message_id_header", "payload_hash", "context_hash", "content_hash", "input_hash",
    "previous_hash", "hash", "expected_sha256", "upload_key", "dedupe_key", "origin_ref", "idempotency_key", "target_id", "action", "jurisdiction", "timezone", "model", "language",
    "calculation_version", "attachment_version_ids", "locator", "stage", "from_value", "to_value", "embedding_model", "warnings", "template_version", "join_url", "link", "task", "redacted_context",
    "words_hash", "occurrence", "folder_id", "namespace", "cursor", "fingerprint", "revision", "key", "prompt_version", "section_id", "block_id",
}  # fmt: skip
NAMES = {
    "participants": "People in a matter", "meeting_questions": "Meeting question", "knowledge_notes": "Note", "outbound_drafts": "Email draft or reply", "emails": "Email thread or call", "email_messages": "Email",
    "chronology_events": "Chronology", "negotiation_entries": "Negotiation", "research_sessions": "Research", "captures": "Quick note", "ai_jobs": "Request to AI", "ai_outputs": "Answer from AI",
    "document_versions": "Document text", "prep_packs": "Preparation pack", "matter_stage_history": "Change to a matter", "approvals": "Approval request", "sources": "File name", "commitments": "Commitment",
    "folder_links": "Linked folder", "folder_items": "File name in a linked folder", "case_documents": "Document register", "case_suggestions": "Suggestion from a document", "citations": "Reference to a document",
    "hearing_plans": "Hearing progress and notes", "preparation_runs": "Hearing preparation", "script_versions": "Hearing script", "change_proposals": "Suggested change", "transcript_intakes": "Transcript file",
    "hearing_record_versions": "Hearing record", "chair_reviews": "Private review by the chair", "speakers": "Speaker in a transcript", "time_entries": "Time entry", "settlement_terms": "Settlement term", "settlement_calculations": "Settlement calculation", "client_relationships": "Relationship",
}  # fmt: skip
PEOPLE = {"participants": "name", "contacts": "name", "settlements": "employee_name", "speakers": "display_name"}


def searchable(c: Column[Any]) -> bool:
    if c.name in TECHNICAL or isinstance(c.type, Enum):
        return False
    return isinstance(c.type, (String, Text, JSONB))


def clean_names(names: list[str]) -> list[str]:
    out = [n.strip() for n in names if n.strip()]
    if not out or any(len(n) < 2 for n in out):
        raise ApiError(422, "invalid", "Enter names, initials or email addresses of two letters or more", {"names": "Too short"})
    return out


def pattern_for(names: list[str]) -> re.Pattern[str]:
    """Longer names match inside words, such as an email address. Initials match only as a whole word in capitals."""
    return re.compile("|".join(rf"(?<!\w){re.escape(n)}(?!\w)" if len(n) <= 3 else f"(?i:{re.escape(n)})" for n in names))


def _leaves(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [x for v in value.values() for x in _leaves(v)]
    if isinstance(value, list):
        return [x for v in value for x in _leaves(v)]
    return [str(value)] if isinstance(value, str) and value.strip() else []


def _like(column: Any, names: list[str]) -> Any:
    return or_(*(cast(column, Text).icontains(n, autoescape=True) for n in names))


def _scope(t: Table, client_id: uuid.UUID) -> Any:
    if t.name == "clients":
        return t.c.id == client_id
    if "client_id" not in t.c:
        return None
    # Records that nobody has filed yet may be about this person too. Summaries across clients are not one client's record.
    loose = t.c.client_id.nullable and t.name in ("sources", "emails", "email_messages", "attachments", "calendar_events", "captures", "knowledge_notes", "research_sessions", "ai_jobs")
    return or_(t.c.client_id == client_id, t.c.client_id.is_(None)) if loose else t.c.client_id == client_id


def search(ctx: Ctx, client_id: uuid.UUID, names: list[str]) -> list[dict[str, Any]]:
    """Every record that names the person or is linked to them, with other people's names masked for review."""
    from ..ai.redaction import Redactor, known_names, restore

    ctx.full_client(client_id)
    ctx.require_owner()
    db, names = ctx.db, clean_names(names)
    pattern = pattern_for(names)
    people = {t: {i for i, n in db.execute(select(T[t].c.id, T[t].c[f]).where(T[t].c.client_id == client_id)) if n and pattern.search(n)} for t, f in PEOPLE.items()}
    own = {n.lower() for n in names}
    for c in db.scalars(select(m.Contact).where(m.Contact.id.in_(people["contacts"]))):
        own |= {x.lower() for x in (c.name, c.email, c.phone) if x}
    for x in db.scalars(select(m.Participant).where(m.Participant.id.in_(people["participants"]))):
        own |= {x.name.lower()} | ({x.pseudonym.lower()} if x.pseudonym else set())
    others = [(n, k) for n, k in known_names(db, client_id) if k == "PERSON" and n.lower() not in own and not any(len(o) > 3 and (n.lower() in o or o in n.lower()) for o in own)]
    redact = Redactor(others)

    def masked(text: str) -> str:
        out = redact(text)
        return restore(out, {k: v for k, v in redact.map.items() if v.lower() in own})

    found: list[dict[str, Any]] = []

    def add(kind: str, id_: Any, source: str, text: str, page: int | None = None, matter_id: Any = None, meeting_id: Any = None, linked: bool = False) -> None:
        found.append({"id": str(id_), "kind": kind, "source": source, "page": page, "text": masked(text), "mentions": len(pattern.findall(text)), "linked": linked, "third_parties_masked": bool(redact.map),
                      "matter_id": str(matter_id) if matter_id else None, "meeting_id": str(meeting_id) if meeting_id else None})  # fmt: skip

    links = {("participants", "participant_id"), ("contacts", "contact_id"), ("contacts", "related_contact_id"), ("settlements", "settlement_id")}
    for t in m.Base.metadata.sorted_tables:
        scope = _scope(t, client_id)
        columns = [c for c in t.c if searchable(c)]
        if t.name in NOT_SEARCHED or not columns:
            continue
        if t.name == "ai_outputs":
            stmt = select(t).join(T["ai_jobs"], T["ai_jobs"].c.id == t.c.ai_job_id).where(or_(T["ai_jobs"].c.client_id == client_id, T["ai_jobs"].c.client_id.is_(None)))
        elif scope is None:
            continue
        else:
            stmt = select(t).where(scope)
        linked = [t.c[column].in_(people[who]) for who, column in links if column in t.c and people[who]]
        for row in db.execute(stmt.where(or_(*(_like(c, names) for c in columns), *linked))).mappings():
            values = [(c.name, "\n".join(_leaves(row[c.name]))) for c in columns]
            text = "\n".join(f"{name.replace('_', ' ').capitalize()}: {value}" for name, value in values if value)
            tied = any(column in row and row[column] in people[who] for who, column in links)
            if not text or not (pattern.search(text) or tied):
                continue  # The database's looser match caught a longer word.
            matter_id = row["id"] if t.name == "matters" else row.get("matter_id")
            meeting_id = row["id"] if t.name == "meetings" else row.get("meeting_id")
            unfiled = t.name != "clients" and "client_id" in row and row["client_id"] is None
            add(t.name, row["id"], NAMES.get(t.name, t.name.replace("_", " ").rstrip("s").capitalize()) + (" (not filed under a client)" if unfiled else ""), text, None, matter_id, meeting_id, not pattern.search(text))
    _files(ctx, client_id, names, pattern, add)
    _speech(ctx, client_id, names, pattern, people, add)
    return found


def _files(ctx: Ctx, client_id: uuid.UUID, names: list[str], pattern: re.Pattern[str], add: Any) -> None:
    C, V, S = m.SourceChunk, m.SourceVersion, m.Source
    stmt = select(C, V, S).join(V, V.id == C.source_version_id).join(S, S.id == V.source_id).where(or_(C.client_id == client_id, C.client_id.is_(None)), _like(C.text, names))
    for c, v, s in ctx.db.execute(stmt.order_by(S.title, V.number, C.ordinal)):
        if pattern.search(c.text):
            add("source_chunks", c.id, f"{s.title} (version {v.number})", c.text, c.page, s.matter_id)


def _speech(ctx: Ctx, client_id: uuid.UUID, names: list[str], pattern: re.Pattern[str], people: dict[str, set[uuid.UUID]], add: Any) -> None:
    """What the person said, and where a transcript names them."""
    S, V, P = m.TranscriptSegment, m.TranscriptVersion, m.Speaker
    own = set(ctx.db.scalars(select(P.id).where(P.client_id == client_id, or_(P.id.in_(people["speakers"]), P.participant_id.in_(people["participants"])))))
    stmt = select(S, V, m.Meeting.title, m.Meeting.matter_id).join(V, V.id == S.transcript_id).join(m.Meeting, m.Meeting.id == V.meeting_id)
    groups: dict[Any, list[Any]] = {}
    for s, v, title, matter_id in ctx.db.execute(stmt.where(S.client_id == client_id, or_(_like(S.text, names), S.speaker_id.in_(own))).order_by(V.meeting_id, V.number, S.start_ms)):
        if s.speaker_id in own or pattern.search(s.text):
            groups.setdefault((v.id, v.number, title, matter_id, v.meeting_id, s.speaker_id in own), []).append(s.text)
    for (id_, number, title, matter_id, meeting_id, spoke), lines in groups.items():
        add("transcript_segments", id_, f"{title}, transcript version {number}: {'what they said' if spoke else 'said about them'}", "\n".join(lines), None, matter_id, meeting_id, spoke)


def gaps(ctx: Ctx, client_id: uuid.UUID, names: list[str]) -> dict[str, list[dict[str, Any]]]:
    """What the search could not read, so that a person can look at it."""
    ctx.full_client(client_id)
    ctx.require_owner()
    db, pattern = ctx.db, pattern_for(clean_names(names))
    V, S, R, M = m.SourceVersion, m.Source, m.Recording, m.Meeting
    files = db.execute(select(S.id, S.title, V.number, V.extraction_status).join(V, V.source_id == S.id)
                       .where(S.client_id == client_id, S.state != "purged", V.extraction_status != "done", S.kind != "audio").order_by(S.title, V.number)).all()  # fmt: skip
    heard = select(m.TranscriptVersion.meeting_id)
    recordings = db.execute(select(M.id, M.title).where(M.client_id == client_id, M.id.in_(select(R.meeting_id)), M.id.not_in(heard)).order_by(M.starts_at)).all()
    named = {x.matter_id for x in db.scalars(select(m.Participant).where(m.Participant.client_id == client_id)) if pattern.search(x.name)}
    matters = db.execute(select(m.Matter.id, m.Matter.reference, m.Matter.title).where(m.Matter.id.in_(named)).order_by(m.Matter.reference)).all()
    return {
        "files": [{"id": str(i), "title": t, "version": n, "failed": status == "failed"} for i, t, n, status in files],
        "recordings": [{"id": str(i), "title": t} for i, t in recordings],
        "matters": [{"id": str(i), "title": f"{r} {t}"} for i, r, t in matters],
    }
