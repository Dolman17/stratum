"""One way in for every transcript, whether it was uploaded or found in a linked folder.

A file is a transcript because of what is in it, not because of its name. It is attached by itself only when its content points to
exactly one hearing. Everything else waits for a person."""

from __future__ import annotations

import hashlib
import re
import uuid
from collections import Counter
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .. import models as m
from .. import storage
from ..context import Ctx
from ..errors import ApiError, conflict, invalid
from ..events import emit
from . import ingestion, meetings, search, transcripts
from .clock import zone

GENERATED = "Hearing record made by Stratum"  # Printed in every record that leaves the app, so that it is never taken for a transcript.
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]


def words_of(segments: list[dict[str, Any]]) -> list[str]:
    return re.findall(r"[a-z0-9]+", " ".join(s["text"] for s in segments).lower())


def words_hash(segments: list[dict[str, Any]]) -> str:
    """The same talk gives the same value from VTT, Word or plain text."""
    return hashlib.sha256(" ".join(words_of(segments)).encode()).hexdigest()


def timed(segments: list[dict[str, Any]]) -> bool:
    return any(s["start_ms"] or s["end_ms"] for s in segments)


def read(filename: str, text: str) -> list[dict[str, Any]] | None:
    """The segments when the text is a conversation, otherwise None. The name is only used to choose how to read the file."""
    if GENERATED.lower() in text.lower():
        return None
    try:
        segments = transcripts.parse(filename, text)
    except ApiError:
        return None
    if transcripts.CUE.search(text):
        return segments
    named = [s["speaker"] for s in segments if s["speaker"]]
    turns = Counter(named)
    enough = len(segments) >= 6 and len(named) >= 0.6 * len(segments)
    return segments if enough and sum(n >= 2 for n in turns.values()) >= 2 else None


