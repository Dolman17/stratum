"""Reading a case, one document and one part at a time.

Every suggestion must quote the document it comes from. The quotation is checked against the text before it is kept, and nothing
becomes part of the case until a person accepts it. The model on this server reads, or Claude
when the owner approved that with a hearing of the case (hearing_reader)."""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import UTC, datetime
from datetime import date as date_type
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .. import models as m
from .. import storage
from ..ai import gpu, local, registry
from ..context import Ctx
from ..errors import ApiError, conflict, invalid
from ..events import emit
from ..jobs import Defer, Permanent, enqueue, heartbeat, job
from . import (
    citations,
    hearing_claude,
    hearing_reader,
    hearing_settings,
    ingestion,
    meetings,
    policies,
    register,
    search,
    transcribe,
)
from .evidence import normalise

PART = local.PART
AT_ONCE = 4  # Then more urgent work gets a turn.
KINDS = list(m.CaseSuggestion.kind.type.enums)  # type: ignore[attr-defined]
CLASSES = [x for x in m.CaseDocument.classification.type.enums if x not in ("unclassified", "template")]  # type: ignore[attr-defined]
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "document_type": {"type": "string", "enum": [*CLASSES, "unknown"]},
        "effective_date": {"type": "string"},
        "version_label": {"type": "string"},
        "items": {"type": "array", "maxItems": 40, "items": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": KINDS}, "text": {"type": "string"}, "who": {"type": "string"}, "date": {"type": "string"}, "about": {"type": "string"},
                "claim": {"type": "boolean"}, "ref": {"type": "string"}, "quote": {"type": "string"},
            },
            "required": ["kind", "text", "claim", "ref", "quote"],
        }},
    },
    "required": ["document_type", "items"],
}  # fmt: skip
TASK = """Task: read one part of one document of an HR case and list what matters for a fair hearing. For each item give the kind:
chronology (a dated event, with "date" as YYYY-MM-DD when it is stated), person (a name and role), allegation, account (what somebody says happened, with "who"),
supporting or conflicting (evidence for or against an allegation, named in "about"), gap (something the document shows is missing), policy (a rule and its clause), correspondence, deadline, action, mitigation.
Set "claim" to true when it is somebody's account and to false only when the document itself is the record of it. Look as hard for what speaks for the person as for what speaks against them.
"ref" is the source id and "quote" is copied exactly from it. Leave out anything you cannot quote. "document_type" says what the whole document is. For a policy give "effective_date" and "version_label" only when they are printed in it."""


@job("case.filed", "ingestion")
def filed(db: Session, row: m.Job) -> dict[str, Any]:
    """A document of a case can now be read. Give it a number, see whether it is a transcript, and plan the reading."""
    from . import transcript_intake as intake

    matter_id, version = uuid.UUID(row.payload["matter_id"]), db.get(m.SourceVersion, uuid.UUID(row.payload["version_id"]))
    matter = db.get(m.Matter, matter_id)
    if version is None or matter is None:
        return {"skipped": "missing"}
    added = register.refresh(db, matter_id)
    db.commit()
    d = next((x for x in register.documents(db, matter_id) if x.version and x.version.id == version.id), None)
    out: dict[str, Any] = {"registered": added}
    if d is None or not d.usable:
        return out
    if hearing_settings.load(db).detect_transcripts and d.source and d.source.provider != "generated":
        out["transcript"] = intake.consider(db, matter, d.source, version)
    if wanted(db, matter_id):
        out["analysis"] = plan(db, matter_id, d)
    emit(db, "case", {"id": str(matter_id)}, matter.client_id, matter_id)
    return out


