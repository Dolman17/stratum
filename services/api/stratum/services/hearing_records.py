"""What was said at a hearing, set beside the questions that were planned.

The words always come from the transcript and are only pointed to, never rewritten. Every line of the transcript has a place in the
record, whether or not it answers a planned question. A question that was not found is never called unasked."""

from __future__ import annotations

import hashlib
import math
import re
import uuid
from collections import Counter
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .. import models as m
from ..ai import local
from ..context import Ctx
from ..errors import conflict, invalid
from ..events import emit
from ..jobs import Defer, enqueue, heartbeat, job, notify
from . import hearing_settings, ingestion, meetings, transcript_intake

VERSION = "2026-12-record-1"
STATUSES = ("asked", "partially_addressed", "volunteered", "no_match", "unclear")
LABELS = ("objection", "interruption", "concession", "disputed", "commitment", "mitigation", "procedure")
STRONG, WEAK = 0.62, 0.42  # How much of a planned question must be heard for it to count as asked, or as possibly asked.
SILENCE = 60_000
STOP = frozenset(["please", "would", "could", "what", "when", "where", "which", "who", "how", "why", "tell", "about", "that", "this", "there", "their", "they", "them", "have", "has", "had", "been", "was", "were", "will", "with", "from", "your", "you", "like", "want", "anything", "else", "say", "said", "also", "into", "than", "then", "more", "some", "any", "for", "and", "the", "are", "did", "does", "can", "may", "our", "his", "her", "its", "not", "but", "own", "words", "look", "says", "passage"])
CUES = {
    "objection": r"\bI (?:object|would like to object|want to object)\b|\bobjection\b",
    "interruption": r"\b(?:let me finish|sorry to interrupt|can I just stop you|may I interrupt)\b",
    "concession": r"\bI (?:accept|admit|acknowledge) (?:that|I|it)\b|\bI was wrong\b|\bI should(?:n't| not)? have\b",
    "disputed": r"\bI (?:dispute|disagree|don'?t accept|do not accept|deny)\b|\bthat(?:'s| is) not (?:true|right|correct|what happened)\b",
    "commitment": r"\b(?:I|we)(?:'ll| will) (?:send|provide|check|confirm|get back|look into|arrange|share|forward|write|speak|let you know|find)\b",
    "mitigation": r"\b(?:my health|bereavement|I was (?:ill|unwell|stressed)|personal circumstances|never been trained|no training|short[- ]staffed)\b",
    "procedure": r"\b(?:adjourn|adjournment|take a break|companion|being recorded|reconvene)\b",
}
DATED = re.compile(r"\b(?:by|before|on) ((?:next |this )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|tomorrow|the end of (?:the )?(?:day|week|month)|\d{1,2}(?:st|nd|rd|th)?(?: of)? [A-Z][a-z]+(?: \d{4})?)\b", re.I)

Seg = dict[str, Any]


# --- Reading the transcript ---------------------------------------------------------------------------------------
def segments(db: Session, transcripts: list[m.TranscriptVersion]) -> list[Seg]:
    """Every line with a lasting reference: the part and the number of the line, such as 1:45."""
    out: list[Seg] = []
    S = m.TranscriptSegment
    speakers = {s.id: s for t in transcripts[:1] for s in db.scalars(select(m.Speaker).where(m.Speaker.meeting_id == t.meeting_id))}
    for n, t in enumerate(transcripts, 1):
        rows = list(db.scalars(select(S).where(S.transcript_id == t.id).order_by(S.ordinal)))
        times = any(r.start_ms or r.end_ms for r in rows)
        for r in rows:
            who = speakers.get(r.speaker_id) if r.speaker_id else None
            out.append({"ref": f"{n}:{r.ordinal}", "part": n, "transcript_id": str(t.id), "ordinal": r.ordinal, "start_ms": r.start_ms if times else None, "end_ms": r.end_ms if times else None, "speaker_id": str(r.speaker_id) if r.speaker_id else None,
                        "speaker": meetings.label_of(who), "confirmed": bool(who and who.confirmed), "text": r.text, "flag": r.flag})  # fmt: skip
    return out


def gaps(segs: list[Seg], parts: int) -> list[dict[str, Any]]:
    """What the transcript does not cover, as far as it shows."""
    out: list[dict[str, Any]] = []
    for part in range(1, parts + 1):
        mine = [s for s in segs if s["part"] == part]
        name = f"Part {part} of the transcript" if parts > 1 else "The transcript"
        if not mine:
            out.append({"after": None, "kind": "empty", "text": f"{name} has no words"})
            continue
        if mine[0]["start_ms"] is None:
            out.append({"after": None, "kind": "no_times", "text": f"{name} has no times, so silences and missing stretches cannot be seen"})
        elif mine[0]["start_ms"] > 5 * SILENCE:
            out.append({"after": None, "kind": "late_start", "text": f"{name} begins at {meetings.clock(mine[0]['start_ms'])}"})
        for a, b in zip(mine, mine[1:], strict=False):
            if a["end_ms"] is not None and b["start_ms"] - a["end_ms"] > SILENCE:
                out.append({"after": a["ref"], "kind": "silence", "text": f"Nothing was transcribed from {meetings.clock(a['end_ms'])} to {meetings.clock(b['start_ms'])}"})
        for s in mine:
            if s["flag"] == "inaudible":
                out.append({"after": s["ref"], "kind": "inaudible", "text": "Some words could not be heard"})
    if parts > 1:
        out.append({"after": None, "kind": "parts", "text": f"The hearing was transcribed in {parts} parts. What was said between them is not covered"})
    return out