def dates_in(text: str) -> set[str]:
    """Dates printed near the top of the text."""
    head, out = text[:3000].lower(), set()
    for d, mo, y in re.findall(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]{3,9})\s+(\d{4})\b", head):
        month = next((i + 1 for i, name in enumerate(MONTHS) if name.startswith(mo[:3])), None)
        if month:
            out.add(f"{y}-{month:02d}-{int(d):02d}")
    out |= {f"{y}-{int(mo):02d}-{int(d):02d}" for d, mo, y in re.findall(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b", head)}
    return out | set(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", head))


def candidates(db: Session, matter: m.Matter, text: str, segments: list[dict[str, Any]], arrived: datetime) -> list[dict[str, Any]]:
    """Every hearing of the case that this could be, with the signs for each. The best first."""
    M = m.Meeting
    out = []
    dates, words = dates_in(text), set(search.terms(" ".join(s["text"] for s in segments)))
    voices = {w for s in segments if s["speaker"] for w in s["speaker"].lower().split() if len(w) > 2}
    people = [p.name for p in db.scalars(select(m.Participant).where(m.Participant.matter_id == matter.id, m.Participant.archived_at.is_(None)))]
    ran = select(m.HearingPlan.meeting_id).where(m.HearingPlan.matter_id == matter.id, m.HearingPlan.started_at.is_not(None))  # A hearing can start before its calendar time.
    for x in db.scalars(select(M).where(M.matter_id == matter.id, M.archived_at.is_(None), M.status != "cancelled", or_(M.starts_at < arrived + timedelta(hours=1), M.id.in_(ran))).order_by(M.starts_at.desc()).limit(50)):
        signs, strong = [], 0
        link = re.search(r"19(?::|%3a)meeting_[\w-]+", x.join_url or "", re.I)
        if str(x.id) in text.lower() or (link and link.group(0).lower() in text.lower()):
            signs.append("It names this meeting")
            strong += 2
        day = x.starts_at.astimezone(zone()).date().isoformat()
        if day in dates:
            signs.append("It shows the date of this meeting")
            strong += 1
        event = db.get(m.CalendarEvent, x.calendar_event_id) if x.calendar_event_id else None
        known = {w for name in [*people, *(event.attendees if event else []), x.organiser or ""] for w in re.findall(r"[a-z]{3,}", name.split("@")[0].lower())}
        if len(voices & known) >= 2:
            signs.append("The speakers take part in this meeting or case")
            strong += 1
        plan = db.scalar(select(m.HearingPlan).where(m.HearingPlan.meeting_id == x.id))
        script = db.get(m.ScriptVersion, plan.script_id) if plan and plan.script_id else None
        if script:
            asked = [set(search.terms(b["text"])) for s in script.content["sections"] if s["kind"] == "issue" for b in s["blocks"] if b["type"] == "question"]
            asked = [q for q in asked if len(q) >= 5]
            if asked and sum(len(q & words) / len(q) >= 0.7 for q in asked) / len(asked) >= 0.4:
                signs.append("It covers the questions of this hearing")
                strong += 1
        has = db.scalar(select(m.TranscriptVersion.id).where(m.TranscriptVersion.meeting_id == x.id, m.TranscriptVersion.origin != "live").limit(1)) is not None
        out.append({"meeting_id": str(x.id), "title": x.title, "starts_at": x.starts_at.isoformat(), "signs": signs, "score": strong, "has_transcript": has, "dated": day in dates})
    return sorted(out, key=lambda c: (-c["score"], c["starts_at"]))


def _certain(found: list[dict[str, Any]], dates: set[str]) -> dict[str, Any] | None:
    """Exactly one hearing fits on two independent signs, no other fits as well, and nothing is already there."""
    if not found or found[0]["score"] < 2 or found[0]["has_transcript"] or (dates and not found[0]["dated"]):
        return None
    if len(found) > 1 and found[1]["score"] >= found[0]["score"]:
        return None
    return found[0]


def _row(db: Session, matter: m.Matter, version: m.SourceVersion | None, sha: str, mark: str, title: str) -> m.TranscriptIntake | None:
    """Claim this file for this case. None when it was seen before, however it arrived."""
    T = m.TranscriptIntake
    id_ = db.scalar(insert(T).values(id=uuid.uuid4(), created_at=m.now(), updated_at=m.now(), version=1, client_id=matter.client_id, matter_id=matter.id, source_version_id=version.id if version else None, sha256=sha, words_hash=mark, title=title[:300],
                                     state="needs_choice", relation="whole", part=1, candidates=[]).on_conflict_do_nothing(index_elements=["matter_id", "sha256"]).returning(T.id))  # fmt: skip
    return db.get(T, id_) if id_ else None


def same_talk(db: Session, matter_id: uuid.UUID, mark: str, segments: list[dict[str, Any]], but: uuid.UUID | None = None) -> m.TranscriptIntake | None:
    """An earlier import with exactly these words, unless the new file adds the times that the earlier one lacked."""
    T = m.TranscriptIntake
    old = db.scalar(select(T).where(T.matter_id == matter_id, T.words_hash == mark, T.state == "imported", T.id != (but or uuid.uuid4())).limit(1))
    if old is None or old.transcript_id is None:
        return old
    had = db.scalar(select(m.TranscriptSegment.id).where(m.TranscriptSegment.transcript_id == old.transcript_id, m.TranscriptSegment.end_ms > 0).limit(1)) is not None
    return old if had or not timed(segments) else None


def consider(db: Session, matter: m.Matter, source: m.Source, version: m.SourceVersion) -> str | None:
    """Look at a document of the case. Does nothing for an ordinary document."""
    if source.provider == "generated" or (source.external_id or "").startswith(("transcript-file:", "teams:")):
        return None
    if db.scalar(select(m.SourceVersion.id).join(m.Source, m.Source.id == m.SourceVersion.source_id).where(m.SourceVersion.sha256 == version.sha256, m.Source.provider == "generated", m.Source.client_id == matter.client_id).limit(1)):
        return "generated"
    text = ingestion.full_text(db, version.id)
    segments = read(version.filename or source.title, text)
    if segments is None:
        return None
    mark = words_hash(segments)
    row = _row(db, matter, version, version.sha256, mark, source.title)
    if row is None:
        return "seen before"
    if same := same_talk(db, matter.id, mark, segments, row.id):
        row.state, row.meeting_id, row.transcript_id, row.reason = "duplicate", same.meeting_id, same.transcript_id, f"The same words as {same.title}"
        return "duplicate"
    return _match(db, matter, row, text, segments, version.retrieved_at)


def _match(db: Session, matter: m.Matter, row: m.TranscriptIntake, text: str, segments: list[dict[str, Any]], arrived: datetime) -> str:
    row.candidates = candidates(db, matter, text, segments, arrived)
    sure = _certain(row.candidates, dates_in(text))
    if sure is None:
        row.reason = _doubt(db, row, segments)
        _ask(db, matter, row)
        return "needs a choice"
    meeting = db.get(m.Meeting, uuid.UUID(sure["meeting_id"]))
    assert meeting is not None
    attach(db, row, meeting, segments, "whole", 1, None)
    row.reason = ". ".join(sure["signs"])
    return "imported"


def upload(ctx: Ctx, matter: m.Matter, filename: str, data: bytes) -> m.TranscriptIntake:
    """A transcript that was added to the case rather than to one meeting. It is matched like any other."""
    T = m.TranscriptIntake
    digest = hashlib.sha256(data).hexdigest()
    seen = ctx.db.scalar(select(T).where(T.matter_id == matter.id, T.sha256 == digest))
    if seen is not None:
        return seen
    segments, text = meetings.read_file(filename, data)
    if read(filename, text) is None:
        raise invalid("No conversation was found in that file. A transcript names its speakers or shows times", file="Not a transcript")
    mark = words_hash(segments)
    same = same_talk(ctx.db, matter.id, mark, segments)
    _, version = ingestion.add_source(ctx.db, ingestion.bytes_io(data), filename, provider="upload", external_id=f"transcript-file:{matter.id}:{digest}", kind="transcript", title=f"Original transcript: {filename}"[:500],
                                      client_id=matter.client_id, matter_id=matter.id, access_scope="matter")  # fmt: skip
    row = _row(ctx.db, matter, version, digest, mark, filename)
    assert row is not None
    if same:
        row.state, row.meeting_id, row.transcript_id, row.reason = "duplicate", same.meeting_id, same.transcript_id, f"The same words as {same.title}"
    else:
        _match(ctx.db, matter, row, text, segments, m.now())
    ctx.audit("transcript.uploaded", row)
    return row


def _doubt(db: Session, row: m.TranscriptIntake, segments: list[dict[str, Any]]) -> str:
    if not row.candidates:
        return "This case has no meeting that has taken place"
    best = row.candidates[0]
    if best["has_transcript"] and best["score"]:
        words = words_of(segments)
        for t in current(db, uuid.UUID(best["meeting_id"])):
            old = re.findall(r"[a-z0-9]+", " ".join(db.scalars(select(m.TranscriptSegment.text).where(m.TranscriptSegment.transcript_id == t.id).order_by(m.TranscriptSegment.ordinal))).lower())
            if SequenceMatcher(None, old, words, autojunk=False).quick_ratio() > 0.85 if len(old) * len(words) < 5e7 else False:
                return "The best match already has a transcript with nearly the same words. This may be a corrected version"
        return "The best match already has a transcript. This may be a further part"
    return "The content does not point to one hearing with enough certainty"


def _ask(db: Session, matter: m.Matter, row: m.TranscriptIntake) -> None:
    from ..jobs import notify

    user = matter.owner_id or db.scalar(select(m.User.id).where(m.User.role == "owner", m.User.is_active).limit(1))
    if user:
        notify(db, user, "hearing", f"Choose the hearing for a transcript in {matter.reference}", f"/matters/{matter.id}?tab=documents", f"intake:{row.id}", matter.client_id)
    emit(db, "case", {"id": str(matter.id)}, matter.client_id, matter.id)


def attach(db: Session, row: m.TranscriptIntake, meeting: m.Meeting, segments: list[dict[str, Any]], relation: str, part: int, author: uuid.UUID | None) -> m.TranscriptVersion:
    parent = None
    if relation == "corrected":
        parent = next((t for t in current(db, meeting.id) if part_of(db, t) == part), None)
        if parent is None:
            raise conflict("nothing_to_correct", "There is no earlier transcript for that part")
    version = meetings.save_transcript(db, meeting, segments, origin="import", source_version_id=row.source_version_id, parent_id=parent.id if parent else None, is_verbatim=True, note=f"Imported from {row.title}"[:300], author_id=author)
    row.state, row.meeting_id, row.relation, row.part, row.transcript_id = "imported", meeting.id, relation, part, version.id
    meeting.transcript_state = "available"
    db.flush()
    meetings.publish_as_source(db, meeting, version, part)
    emit(db, "meeting", {"id": str(meeting.id), "transcript": "available"}, meeting.client_id, meeting.matter_id)
    return version


def choose(ctx: Ctx, row: m.TranscriptIntake, meeting_id: uuid.UUID | None, relation: str, part: int) -> m.TranscriptIntake:
    """A person says which hearing a file belongs to, or that it is none."""
    if row.state not in ("needs_choice", "duplicate"):
        raise conflict("already_decided", "This transcript was already dealt with")
    if meeting_id is None:
        row.state = "dismissed"
        ctx.audit("transcript.dismissed", row)
        return row
    meeting = ctx.get(m.Meeting, meeting_id, lock=True)
    if meeting.matter_id != row.matter_id:
        raise conflict("different_case", "That meeting belongs to another case")
    version = ctx.get(m.SourceVersion, row.source_version_id) if row.source_version_id else None
    source = ctx.db.get(m.Source, version.source_id) if version else None
    from . import citations

    if version is None or source is None or not citations.allowed(ctx.db, row.matter_id, source):
        raise conflict("withdrawn", "This case may no longer use that file")
    if version.extraction_status in ("pending", "processing"):
        segments = read(version.filename, meetings.read_file(version.filename, storage.read(version.pointer, version.size))[1])
    else:
        segments = read(version.filename or source.title, ingestion.full_text(ctx.db, version.id))
    if segments is None:
        raise conflict("not_a_transcript", "No conversation could be read in that file")
    attach(ctx.db, row, meeting, segments, relation, part, ctx.user.id)
    ctx.audit("transcript.imported", row, details={"relation": relation, "part": part})
    return row


def note(db: Session, meeting: m.Meeting, version: m.TranscriptVersion, sha: str, segments: list[dict[str, Any]], title: str) -> None:
    """A transcript that was uploaded to a meeting, or fetched from Teams, is remembered in the same place."""
    if meeting.matter_id is None:
        return
    matter = db.get(m.Matter, meeting.matter_id)
    assert matter is not None
    row = _row(db, matter, None, sha, words_hash(segments), title) or db.scalar(select(m.TranscriptIntake).where(m.TranscriptIntake.matter_id == matter.id, m.TranscriptIntake.sha256 == sha))
    assert row is not None
    row.state, row.meeting_id, row.transcript_id, row.source_version_id = "imported", meeting.id, version.id, version.source_version_id


# --- Which transcripts of a meeting are in use ---------------------------------------------------------------------
def part_of(db: Session, t: m.TranscriptVersion) -> int:
    """The part that a transcript, or the one it corrects, was imported as."""
    at: m.TranscriptVersion | None = t
    while at is not None:
        part = db.scalar(select(m.TranscriptIntake.part).where(m.TranscriptIntake.transcript_id == at.id, m.TranscriptIntake.state == "imported").limit(1))
        if part:
            return part
        at = db.get(m.TranscriptVersion, at.parent_id) if at.parent_id else None
    return 1


def current(db: Session, meeting_id: uuid.UUID) -> list[m.TranscriptVersion]:
    """The newest version of each part, in order. Without parts, the newest transcript, as it always was."""
    T = m.TranscriptVersion
    rows = list(db.scalars(select(T).where(T.meeting_id == meeting_id).order_by(T.number)))
    rows = [t for t in rows if t.origin != "live"] or rows
    if not rows:
        return []
    several = db.scalar(select(m.TranscriptIntake.id).where(m.TranscriptIntake.meeting_id == meeting_id, m.TranscriptIntake.state == "imported", m.TranscriptIntake.part > 1).limit(1))
    if several is None:
        return rows[-1:]
    newest: dict[int, m.TranscriptVersion] = {}
    for t in rows:
        newest[part_of(db, t)] = t
    return [newest[k] for k in sorted(newest)]


def script_in_use(db: Session, meeting_id: uuid.UUID) -> m.ScriptVersion | None:
    plan = db.scalar(select(m.HearingPlan).where(m.HearingPlan.meeting_id == meeting_id))
    return db.get(m.ScriptVersion, plan.script_id) if plan and plan.script_id else None