@job("case.transcribe", "gpu")
def transcribe_file(db: Session, row: m.Job) -> dict[str, Any]:
    """A recording that is a document of a case. It is only turned into text after a person said that this is allowed."""
    v = db.get(m.SourceVersion, uuid.UUID(row.payload["version_id"]))
    if v is None or not ingestion.usable(v):
        raise Permanent("The recording is not available")
    if v.extraction_status == "done":
        return {"skipped": "already transcribed"}
    path = storage.materialise(v.pointer, v.size, Path(v.filename).suffix)
    derived = path.with_suffix(".norm.flac")
    try:
        transcribe.normalise(path, derived)
        speech = registry.speech_model(db)
        with gpu.lease(db, f"job:{row.id}", "transcription", speech):
            found = transcribe.run(derived, speech, lambda *_: heartbeat(db, row))["segments"]
        pages: list[dict[str, Any]] = []
        for s in found:
            line = f"[{meetings.clock(s['start_ms'])}] {s['text']}"
            if pages and s["end_ms"] - pages[-1]["start_ms"] < 90_000 and len(pages[-1]["text"]) + len(line) < 1100:
                pages[-1]["text"] += "\n" + line
                pages[-1]["end_ms"] = s["end_ms"]
            else:
                pages.append({"page": None, "text": line, "start_ms": s["start_ms"], "end_ms": s["end_ms"]})
        ingestion.store_chunks(db, v, pages)
        v.extraction_status, v.extraction_error = "done", None if pages else "No speech was recognised"
        ingestion._filed(db, v)
        return {"lines": len(found)}
    finally:
        path.unlink(missing_ok=True)
        derived.unlink(missing_ok=True)


def wanted(db: Session, matter_id: uuid.UUID) -> bool:
    """Cases that a person linked a folder to or prepares a hearing in. Older cases are never read unasked."""
    s = hearing_settings.load(db)
    if not s.analyse_documents or not (s.use_local_ai or hearing_claude.reading(db, matter_id)):
        return False
    return bool(register.links_of(db, matter_id)) or db.scalar(select(m.HearingPlan.id).where(m.HearingPlan.matter_id == matter_id).limit(1)) is not None


def plan(db: Session, matter_id: uuid.UUID, d: register.Doc, priority: str = "routine") -> bool:
    """Queue the reading of one version, once. The same version is not read again for the same case."""
    assert d.version is not None
    A = m.DocumentAnalysis
    if db.scalar(select(m.SourceChunk.id).where(m.SourceChunk.source_version_id == d.version.id).limit(1)) is None:
        db.execute(insert(A).values(id=uuid.uuid4(), created_at=m.now(), updated_at=m.now(), version=1, client_id=d.doc.client_id, matter_id=matter_id, source_version_id=d.version.id, prompt_version=register.PROMPT_VERSION,
                                    status="done", parts=0, parts_done=0, rejected=0, finished_at=m.now()).on_conflict_do_nothing())  # fmt: skip
        return False
    db.execute(insert(A).values(id=uuid.uuid4(), created_at=m.now(), updated_at=m.now(), version=1, client_id=d.doc.client_id, matter_id=matter_id, source_version_id=d.version.id, prompt_version=register.PROMPT_VERSION,
                                status="waiting", parts=0, parts_done=0, rejected=0).on_conflict_do_nothing())  # fmt: skip
    a = db.scalar(select(A).where(A.matter_id == matter_id, A.source_version_id == d.version.id, A.prompt_version == register.PROMPT_VERSION))
    assert a is not None
    if a.status in ("done", "running"):
        return False
    if a.status in ("failed", "partial"):
        if priority != "interactive":
            return False
        a.status, a.parts_done, a.error = "waiting", 0, None
    J = m.Job
    waiting = db.scalar(select(J).where(J.kind == "case.read", J.status.in_(("queued", "running")), J.payload["analysis_id"].astext == str(a.id)).limit(1))
    if waiting is None:
        enqueue(db, "case.read", {"analysis_id": str(a.id)}, client_id=a.client_id, matter_id=matter_id, priority=priority)
    elif waiting.status == "queued" and priority == "interactive":
        waiting.priority, waiting.run_after = 10, m.now()
    return True


def plan_all(db: Session, matter_id: uuid.UUID, priority: str = "routine") -> int:
    register.refresh(db, matter_id)
    return sum(plan(db, matter_id, d, priority) for d in register.eligible(db, matter_id))