# --- Matching -----------------------------------------------------------------------------------------------------
def _stem(w: str) -> str:
    for end in ("ingly", "ing", "edly", "ed", "es", "ly", "s"):
        if w.endswith(end) and len(w) - len(end) >= 4:
            return w[: -len(end)]
    return w


def _words(text: str) -> Counter[str]:
    return Counter(_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower().replace("'", "")) if len(w) > 2 and w not in STOP)


def _ask_part(block: dict[str, Any]) -> str:
    """The words that would be spoken as the question. A long quotation read out before it is left aside."""
    return re.sub(r"^(?:.*”)\s*", "", block["text"], flags=re.S) if "”" in block["text"] else block["text"]


def _turns(segs: list[Seg]) -> list[list[Seg]]:
    out: list[list[Seg]] = []
    for s in segs:
        if out and out[-1][-1]["part"] == s["part"] and s["speaker_id"] is not None and out[-1][-1]["speaker_id"] == s["speaker_id"]:
            out[-1].append(s)
        else:
            out.append([s])
    return out


def _chair(turns: list[list[Seg]], heard: list[float]) -> str | None:
    """Who puts the questions, judged by the words. Only used to tell questions from answers, never to name anybody."""
    points: Counter[str] = Counter()
    for turn, score in zip(turns, heard, strict=True):
        who = turn[0]["speaker_id"]
        if who:
            points[who] += score * 3 + sum("?" in s["text"] for s in turn)  # type: ignore[assignment]
    top = points.most_common(2)
    if not top or top[0][1] <= 0 or (len(top) > 1 and top[1][1] > 0.7 * top[0][1]):
        return None
    return top[0][0]


def plan_of(script: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """What the chair meant to say that calls for an answer."""
    return [(s, b) for s in script.get("sections", []) for b in s["blocks"] if b["type"] in ("question", "follow_up") or (b["type"] == "say" and "?" in b["text"])]


def match(script: dict[str, Any], segs: list[Seg]) -> dict[str, Any]:
    """Pair questions with what was heard by their words alone. This works without any model."""
    turns = _turns(segs)
    bags = [_words(" ".join(s["text"] for s in t)) for t in turns]
    seen = Counter(w for b in bags for w in b)
    weigh = lambda w: math.log(1 + len(bags) / (1 + seen.get(w, 0))) + 0.3  # noqa: E731
    planned = plan_of(script)
    scores: list[list[float]] = []
    for s, b in planned:
        own = _words(_ask_part(b))
        if len(own) < 3:  # Too short to tell apart by itself, such as "What is your response to this?"
            own = own + _words(s.get("summary", "") or s["title"])
        whole = sum(weigh(w) for w in own) or 1
        scores.append([sum(weigh(w) for w in own if w in bag) / whole if len(own) >= 2 else 0.0 for bag in bags])
    chair = _chair(turns, [max((row[i] for row in scores), default=0) for i in range(len(turns))])
    hits: dict[int, tuple[int, float]] = {}  # The turn, then the question and how well it fits.
    where: dict[int, list[tuple[int, float]]] = {}
    for q, row in enumerate(scores):
        for i, v in enumerate(row):
            asks = any("?" in s["text"] for s in turns[i]) or (planned[q][1]["type"] == "say" and turns[i][0]["speaker_id"] == chair)
            if v >= WEAK and asks and (chair is None or turns[i][0]["speaker_id"] in (chair, None)) and v > hits.get(i, (0, 0.0))[1]:
                hits[i] = (q, v)
    for i, (q, v) in hits.items():
        where.setdefault(q, []).append((i, v))
    # --- The chronological view. Every line is in exactly one entry. ---
    entries: list[dict[str, Any]] = []
    on: int | None = None
    asker: str | None = None
    for i, turn in enumerate(turns):
        refs, who = [s["ref"] for s in turn], turn[0]["speaker_id"]
        if entries and turn[0]["part"] != turns[i - 1][0]["part"]:
            on, asker = None, None
        if i in hits:
            on, asker = hits[i][0], who
            entries.append(_entry(planned[on][1]["id"], "planned", refs))
        elif any("?" in s["text"] for s in turn) and who is not None and (who == chair or (chair is None and who == asker)):
            asker = who
            entries.append(_entry(planned[on][1]["id"] if on is not None else None, "follow_up" if on is not None else "unplanned", refs))
        elif entries and who is not None and entries[-1]["question"] and who != asker and entries[-1]["kind"] != "other" and turn[0]["part"] == turns[i - 1][0]["part"]:
            entries[-1]["answer"] += refs
        else:
            entries.append(_entry(None, "other", [], refs))
    # --- The view by question. ---
    out: dict[str, dict[str, Any]] = {}
    for q, (s, b) in enumerate(planned):
        found = where.get(q, [])
        asked = [r for i, _ in found for r in (x["ref"] for x in turns[i])]
        mine = [e for e in entries if e["block_id"] == b["id"]]
        answer = [r for e in mine if e["kind"] == "planned" for r in e["answer"]]
        best = max((v for _, v in found), default=0.0)
        if found:
            status = "asked" if best >= STRONG and answer else "partially_addressed" if best >= STRONG else "unclear"
            why = None if status == "asked" else "The question was heard, but no answer follows it in the transcript" if status == "partially_addressed" else "Similar words were heard. Check whether this question was put"
            out[b["id"]] = _line(s, b, status, asked, answer, "words", why)
            continue
        told = [i for i, turn in enumerate(turns) if scores[q][i] >= STRONG and turn[0]["speaker_id"] not in (chair, None)] if chair else []
        if told:
            out[b["id"]] = _line(s, b, "volunteered", [], [x["ref"] for i in told[:3] for x in turns[i]], "words", "This was spoken about without the question being found")
        else:
            out[b["id"]] = _line(s, b, "no_match", [], [], "words", "No match was found in the transcript. This does not show that it was not asked")
    return {"questions": list(out.values()), "timeline": entries, "chair_speaker_id": chair}


def _entry(block_id: str | None, kind: str, question: list[str], other: list[str] | None = None) -> dict[str, Any]:
    refs = question or other or []
    return {"id": f"x-{refs[0]}", "block_id": block_id, "kind": kind, "question": question, "answer": other or [], "labels": [], "note": None}


def _line(s: dict[str, Any], b: dict[str, Any], status: str, asked: list[str], answer: list[str], basis: str, why: str | None) -> dict[str, Any]:
    return {"id": b["id"], "section_id": s["id"], "section": s["title"], "text": b["text"], "status": status, "asked": asked, "answer": answer, "basis": basis, "reason": why, "note": None}


def label(entries: list[dict[str, Any]], segs: list[Seg]) -> None:
    """Point out moments that matter by the words used. The speaker and any date are those of the transcript."""
    by_ref = {s["ref"]: s for s in segs}
    for e in entries:
        for ref in [*e["question"], *e["answer"]]:
            s = by_ref[ref]
            for kind, cue in CUES.items():
                if re.search(cue, s["text"], re.I):
                    due = DATED.search(s["text"]) if kind == "commitment" else None
                    e["labels"].append({"kind": kind, "ref": ref, "who": s["speaker"], "due": due.group(1) if due else None, "basis": "words"})


# --- The local model helps with questions that were put in other words -------------------------------------------------
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "matches": {"type": "array", "maxItems": 30, "items": {"type": "object", "properties": {
            "question": {"type": "string"}, "status": {"type": "string", "enum": ["asked", "partially_addressed", "volunteered", "unclear"]}, "asked": {"type": "array", "items": {"type": "string"}, "maxItems": 10}, "answer": {"type": "array", "items": {"type": "string"}, "maxItems": 40}},
            "required": ["question", "status", "asked", "answer"]}},
        "moments": {"type": "array", "maxItems": 30, "items": {"type": "object", "properties": {"line": {"type": "string"}, "kind": {"type": "string", "enum": list(LABELS)}}, "required": ["line", "kind"]}},
    },
    "required": ["matches", "moments"],
}  # fmt: skip
TASK = """Task: find where planned questions were dealt with in one stretch of a hearing transcript. A question may be put in other words, out of order, or answered without being asked.
For each planned question that is dealt with here give "question" (its number, such as Q3), the line numbers where it was put in "asked" and the line numbers that answer it in "answer".
Use "volunteered" when it was answered without being asked, "partially_addressed" when only part was answered, and "unclear" when you are not sure. Leave out questions that are not dealt with here. Never guess.
In "moments" list lines with an objection, interruption, concession, disputed point, commitment, mitigation or procedural point. Only use line numbers that are shown."""
WINDOW = 7000