def parts_of(chunks: list[m.SourceChunk], most: int = PART) -> list[list[m.SourceChunk]]:
    out: list[list[m.SourceChunk]] = []
    size = most
    for c in chunks:
        if size + len(c.text) > most:
            out.append([])
            size = 0
        out[-1].append(c)
        size += len(c.text)
    return out


@job("case.read", "gpu")
def read(db: Session, row: m.Job) -> dict[str, Any]:
    a = db.get(m.DocumentAnalysis, uuid.UUID(row.payload["analysis_id"]))
    if a is None or a.status in ("done", "partial", "failed"):
        return {"skipped": "already read"}
    matter_id, version_id, id_ = a.matter_id, a.source_version_id, a.id
    d = _still(db, matter_id, version_id)
    if d is None:
        a.status, a.error = "waiting", "The case may not use this document now"
        return {"skipped": "not part of the case now"}
    hearing_reader.tidy(db, matter_id)
    who = hearing_reader.Reader(db, matter_id)
    if not who.claude and not who.may:
        return {"skipped": "local AI is switched off"}
    if why := who.why_not(db):
        raise Defer(f"{why}. The document stays in the register and is read later", after=600)
    chunks = list(db.scalars(select(m.SourceChunk).where(m.SourceChunk.source_version_id == version_id).order_by(m.SourceChunk.ordinal)))
    text = ingestion.full_text(db, version_id)
    if a.read_passages is None:  # Read by an earlier version, which went through equal parts in order.
        a.read_passages = [c.ordinal for part in parts_of(chunks)[: a.parts_done] for c in part]
    before = a.model.split(" and ") if a.model and a.read_passages else []
    a.status = "running"
    missed, lost = int(row.checkpoint.get("missed", 0)), set(row.checkpoint.get("lost", []))
    for _ in range(AT_ONCE):
        todo = parts_of([c for c in chunks if c.ordinal not in {*a.read_passages, *lost}], who.size)
        a.parts = a.parts_done + len(todo)
        db.commit()
        if not todo:
            break
        part, began = todo[0], m.now()
        by = "Claude" if who.claude else "the local AI"
        heartbeat(db, row, part=a.parts_done + 1, parts=a.parts, by=by, at=began.isoformat())
        try:
            data = who.ask(db, f"job:{row.id}", hearing_reader.READ, TASK, f"Document {d.reference}: part {a.parts_done + 1} of {a.parts}", [(f"{d.reference}.{c.ordinal + 1}", d.title, c.text) for c in part], SCHEMA, analysis_id=str(id_), reference=d.reference)
        except local.NotReady as exc:
            raise Defer(f"{exc}. The rest of the document is read later", after=300) from exc
        d = _still(db, matter_id, version_id)  # The folder may have been unlinked while the model was reading.
        a = db.get(m.DocumentAnalysis, id_, populate_existing=True)
        if d is None or a is None:
            db.rollback()
            return {"skipped": "the case may not use this document any more"}
        if data is None:
            missed += 1
            lost |= {c.ordinal for c in part}
        else:
            a.rejected += _keep(db, d, data, text, {f"{d.reference}.{c.ordinal + 1}" for c in part})
            a.read_passages = [*(a.read_passages or []), *(c.ordinal for c in part)]
        if who.claude == (by == "Claude"):  # Timed for the estimate, unless the reader changed half way.
            old = row.checkpoint.get("pace")
            old = old if old and old["by"] == by else {"seconds": 0, "chars": 0}
            row.checkpoint = {**row.checkpoint, "pace": {"by": by, "seconds": old["seconds"] + (m.now() - began).total_seconds(), "chars": old["chars"] + sum(len(c.text) for c in part)}}
        a.parts_done += 1
        a.model = " and ".join(dict.fromkeys([*before, *who.used]))[:100]
        heartbeat(db, row, missed=missed, lost=sorted(lost))
    if any(c.ordinal not in {*(a.read_passages or []), *lost} for c in chunks):
        raise Defer("More of this document is still to be read", after=0)
    a.parts = a.parts_done
    a.status, a.finished_at = "partial" if missed else "done", m.now()
    a.error = f"{missed} of {a.parts} parts could not be read" + ("" if any(x.startswith("Claude") for x in who.used) else " by the local model") if missed else None
    emit(db, "case", {"id": str(matter_id), "read": str(version_id)}, a.client_id, matter_id)
    db.flush()
    policies.queue(db, matter_id)
    return {"parts": a.parts, "missed": missed, "rejected": a.rejected}