def improve(db: Session, row: m.Job, model: m.AiModel, record: dict[str, Any], segs: list[Seg]) -> dict[str, int]:
    """Fill in what the words alone could not settle. A line that the model names must exist, and strong matches stay as they are."""
    open_ = [q for q in record["questions"] if q["status"] != "asked"]
    names = {f"Q{n + 1}": q for n, q in enumerate(open_)}
    where = {ref: e for e in record["timeline"] for ref in [*e["question"], *e["answer"]]}
    windows: list[list[Seg]] = [[]]
    size = 0
    for s in segs:
        if size + len(s["text"]) > WINDOW:
            windows.append(windows[-1][-3:])  # An answer may begin just before the next stretch.
            size = sum(len(x["text"]) for x in windows[-1])
        windows[-1].append(s)
        size += len(s["text"])
    stats = {"stretches": len(windows), "failed": 0, "matched": 0, "refused": 0}
    listing = "\n".join(f"{k}: {_ask_part(q)[:300]}" for k, q in names.items())
    for n, w in enumerate(windows):
        heartbeat(db, row, step=n + 1, steps=len(windows), at=m.now().isoformat())
        shown = {s["ref"] for s in w}
        text = "\n".join(f"{s['ref']} {s['speaker']}: {s['text']}" for s in w)
        data = local.ask(db, f"job:{row.id}", model, TASK, f"Planned questions:\n{local.quoted('questions', 'Planned questions', listing)}\n\n{local.quoted('transcript', 'Transcript', text)}", SCHEMA, 2000)
        heartbeat(db, row)
        if data is None:
            stats["failed"] += 1
            continue
        for x in data["matches"]:
            q = names.get(x["question"].strip())
            asked, answer = [r for r in dict.fromkeys(x["asked"]) if r in shown], [r for r in dict.fromkeys(x["answer"]) if r in shown]
            real = len(asked) == len(set(x["asked"])) and len(answer) == len(set(x["answer"]))
            fits = bool(asked) if x["status"] == "asked" else bool(answer) if x["status"] == "volunteered" else bool(asked or answer)
            if q is None or not real or not fits or set(asked) & set(answer):
                stats["refused"] += 1
                continue
            if q["basis"] == "model" and q["status"] == "asked":
                q["asked"], q["answer"] = _merge(q["asked"], asked), _merge(q["answer"], answer)
                continue
            status = "partially_addressed" if x["status"] == "asked" and not answer else x["status"]
            q.update(status=status, asked=_merge(q["asked"], asked), answer=_merge([] if q["basis"] == "words" and q["status"] == "volunteered" else q["answer"], answer), basis="model", reason="Matched by the local model. Check it against the transcript")
            stats["matched"] += 1
            _move(record["timeline"], [where[ref] for ref in asked], q["id"])
        for x in data["moments"]:
            if x["line"] in shown and not any(k["ref"] == x["line"] and k["kind"] == x["kind"] for k in where[x["line"]]["labels"]):
                s = next(s for s in w if s["ref"] == x["line"])
                due = DATED.search(s["text"]) if x["kind"] == "commitment" else None
                where[x["line"]]["labels"].append({"kind": x["kind"], "ref": x["line"], "who": s["speaker"], "due": due.group(1) if due else None, "basis": "model"})
    return stats


def _move(timeline: list[dict[str, Any]], heard: list[dict[str, Any]], block_id: str) -> None:
    """These lines put a planned question after all. What only seemed to follow the question before now follows this one."""
    for e in heard:
        if e["kind"] == "planned":
            continue
        was, e["block_id"], e["kind"] = e["block_id"], block_id, "planned"
        for later in timeline[next(i for i, x in enumerate(timeline) if x is e) + 1 :]:
            if later["kind"] != "follow_up" or later["block_id"] != was:
                break
            later["block_id"] = block_id


def _key(ref: str) -> tuple[int, int]:
    a, b = ref.split(":")
    return int(a), int(b)


def _merge(a: list[str], b: list[str]) -> list[str]:
    return sorted({*a, *b}, key=_key)


def summary(record: dict[str, Any], segs: list[Seg]) -> dict[str, Any]:
    """Counts that show nothing was dropped."""
    placed = [ref for e in record["timeline"] for ref in [*e["question"], *e["answer"]]]
    assert sorted(placed, key=_key) == [s["ref"] for s in segs], "Every line has one place"
    tied = {r for q in record["questions"] for r in [*q["asked"], *q["answer"]]} | {r for e in record["timeline"] if e["block_id"] for r in [*e["question"], *e["answer"]]}
    return {
        "segments": len(segs), "with_a_question": len(tied), "without_a_question": len(segs) - len(tied), "unknown_speaker": sum(s["speaker_id"] is None for s in segs), "unconfirmed_speaker": sum(not s["confirmed"] for s in segs),
        "statuses": dict(Counter(q["status"] for q in record["questions"])), "gaps": len(record["gaps"]),
    }  # fmt: skip


# --- Building -----------------------------------------------------------------------------------------------------
def arrived(db: Session, meeting: m.Meeting, version: m.TranscriptVersion) -> None:
    """A transcript, a further part or a correction was filed. Only hearings that are prepared here get a detailed record."""
    if version.origin == "live" or not hearing_settings.load(db).detailed_record:
        return
    planned = db.scalar(select(m.HearingPlan.id).where(m.HearingPlan.meeting_id == meeting.id, m.HearingPlan.script_id.is_not(None)))
    if planned is not None or db.scalar(select(m.HearingRecord.id).where(m.HearingRecord.meeting_id == meeting.id)) is not None:
        start(db, meeting)


def start(db: Session, meeting: m.Meeting) -> m.HearingRecord:
    R = m.HearingRecord
    db.execute(insert(R).values(id=uuid.uuid4(), created_at=m.now(), updated_at=m.now(), version=1, client_id=meeting.client_id, matter_id=meeting.matter_id, meeting_id=meeting.id, state="building").on_conflict_do_nothing(index_elements=["meeting_id"]))
    record = db.scalar(select(R).where(R.meeting_id == meeting.id).with_for_update())
    assert record is not None
    used, script = transcript_intake.current(db, meeting.id), transcript_intake.script_in_use(db, meeting.id)
    key = f"record:{meeting.id}:{script.id if script else 'none'}:{hashlib.sha256(','.join(str(t.id) for t in used).encode()).hexdigest()[:24]}"
    old = db.scalar(select(m.Job).where(m.Job.idempotency_key == key))
    if old is not None and old.status in ("dead", "cancelled"):
        from ..jobs import replay

        replay(db, old)
    row = old or enqueue(db, "hearing.record", {"meeting_id": str(meeting.id)}, client_id=meeting.client_id, matter_id=meeting.matter_id, priority="post_meeting", idempotency_key=key)
    if row.status != "succeeded" and record.current_id is None:
        record.state, record.detail = "building", None
    return record


@job("hearing.record", "gpu")
def build(db: Session, row: m.Job) -> dict[str, Any]:
    meeting = db.get(m.Meeting, uuid.UUID(row.payload["meeting_id"]))
    if meeting is None:
        return {"skipped": "missing"}
    s, script, used = hearing_settings.load(db), transcript_intake.script_in_use(db, meeting.id), transcript_intake.current(db, meeting.id)
    if not used:
        return {"skipped": "no transcript"}
    ids, script_id = [str(t.id) for t in used], script.id if script else None
    segs = segments(db, used)
    record = match(script.content if script else {}, segs)
    label(record["timeline"], segs)
    record["gaps"] = gaps(segs, len(used))
    stats: dict[str, Any] = {"model": None}
    if s.use_local_ai and record["questions"]:
        try:
            model = local.choose(db)
            stats = {**improve(db, row, model, record, segs), "model": model.name}
        except local.NotReady as exc:
            db.rollback()
            stats["without_model"] = str(exc)
    record["summary"] = summary(record, segs)
    record["transcripts"] = ids
    # --- Keep it, unless the transcript or the script changed meanwhile. ---
    meeting = db.scalar(select(m.Meeting).where(m.Meeting.id == meeting.id).with_for_update().execution_options(populate_existing=True))
    assert meeting is not None
    now_script = transcript_intake.script_in_use(db, meeting.id)
    if [str(t.id) for t in transcript_intake.current(db, meeting.id)] != ids or (now_script.id if now_script else None) != script_id:
        db.rollback()
        raise Defer("The transcript or the script changed. Building the record again", after=1)
    head = db.scalar(select(m.HearingRecord).where(m.HearingRecord.meeting_id == meeting.id).with_for_update())
    assert head is not None
    before = db.get(m.HearingRecordVersion, head.current_id) if head.current_id else None
    made = {"record": VERSION, **stats}
    if before is None or (before.origin == "generated" and head.approved_id is None):
        version = _save(db, meeting, head, record, script_id, "generated", made)
        head.state, head.detail = "draft", None
        out = {"version": version.number}
    else:
        out = {"suggested": _suggest(db, meeting, before, record, script_id, segs)}
    review(db, meeting, record, segs, s.suggest_follow_ups)
    from .hearings import owner_of

    user = owner_of(db, meeting)
    if user and s.notify_ready:
        notify(db, user, "hearing", f"{'Changes to the hearing record are suggested' if 'suggested' in out else 'Hearing record ready to review'}: {meeting.title}", f"/meetings/{meeting.id}?tab=record", f"record:{row.id}", meeting.client_id)
    emit(db, "meeting", {"id": str(meeting.id), "record": "ready"}, meeting.client_id, meeting.matter_id)
    return out


def _save(db: Session, meeting: m.Meeting, head: m.HearingRecord, content: dict[str, Any], script_id: uuid.UUID | None, origin: str, provenance: dict[str, Any], author: uuid.UUID | None = None, note: str | None = None) -> m.HearingRecordVersion:
    V = m.HearingRecordVersion
    number = (db.scalar(select(func.max(V.number)).where(V.meeting_id == meeting.id)) or 0) + 1
    version = V(client_id=meeting.client_id, matter_id=meeting.matter_id, meeting_id=meeting.id, number=number, script_id=script_id, transcript_ids=content["transcripts"], origin=origin, note=note, content=content, provenance=provenance, author_id=author)
    db.add(version)
    db.flush()
    head.current_id = version.id
    return version