def _still(db: Session, matter_id: uuid.UUID, version_id: uuid.UUID) -> register.Doc | None:
    db.expire_all()
    return next((x for x in register.eligible(db, matter_id) if x.version and x.version.id == version_id), None)


def _keep(db: Session, d: register.Doc, data: dict[str, Any], text: str, refs: set[str]) -> int:
    """Store what can be shown in the document. Returns how many statements could not."""
    assert d.version is not None and d.source is not None
    rejected = 0
    if d.doc.classification == "unclassified" and data["document_type"] != "unknown":
        d.doc.classification = data["document_type"]
    if d.doc.classification == "policy" or d.source.kind == "policy":
        for field, value in (("applies_from", data.get("effective_date", "")), ("policy_version", data.get("version_label", ""))):
            if value and not getattr(d.doc, field) and _printed(value, text):
                setattr(d.doc, field, value[:10] if field == "applies_from" else value[:100])
    for x in data["items"]:
        words = x["quote"].strip()
        c = citations.issue(db, d.doc.matter_id, d.doc, d.source, d.version, words, text) if x["ref"].strip("[] ") in refs and len(words) >= 8 else None
        if c is None or not x["text"].strip():
            rejected += 1
            continue
        mark = hashlib.sha256(f"{x['kind']}\0{normalise(x['text'])}\0{c.id}".encode()).hexdigest()
        S = m.CaseSuggestion
        db.execute(insert(S).values(
            id=uuid.uuid4(), created_at=m.now(), updated_at=m.now(), version=1, client_id=d.doc.client_id, matter_id=d.doc.matter_id, kind=x["kind"], text=x["text"].strip()[:4000], who=(x.get("who") or "").strip()[:200] or None,
            date=(x.get("date") or "").strip()[:30] or None, about=(x.get("about") or "").strip()[:300] or None, is_claim=x["claim"], citation_id=c.id, status="proposed", fingerprint=mark,
        ).on_conflict_do_nothing())  # fmt: skip
    return rejected


def _printed(value: str, text: str) -> bool:
    """A date or version that the document really shows, in any usual way of writing a date."""
    if normalise(value) in normalise(text):
        return True
    try:
        day = date_type.fromisoformat(value[:10])
    except ValueError:
        return False
    ways = (f"{day.day} {day:%B %Y}", f"{day:%d/%m/%Y}", f"{day.day}/{day.month}/{day.year}", f"{day:%d.%m.%Y}", f"{day.day} {day:%b %Y}", f"{day:%d-%m-%Y}")
    return any(w.lower() in text.lower() for w in ways)


# --- Decisions of a person ----------------------------------------------------------------------------------------
def decide(ctx: Ctx, x: m.CaseSuggestion, action: str, text: str | None, allegation_id: uuid.UUID | None, date: str | None) -> None:
    """Accept into the case's own records, or set aside. Accepting makes an ordinary record, which is edited like any other."""
    if x.status != "proposed":
        raise conflict("already_decided", "This suggestion was already decided")
    if action == "dismiss":
        x.status = "dismissed"
    else:
        words = (text or x.text).strip()
        x.status, x.text = ("edited" if text and text.strip() != x.text else "accepted"), words
        record = _record(ctx, x, words, allegation_id, date or x.date)
        if record is not None:
            ctx.check_refs(record)
            ctx.db.add(record)
            ctx.db.flush()
            x.record_kind, x.record_id = record.__tablename__, record.id
    x.decided_by, x.decided_at = ctx.user.id, m.now()
    ctx.audit(f"suggestion.{x.status}", x, details={"kind": x.kind})