# --- Corrections after a person has worked on the record --------------------------------------------------------------
def _suggest(db: Session, meeting: m.Meeting, before: m.HearingRecordVersion, fresh: dict[str, Any], script_id: uuid.UUID | None, segs: list[Seg]) -> int:
    """Carry the reviewed work over to the new transcript, and offer the result as one change to compare."""
    old = segments_of(db, before)
    moved = _follow(old, segs)
    kept = 0
    carried = {**fresh, "questions": [], "timeline": [dict(e) for e in fresh["timeline"]]}
    mine = {q["id"]: q for q in before.content["questions"]}
    for q in fresh["questions"]:
        was = mine.get(q["id"])
        if was and (was["basis"] == "you" or was["note"]):
            asked, answer = [moved[r] for r in was["asked"] if r in moved], [moved[r] for r in was["answer"] if r in moved]
            lost = len(asked) + len(answer) < len(was["asked"]) + len(was["answer"])
            kept += 1
            carried["questions"].append({**was, "text": q["text"], "asked": asked, "answer": answer, "reason": "Some lines you chose are not in the new transcript. Check this" if lost else was["reason"]} if was["basis"] == "you" else {**q, "note": was["note"]})
        else:
            carried["questions"].append(q)
    theirs = {e["id"]: e for e in before.content["timeline"]}
    for e in carried["timeline"]:
        source = next((r for r, new in moved.items() if new == e["id"].removeprefix("x-")), None)
        was = theirs.get(f"x-{source}") if source else None
        if was and was.get("edited"):
            e.update(block_id=was["block_id"], note=was["note"], edited=True, labels=[{**k, "ref": moved[k["ref"]]} for k in was["labels"] if k["ref"] in moved])
    carried["summary"] = summary(carried, segs)
    changes = []
    for q in carried["questions"]:
        was = mine.get(q["id"])
        if was is None or was["status"] != q["status"] or _said(old, was["answer"]) != _said(segs, q["answer"]):
            changes.append({"question": q["text"][:300], "before": was["status"] if was else None, "after": q["status"], "before_text": _said(old, was["answer"])[:1500] if was else "", "after_text": _said(segs, q["answer"])[:1500]})
    P = m.ChangeProposal
    for p in db.scalars(select(P).where(P.meeting_id == meeting.id, P.target == "record", P.status == "proposed")):
        p.status = "outdated"
    mark = hashlib.sha256(f"{before.id}\0{script_id}\0{','.join(fresh['transcripts'])}".encode()).hexdigest()
    done = db.scalar(insert(P).values(
        id=uuid.uuid4(), created_at=m.now(), updated_at=m.now(), version=1, client_id=meeting.client_id, matter_id=meeting.matter_id, meeting_id=meeting.id, target="record", kind="revise", section_id=None, block_id=None,
        before={"version": before.number, "lines": len(old)}, after={"content": carried, "script_id": str(script_id) if script_id else None, "changes": changes, "lines": len(segs), "kept": kept}, reason="The transcript was corrected or added to", status="proposed", fingerprint=mark,
    ).on_conflict_do_nothing().returning(P.id))  # fmt: skip
    return int(done is not None)


def _said(segs: list[Seg], refs: list[str]) -> str:
    wanted = set(refs)
    return " ".join(s["text"] for s in segs if s["ref"] in wanted)


def _follow(old: list[Seg], new: list[Seg]) -> dict[str, str]:
    """Where each line of the earlier transcript is in the new one."""
    if [s["ref"] for s in old] == [s["ref"] for s in new]:
        return {s["ref"]: s["ref"] for s in old}
    out: dict[str, str] = {}
    a, b = [" ".join(s["text"].lower().split()) for s in old], [" ".join(s["text"].lower().split()) for s in new]
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal" or (op == "replace" and i2 - i1 == j2 - j1):
            out |= {old[i]["ref"]: new[j1 + i - i1]["ref"] for i in range(i1, i2)}
        elif op == "replace":
            for i in range(i1, i2):
                j = max(range(j1, j2), key=lambda j: SequenceMatcher(None, a[i], b[j]).ratio())
                if SequenceMatcher(None, a[i], b[j]).ratio() >= 0.6:
                    out[old[i]["ref"]] = new[j]["ref"]
    return out


def segments_of(db: Session, version: m.HearingRecordVersion) -> list[Seg]:
    rows = {str(t.id): t for t in db.scalars(select(m.TranscriptVersion).where(m.TranscriptVersion.id.in_([uuid.UUID(x) for x in version.transcript_ids]), m.TranscriptVersion.meeting_id == version.meeting_id))}
    return segments(db, [rows[x] for x in version.transcript_ids if x in rows])


def decide(ctx: Ctx, head: m.HearingRecord, p: m.ChangeProposal, accept: bool) -> None:
    if p.status != "proposed":
        raise conflict("already_decided", "This suggestion was already decided")
    if accept:
        meeting = ctx.get(m.Meeting, p.meeting_id, lock=True)
        now = ctx.db.get(m.HearingRecordVersion, head.current_id) if head.current_id else None
        if now is None or now.number != p.before["version"]:
            raise conflict("outdated", "The record was changed after this suggestion was made. Build it again to compare")
        _save(ctx.db, meeting, head, p.after["content"], uuid.UUID(p.after["script_id"]) if p.after["script_id"] else None, "suggestion", {"record": VERSION, "from": str(now.id)}, ctx.user.id, p.reason)
        head.state = "draft"
    p.status, p.decided_by, p.decided_at = "accepted" if accept else "dismissed", ctx.user.id, m.now()
    ctx.audit(f"record.suggestion_{p.status}", p)