def _when(date: str | None) -> datetime | None:
    found = re.match(r"(\d{4})-(\d{2})-(\d{2})", date or "")
    try:
        return datetime(*map(int, found.groups()), 12, tzinfo=UTC) if found else None  # type: ignore[misc,arg-type]
    except ValueError:
        return None


def _record(ctx: Ctx, x: m.CaseSuggestion, words: str, allegation_id: uuid.UUID | None, date: str | None) -> Any:
    ids = {"client_id": x.client_id, "matter_id": x.matter_id}
    c = ctx.db.get(m.Citation, x.citation_id) if x.citation_id else None
    if c is not None:  # The case may have lost the document since it was read.
        source = ctx.db.scalar(select(m.Source).join(m.SourceVersion, m.SourceVersion.source_id == m.Source.id).where(m.SourceVersion.id == c.source_version_id))
        if source is None or not citations.allowed(ctx.db, x.matter_id, source):
            raise ApiError(409, "withdrawn", "This case may no longer use the document this comes from")
    if x.kind == "chronology":
        at = _when(date)
        if at is None:
            raise invalid("Enter the date of this event", date="Required")
        return m.ChronologyEvent(**ids, occurred_at=at, precision="day", event_type="event", text=words, source_version_id=c.source_version_id if c else None, locator={**c.locator, "quote": c.quote} if c else {})
    if x.kind == "person":
        return m.Participant(**ids, name=(x.who or words)[:200], role="other", notes=words)
    if x.kind == "allegation":
        number = (ctx.db.scalar(select(func.max(m.Allegation.number)).where(m.Allegation.matter_id == x.matter_id)) or 0) + 1
        return m.Allegation(**ids, number=number, text=words)
    if x.kind in ("supporting", "conflicting", "account") and allegation_id and c is not None:
        ctx.get(m.Allegation, allegation_id)
        return m.EvidenceLink(**ids, allegation_id=allegation_id, source_version_id=c.source_version_id, relation={"supporting": "supports", "conflicting": "contradicts"}.get(x.kind, "context"), quote=c.quote, locator=c.locator, note=words)
    if x.kind == "gap" and allegation_id:
        ctx.get(m.Allegation, allegation_id)
        return m.EvidenceGap(**ids, allegation_id=allegation_id, kind="missing", description=words)
    if x.kind == "deadline":
        at = _when(date)
        if at is None:
            raise invalid("Enter the date of this deadline", date="Required")
        return m.Deadline(**ids, title=words[:300], due_at=at, source=f"{c.reference}: “{c.quote[:300]}”" if c else "Suggested from the documents of the case")
    if x.kind == "action":
        return m.Task(**ids, title=words[:300], basis=f"Suggested from {c.reference}" if c else None)
    return None


# --- Finding everything about one issue ---------------------------------------------------------------------------
def passages(db: Session, docs: list[register.Doc], issue: str, limit: int) -> tuple[list[tuple[register.Doc, m.SourceChunk]], int]:
    """Passages about an issue from every document of the case, not only from the best few. Returns how many were left over.

    Each document gives its best passage first, then the second best of each, so that no single long file fills the room."""
    C = m.SourceChunk
    words = {w for w in search.terms(issue) if len(w) > 3}
    if not words:
        return [], 0
    ts = func.to_tsquery("english", " | ".join(sorted(re.sub(r"[^a-z0-9]", "", w) for w in words if re.sub(r"[^a-z0-9]", "", w))))
    by_version = {d.version.id: d for d in docs if d.version}
    ranked: dict[uuid.UUID, list[m.SourceChunk]] = {}
    for c in db.scalars(select(C).where(C.source_version_id.in_(by_version), C.tsv.op("@@")(ts)).order_by(func.ts_rank_cd(C.tsv, ts).desc(), C.source_version_id, C.ordinal)):
        ranked.setdefault(c.source_version_id, []).append(c)
    out: list[tuple[register.Doc, m.SourceChunk]] = []
    total = sum(map(len, ranked.values()))
    for turn in range(max(map(len, ranked.values()), default=0)):
        for version_id, chunks in ranked.items():
            if turn < len(chunks) and len(out) < limit:
                out.append((by_version[version_id], chunks[turn]))
    return out, total - len(out)