# --- Changes and approval by a person ----------------------------------------------------------------------------------
def edit(ctx: Ctx, head: m.HearingRecord, base: int, question: dict[str, Any] | None, entry: dict[str, Any] | None) -> m.HearingRecordVersion:
    """One change makes one new version. The words themselves are corrected in the transcript, not here."""
    meeting = ctx.get(m.Meeting, head.meeting_id, lock=True)
    now = ctx.db.get(m.HearingRecordVersion, head.current_id) if head.current_id else None
    if now is None or now.number != base:
        raise conflict("newer_version", "The record was changed somewhere else. Load it again")
    segs = segments_of(ctx.db, now)
    refs, content = {s["ref"]: s for s in segs}, {**now.content, "questions": [dict(q) for q in now.content["questions"]], "timeline": [dict(e) for e in now.content["timeline"]]}
    if question:
        q = next((q for q in content["questions"] if q["id"] == question["id"]), None)
        if q is None:
            raise invalid("That question is not in this record", id="Unknown")
        asked, answer = question.get("asked"), question.get("answer")
        if (asked is not None and set(asked) - set(refs)) or (answer is not None and set(answer) - set(refs)):
            raise invalid("A chosen line is not in the transcript", lines="Unknown")
        asked, answer = _merge([], q["asked"] if asked is None else asked), _merge([], q["answer"] if answer is None else answer)
        status = question.get("status") or q["status"]
        if (status == "asked" and not asked) or (status == "volunteered" and not answer) or (status in ("partially_addressed", "unclear") and not (asked or answer)):
            raise invalid("Choose the lines of the transcript that show this", asked="Required")
        if status == "no_match":
            asked, answer = [], []
        if question.get("status") or (asked, answer) != (q["asked"], q["answer"]):  # Agreeing with what was found is a review as well.
            q.update(status=status, asked=asked, answer=answer, basis="you", reason=None)
        if "note" in question:
            q["note"] = question["note"]
    if entry:
        e = next((e for e in content["timeline"] if e["id"] == entry["id"]), None)
        if e is None:
            raise invalid("That part of the record does not exist", id="Unknown")
        if entry.get("block_id") and entry["block_id"] not in {q["id"] for q in content["questions"]}:
            raise invalid("That question is not in this record", block_id="Unknown")
        mine = {*e["question"], *e["answer"]}
        if "labels" in entry:
            e["labels"] = [{"kind": k["kind"], "ref": k["ref"], "who": refs[k["ref"]]["speaker"], "due": k.get("due"), "basis": "you"} for k in entry["labels"] if k["ref"] in mine]
        for k in ("block_id", "note"):
            if k in entry:
                e[k] = entry[k]
        e["edited"] = True
    content["summary"] = summary(content, segs)
    version = _save(ctx.db, meeting, head, content, now.script_id, "edited", now.provenance, ctx.user.id)
    head.state = "draft"
    ctx.audit("record.edited", head)
    return version


def approve(ctx: Ctx, head: m.HearingRecord, base: int, include: list[str]) -> m.SourceVersion | None:
    """Approve the record as a person's own review. Only the chosen exchanges are filed where drafting an outcome can use them."""
    meeting = ctx.get(m.Meeting, head.meeting_id, lock=True)
    now = ctx.db.get(m.HearingRecordVersion, head.current_id) if head.current_id else None
    if now is None or now.number != base:
        raise conflict("newer_version", "The record was changed somewhere else. Load it again")
    ids = {q["id"] for q in now.content["questions"]} | {e["id"] for e in now.content["timeline"]}
    if set(include) - ids:
        raise invalid("A chosen part is not in this record", include="Unknown")
    head.state, head.approved_id, head.approved_by, head.approved_at = "approved", now.id, ctx.user.id, m.now()
    ctx.audit("record.approved", head, details={"version": now.number, "chosen": len(include)})
    if not include:
        return None
    text = as_text(ctx.db, meeting, now, set(include))
    source = ctx.db.scalar(select(m.Source).where(m.Source.provider == "generated", m.Source.external_id == f"hearing-record:{meeting.id}"))
    if source is None:
        source = m.Source(provider="generated", external_id=f"hearing-record:{meeting.id}", title=f"Approved hearing record: {meeting.title}"[:500], kind="document", client_id=meeting.client_id, matter_id=meeting.matter_id, access_scope="matter" if meeting.matter_id else "client")
        ctx.db.add(source)
        ctx.db.flush()
        if meeting.matter_id:
            ingestion.link_matter(ctx.db, source, ctx.get(m.Matter, meeting.matter_id))
    stored, created = ingestion.add_version(ctx.db, source, ingestion.bytes_io(text.encode()), f"hearing-record-v{now.number}.txt", mime="text/plain", trusted=True, process=False)
    if created:
        ingestion.store_chunks(ctx.db, stored, [{"page": None, "text": text}])
    return stored