# --- Questions about the case ---------------------------------------------------------------------------------------
QA_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"answer": {"type": "array", "maxItems": 12, "items": {"type": "object", "properties": {
        "text": {"type": "string"}, "claim": {"type": "boolean"}, "ref": {"type": "string"}, "quote": {"type": "string"}}, "required": ["text", "claim", "ref", "quote"]}},
        "missing": {"type": "array", "items": {"type": "string"}, "maxItems": 8}},
    "required": ["answer", "missing"],
}  # fmt: skip
QA_TASK = """Task: answer one question about this case from the sources only. Give short statements. Each has "ref" and an exact "quote" from that source.
Set "claim" to true when it is somebody's account and not an established fact. Give both sides where accounts differ. Put what the sources do not answer in "missing"."""


def question(ctx: Ctx, matter: m.Matter, text: str) -> m.Job:
    """Ask in the background. The question and answer stay with the case and never leave this server."""
    if reason := local.ready(ctx.db):
        raise ApiError(503, "local_ai_unavailable", reason)
    register.refresh(ctx.db, matter.id)
    if not register.eligible(ctx.db, matter.id):
        raise conflict("nothing_to_read", "There are no documents that can be read in this case yet")
    ctx.audit("case.question", matter)
    return enqueue(ctx.db, "case.answer", {"matter_id": str(matter.id), "question": text}, client_id=matter.client_id, matter_id=matter.id, priority="interactive", max_attempts=2)


@job("case.answer", "gpu")
def answer(db: Session, row: m.Job) -> dict[str, Any]:
    matter_id, text = uuid.UUID(row.payload["matter_id"]), row.payload["question"]
    docs = register.eligible(db, matter_id)
    picked, left = passages(db, docs, text, 40)
    cover = register.coverage(db, matter_id)
    if not picked:
        return {"answer": [], "missing": ["No document of this case uses the words of this question. Ask it in other words"], "read": 0, "coverage": cover["summary"]}
    try:
        model = local.choose(db)
        refs = {f"{d.reference}.{c.ordinal + 1}": (d, c.id) for d, c in picked}
        out: list[dict[str, Any]] = []
        missing: list[str] = []
        rejected = failed = 0
        batches = parts_of([c for _, c in picked])
        home = {c.id: d for d, c in picked}
        for n, batch in enumerate(batches):
            heartbeat(db, row, step=n + 1, steps=len(batches), at=m.now().isoformat())
            body = f"Question: {text}\n\n" + "\n\n".join(local.quoted(f"{home[c.id].reference}.{c.ordinal + 1}", home[c.id].title, c.text) for c in batch)
            data = local.ask(db, f"job:{row.id}", model, QA_TASK, body, QA_SCHEMA)
            if data is None:
                failed += 1
                continue
            now = {d.version.id: d for d in register.eligible(db, matter_id) if d.version}
            for x in data["answer"]:
                ref = x["ref"].strip("[] ")
                d = refs[ref][0] if ref in refs else None
                live = now.get(d.version.id) if d and d.version else None
                c = citations.issue(db, matter_id, live.doc, live.source, live.version, x["quote"]) if live and live.source and live.version and x["quote"].strip() else None
                if c is None:
                    rejected += 1
                else:
                    out.append({"text": x["text"], "claim": x["claim"], "citation_id": str(c.id), "reference": c.reference})
            missing += data["missing"]
            heartbeat(db, row)
    except local.NotReady as exc:
        raise Permanent(str(exc)) from exc
    notes = [f"{left} further passages use these words and were not read for this answer"] if left else []
    if rejected:
        notes.append(f"{rejected} statements were left out, because their quotation is not in the documents")
    if failed:
        notes.append(f"{failed} parts could not be read by the local model")
    return {"answer": out, "missing": missing[:20], "notes": notes, "read": len(picked), "documents": len({d.doc.id for d, _ in picked}), "coverage": cover["summary"], "model": model.name}