def as_text(db: Session, meeting: m.Meeting, version: m.HearingRecordVersion, include: set[str] | None = None) -> str:
    """The record in plain words. Nothing of the chair's private prompts or review is in it."""
    segs = {s["ref"]: s for s in segments_of(db, version)}
    from .clock import zone

    def lines(refs: list[str]) -> list[str]:
        return [f"{'[' + meetings.clock(s['start_ms']) + '] ' if s['start_ms'] is not None else ''}{s['speaker']}: {s['text']}" for s in (segs[r] for r in refs if r in segs)]

    out = [transcript_intake.GENERATED, meeting.title, f"{meeting.starts_at.astimezone(zone()):%-d %B %Y, %H:%M}", ""]
    words = {"asked": "Asked", "partially_addressed": "Partly addressed", "volunteered": "Said without being asked", "no_match": "No match found in the transcript", "unclear": "Unclear"}
    section = None
    for q in version.content["questions"]:
        if include is not None and q["id"] not in include:
            continue
        if q["section"] != section:
            section = q["section"]
            out += [section, ""]
        out += [f"Question: {q['text']}", f"Status: {words[q['status']]}", *lines(q["asked"]), *lines(q["answer"]), ""]
    shown = {r for q in version.content["questions"] for r in [*q["asked"], *q["answer"]]}
    # A full copy leaves nothing out: what is not under a question above follows here in the order it was said.
    rest = [e for e in version.content["timeline"] if (e["id"] in include if include is not None else {*e["question"], *e["answer"]} - shown)]
    if rest:
        out += ["Also said", ""]
        for e in rest:
            out += [*lines([*e["question"], *e["answer"]]), ""]
    if version.content["gaps"]:
        out += ["Limits of the transcript", *[f"- {g['text']}" for g in version.content["gaps"]]]
    return "\n".join(out).strip() + "\n"


def to_minutes(ctx: Ctx, head: m.HearingRecord, replace: bool) -> m.Meeting:
    meeting = ctx.get(m.Meeting, head.meeting_id, lock=True)
    version = ctx.db.get(m.HearingRecordVersion, head.approved_id) if head.approved_id else None
    if version is None:
        raise conflict("not_approved", "Approve the hearing record first")
    if (meeting.minutes or "").strip() and not replace:
        raise conflict("has_minutes", "This meeting already has minutes. Confirm that they may be replaced")
    meeting.minutes = as_text(ctx.db, meeting, version)
    ctx.audit("record.copied_to_minutes", head, details={"replaced": replace})
    return meeting


# --- The chair's private review -----------------------------------------------------------------------------------------
def review(db: Session, meeting: m.Meeting, record: dict[str, Any], segs: list[Seg], suggest: bool) -> m.ChairReview:
    """Points for the chair to think about. What the chair wrote or ticked is kept, and nothing here is copied anywhere."""
    C = m.ChairReview
    db.execute(insert(C).values(id=uuid.uuid4(), created_at=m.now(), updated_at=m.now(), version=1, client_id=meeting.client_id, matter_id=meeting.matter_id, meeting_id=meeting.id, items=[]).on_conflict_do_nothing(index_elements=["meeting_id"]))
    row = db.scalar(select(C).where(C.meeting_id == meeting.id).with_for_update().execution_options(populate_existing=True))
    assert row is not None
    text = {s["ref"]: s["text"] for s in segs}
    found: list[tuple[str, str, list[str]]] = []
    for q in record["questions"] if suggest else []:
        if q["section_id"].startswith(("issue", "topic", "mitigation", "appeal")) and q["status"] in ("no_match", "unclear", "partially_addressed"):
            found.append(("unexplored", f"{ {'no_match': 'No match was found for', 'unclear': 'It is unclear whether this was put', 'partially_addressed': 'No full answer was found to'}[q['status']] }: {_ask_part(q)[:400]}", [*q["asked"], *q["answer"]]))
    kinds = {"objection": "procedure", "procedure": "procedure", "disputed": "conflict", "mitigation": "mitigation", "commitment": "action"}
    for e in record["timeline"]:
        for k in e["labels"]:
            if k["kind"] in kinds:
                found.append((kinds[k["kind"]], f"{k['who']}: “{text[k['ref']][:400]}”" + (f" Date given: {k['due']}" if k["due"] else ""), [k["ref"]]))
    if record["gaps"]:
        found.append(("unresolved", "The transcript does not cover everything: " + "; ".join(dict.fromkeys(g["text"] for g in record["gaps"]))[:600], []))
    plan = db.scalar(select(m.HearingPlan).where(m.HearingPlan.meeting_id == meeting.id))
    script = db.get(m.ScriptVersion, plan.script_id) if plan and plan.script_id else None
    if plan and script:
        words = {b["id"]: b["text"] for s in script.content["sections"] for b in s["blocks"]}
        found += [("unresolved", f"You flagged this during the hearing: {words[k][:400]}", []) for k, v in plan.progress.get("blocks", {}).items() if v.get("state") == "flagged" and k in words]
    was = {x["id"]: x for x in row.items}
    fresh = {}
    for kind, words_, refs in found:
        id_ = hashlib.sha256(f"{kind}\0{words_}".encode()).hexdigest()[:16]
        fresh[id_] = {**{"id": id_, "kind": kind, "text": words_, "refs": refs, "state": "open", "note": None, "yours": False}, **{k: v for k, v in was.get(id_, {}).items() if k in ("state", "note")}}
    kept = {k: v for k, v in was.items() if k not in fresh and (v["yours"] or v["note"] or v["state"] != "open")}
    row.items = [*fresh.values(), *kept.values()]
    db.flush()
    return row
