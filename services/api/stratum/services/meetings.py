from __future__ import annotations

import hashlib
import tempfile
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import models as m
from .. import storage
from ..ai import gpu, registry
from ..config import get_settings
from ..context import Ctx
from ..converter import runner
from ..converter.core import DOCX, ConversionError, decode
from ..errors import ApiError, conflict, invalid
from ..events import emit
from ..jobs import Permanent, enqueue, heartbeat, job
from . import hearing_records, ingestion, transcribe, transcript_intake, transcripts

CHECKLISTS: dict[str, list[str]] = {
    "investigation_interview": [
        "Terms of reference and scope confirmed", "Invitation sent with purpose and reasonable notice", "Companion arrangements checked against policy",
        "Adjustments asked about and arranged", "Relevant documents ready", "Confidentiality explained", "Note-taking and any recording explained",
    ],
    "hearing": [
        "Written notice checked: allegations, possible outcomes, date and place", "Evidence disclosed to the employee in good time", "Right to be accompanied confirmed",
        "Adjustments asked about and arranged", "Chair's independence and conflicts checked", "Witness arrangements confirmed", "Note taker arranged",
        "Time set aside for an adjournment before any decision", "Appeal information ready",
    ],
    "appeal": ["Grounds of appeal received", "Appeal chair not involved in the original decision", "Right to be accompanied confirmed", "Original decision and evidence reviewed", "Adjustments asked about and arranged"],
    "mediation": ["Both parties agree to take part", "Ground rules shared", "Confidentiality terms agreed", "Separate rooms arranged if needed"],
    "client_review": ["Previous actions reviewed", "Open matters summarised", "Commitments checked"],
    "general": ["Purpose and agenda agreed", "Relevant documents ready"],
}  # fmt: skip


def new_checklist(kind: str) -> list[dict[str, Any]]:
    """Prompts for the consultant to confirm. What applies depends on policy and the facts."""
    return [{"text": t, "state": "open"} for t in CHECKLISTS.get(kind, CHECKLISTS["general"])]


def require_capture(meeting: m.Meeting) -> None:
    if meeting.capture_mode == "none":
        raise conflict("capture_off", "Recording is switched off for this meeting")
    if meeting.capture_permission != "granted":
        raise conflict("permission_missing", "Confirm that participants were told and permission was given before recording")


# --- Resumable recording upload ----------------------------------------------------------------------------------
def received(db: Session, recording_id: uuid.UUID) -> list[int]:
    return list(db.scalars(select(m.RecordingChunk.sequence).where(m.RecordingChunk.recording_id == recording_id).order_by(m.RecordingChunk.sequence)))


def put_chunk(ctx: Ctx, rec: m.Recording, sequence: int, data: bytes, sha256: str) -> None:
    if rec.status != "uploading":
        raise conflict("upload_closed", "This recording is already complete")
    if hashlib.sha256(data).hexdigest() != sha256.lower():
        raise invalid("The chunk was damaged in transfer. Send it again", sha256="Checksum mismatch")
    old = ctx.db.scalar(select(m.RecordingChunk).where(m.RecordingChunk.recording_id == rec.id, m.RecordingChunk.sequence == sequence))
    if old:
        if old.sha256 != sha256.lower():
            raise conflict("chunk_conflict", "A different chunk with this number was already received")
        return
    total = ctx.db.scalar(select(func.coalesce(func.sum(m.RecordingChunk.size), 0)).where(m.RecordingChunk.recording_id == rec.id)) or 0
    if total + len(data) > get_settings().max_recording_bytes:
        raise ApiError(422, "too_large", "The recording is larger than the allowed size")
    blob = storage.put_bytes(data)
    ctx.db.add(m.RecordingChunk(recording_id=rec.id, sequence=sequence, sha256=blob.sha256, size=blob.size, pointer=blob.pointer))


class _Joined:
    """Read chunks as one stream without loading the recording into memory."""

    def __init__(self, chunks: list[m.RecordingChunk]):
        self.parts = (piece for c in chunks for piece in storage.stream(c.pointer, c.size))
        self.buffer = b""

    def read(self, n: int = -1) -> bytes:
        while n < 0 or len(self.buffer) < n:
            piece = next(self.parts, None)
            if piece is None:
                break
            self.buffer += piece
        out, self.buffer = (self.buffer, b"") if n < 0 else (self.buffer[:n], self.buffer[n:])
        return out


def complete(ctx: Ctx, rec: m.Recording, total_chunks: int, sha256: str) -> m.Recording:
    """Join, check the whole-file checksum, and store the immutable original. The client deletes its spool only after this."""
    db = ctx.db
    if rec.status == "verified":
        if rec.expected_sha256 != sha256.lower():
            raise conflict("checksum_conflict", "This recording was completed with a different checksum")
        return rec
    have = received(db, rec.id)
    missing = sorted(set(range(total_chunks)) - set(have))
    if missing or len(have) != total_chunks:
        raise ApiError(409, "chunks_missing", "Some parts have not arrived yet", {"missing": ",".join(map(str, missing[:200]))})
    chunks = list(db.scalars(select(m.RecordingChunk).where(m.RecordingChunk.recording_id == rec.id).order_by(m.RecordingChunk.sequence)))
    size = sum(c.size for c in chunks)
    meeting = db.get(m.Meeting, rec.meeting_id)
    assert meeting is not None
    joined: Any = _Joined(chunks)
    source, version = ingestion.add_source(
        db, joined, rec.filename, title=f"{meeting.title} ({rec.track})", provider="recording", external_id=f"recording:{rec.id}", kind="audio",
        client_id=rec.client_id, matter_id=meeting.matter_id, access_scope="matter" if meeting.matter_id else "client", mime=rec.mime, size_hint=size, process=False,
    )  # fmt: skip
    if version.sha256 != sha256.lower():
        storage.delete(version.pointer)
        raise ApiError(422, "checksum_mismatch", "The recording does not match its checksum. Keep the local copy and upload again", {"sha256": "Mismatch"})
    version.scan_status = "pending"
    if meeting.matter_id:
        ingestion.link_matter(db, source, db.get(m.Matter, meeting.matter_id))  # type: ignore[arg-type]
    rec.status, rec.source_version_id, rec.expected_sha256 = "verified", version.id, version.sha256
    pointers = [c.pointer for c in chunks]
    for c in chunks:
        db.delete(c)
    ctx.audit("recording.verified", rec, details={"sha256": version.sha256, "size": version.size})
    enqueue(db, "ingest.process", {"version_id": str(version.id)}, client_id=rec.client_id, idempotency_key=f"ingest:{version.id}", priority="post_meeting")
    enqueue(db, "meeting.transcribe", {"recording_id": str(rec.id)}, client_id=rec.client_id, matter_id=meeting.matter_id, priority="post_meeting", idempotency_key=f"transcribe:{rec.id}", max_attempts=3)
    emit(db, "meeting", {"id": str(meeting.id), "recording": "verified"}, meeting.client_id, meeting.matter_id)
    db.commit()
    for p in pointers:  # Only after the joined original is safely committed.
        storage.delete(p)
    return rec


# --- Transcript versions ----------------------------------------------------------------------------------------
def next_number(db: Session, meeting_id: uuid.UUID) -> int:
    db.execute(select(m.Meeting.id).where(m.Meeting.id == meeting_id).with_for_update())
    return (db.scalar(select(func.max(m.TranscriptVersion.number)).where(m.TranscriptVersion.meeting_id == meeting_id)) or 0) + 1


def speaker_for(db: Session, meeting: m.Meeting, label: str) -> m.Speaker:
    row = db.scalar(select(m.Speaker).where(m.Speaker.meeting_id == meeting.id, m.Speaker.label == label))
    if row is None:
        row = m.Speaker(client_id=meeting.client_id, meeting_id=meeting.id, label=label[:100])
        db.add(row)
        db.flush()
    return row


def save_transcript(db: Session, meeting: m.Meeting, segments: list[dict[str, Any]], **fields: Any) -> m.TranscriptVersion:
    version = m.TranscriptVersion(client_id=meeting.client_id, meeting_id=meeting.id, number=next_number(db, meeting.id), **fields)
    db.add(version)
    db.flush()
    for i, s in enumerate(segments):
        speaker_id = s.get("speaker_id") or (speaker_for(db, meeting, s["speaker"]).id if s.get("speaker") else None)
        db.add(m.TranscriptSegment(client_id=meeting.client_id, transcript_id=version.id, ordinal=i, start_ms=s["start_ms"], end_ms=s["end_ms"], speaker_id=speaker_id,
                                   text=s["text"], confidence=s.get("confidence"), flag=s.get("flag")))  # fmt: skip
    db.flush()
    return version


def label_of(speaker: m.Speaker | None) -> str:
    """An unknown speaker stays unknown until a person confirms a name."""
    if speaker is None:
        return "Unknown speaker"
    return speaker.display_name if speaker.confirmed and speaker.display_name else f"{speaker.label} (unconfirmed)"


def publish_as_source(db: Session, meeting: m.Meeting, version: m.TranscriptVersion, part: int = 1) -> m.SourceVersion:
    """Index a transcript version so evidence links can cite its time and words."""
    names = {s.id: label_of(s) for s in db.scalars(select(m.Speaker).where(m.Speaker.meeting_id == meeting.id))}
    segments = db.scalars(select(m.TranscriptSegment).where(m.TranscriptSegment.transcript_id == version.id).order_by(m.TranscriptSegment.ordinal)).all()
    pages: list[dict[str, Any]] = []
    text: list[str] = []
    for s in segments:
        line = f"[{clock(s.start_ms)}] {names.get(s.speaker_id, 'Unknown speaker') if s.speaker_id else 'Unknown speaker'}: {s.text}"
        text.append(line)
        if pages and s.end_ms - pages[-1]["start_ms"] < 90_000 and len(pages[-1]["text"]) + len(line) < 1100:
            pages[-1]["text"] += "\n" + line
            pages[-1]["end_ms"] = s.end_ms
        else:
            pages.append({"page": None, "text": line, "start_ms": s.start_ms, "end_ms": s.end_ms})
    external = f"transcript:{meeting.id}" + (f":{part}" if part > 1 else "")
    source = db.scalar(select(m.Source).where(m.Source.provider == "generated", m.Source.external_id == external))
    if source is None:
        source = m.Source(provider="generated", external_id=external, title=f"Transcript{f', part {part}' if part > 1 else ''}: {meeting.title}"[:500], kind="transcript", client_id=meeting.client_id,
                          matter_id=meeting.matter_id, access_scope="matter" if meeting.matter_id else "client")  # fmt: skip
        db.add(source)
        db.flush()
        if meeting.matter_id:
            ingestion.link_matter(db, source, db.get(m.Matter, meeting.matter_id))  # type: ignore[arg-type]
    body = "\n".join([f"Transcript version {version.number}", *text]).encode()
    stored, created = ingestion.add_version(db, source, ingestion.bytes_io(body), f"transcript-v{version.number}.txt", mime="text/plain", trusted=True, process=False, derived_from=version.source_version_id)
    if created:
        ingestion.store_chunks(db, stored, pages)
    hearing_records.arrived(db, meeting, version)
    return stored


def clock(ms: int) -> str:
    s = ms // 1000
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def read_file(filename: str, data: bytes) -> tuple[list[dict[str, Any]], str]:
    """The segments of a transcript file, and its text."""
    mime = ingestion.detect(filename, data[:4096])
    if mime == DOCX:
        with tempfile.NamedTemporaryFile(dir=storage.temp_dir(), suffix=".docx") as fh:
            fh.write(data)
            fh.flush()
            try:
                text = "\n".join(p["text"] for p in runner.extract(Path(fh.name), mime))
            except ConversionError as exc:
                raise invalid(str(exc), file="Could not be read") from exc
    elif mime.startswith("text/"):
        text = decode(data)
    else:
        raise invalid("Import a VTT, SRT, TXT or DOCX transcript", file="Not a transcript")
    return transcripts.parse(filename, text), text


def import_transcript(db: Session, meeting: m.Meeting, filename: str, data: bytes, origin: str = "import", external_id: str | None = None) -> m.TranscriptVersion | None:
    """Import a transcript file once. Importing the same file again returns None."""
    digest = hashlib.sha256(data).hexdigest()
    external = external_id or f"transcript-file:{meeting.id}:{digest}"
    if db.scalar(select(m.Source.id).where(m.Source.external_id == external)):
        return None
    segments, text = read_file(filename, data)
    if transcript_intake.GENERATED.lower() in text.lower():
        raise invalid("This is a hearing record that Stratum made, not a transcript", file="Not a transcript")
    if meeting.matter_id and (same := transcript_intake.same_talk(db, meeting.matter_id, transcript_intake.words_hash(segments), segments)) and same.meeting_id == meeting.id:
        return None
    _, original = ingestion.add_source(
        db, ingestion.bytes_io(data), filename, provider="microsoft" if origin == "microsoft" else "upload", external_id=external, kind="transcript",
        title=f"Original transcript: {filename}"[:500], client_id=meeting.client_id, matter_id=meeting.matter_id, access_scope="matter" if meeting.matter_id else "client",
    )  # fmt: skip
    version = save_transcript(db, meeting, segments, origin=origin, source_version_id=original.id, is_verbatim=True, note=f"Imported from {filename}"[:300])
    meeting.transcript_state = "available"
    transcript_intake.note(db, meeting, version, digest, segments, filename)
    publish_as_source(db, meeting, version)
    emit(db, "meeting", {"id": str(meeting.id), "transcript": "available"}, meeting.client_id, meeting.matter_id)
    return version


def correct(ctx: Ctx, base: m.TranscriptVersion, edits: list[dict[str, Any]], note: str) -> m.TranscriptVersion:
    """Apply corrections as a new version. The earlier version stays unchanged."""
    db = ctx.db
    meeting = ctx.get(m.Meeting, base.meeting_id)
    latest = db.scalar(select(func.max(m.TranscriptVersion.number)).where(m.TranscriptVersion.meeting_id == meeting.id))
    parts = transcript_intake.current(db, meeting.id)
    if base.number != latest and not (len(parts) > 1 and base.id in {t.id for t in parts}):
        raise conflict("newer_version", "A newer transcript version exists. Correct that one")
    changes = {e["ordinal"]: e for e in edits}
    rows = db.scalars(select(m.TranscriptSegment).where(m.TranscriptSegment.transcript_id == base.id).order_by(m.TranscriptSegment.ordinal)).all()
    if set(changes) - {r.ordinal for r in rows}:
        raise invalid("A corrected line does not exist", segments="Unknown line")
    speakers = {s.id for s in db.scalars(select(m.Speaker).where(m.Speaker.meeting_id == meeting.id))}
    out = []
    for r in rows:
        e = changes.get(r.ordinal, {})
        sid = e.get("speaker_id", r.speaker_id)
        if sid is not None and sid not in speakers:
            raise invalid("That speaker is not part of this meeting", speaker_id="Unknown")
        out.append({"start_ms": r.start_ms, "end_ms": r.end_ms, "speaker_id": sid, "text": e.get("text") or r.text, "confidence": None if "text" in e else r.confidence, "flag": e.get("flag", r.flag)})
    version = save_transcript(db, meeting, out, origin="correction", parent_id=base.id, recording_id=base.recording_id, source_version_id=base.source_version_id,
                              is_verbatim=base.is_verbatim, model=base.model, language=base.language, note=note, author_id=ctx.user.id)  # fmt: skip
    publish_as_source(db, meeting, version, transcript_intake.part_of(db, version))
    return version


# --- Post-meeting jobs ------------------------------------------------------------------------------------------
@job("meeting.transcribe", "gpu")
def transcribe_recording(db: Session, row: m.Job) -> dict[str, Any]:
    rec = db.get(m.Recording, uuid.UUID(row.payload["recording_id"]))
    if rec is None or rec.source_version_id is None:
        raise Permanent("The recording is not complete")
    if db.scalar(select(m.TranscriptVersion.id).where(m.TranscriptVersion.recording_id == rec.id, m.TranscriptVersion.origin == "model").limit(1)) and not row.payload.get("again"):
        return {"skipped": "already transcribed"}
    meeting, original = db.get(m.Meeting, rec.meeting_id), db.get(m.SourceVersion, rec.source_version_id)
    assert meeting is not None and original is not None
    path = storage.materialise(original.pointer, original.size, Path(original.filename).suffix)
    derived = path.with_suffix(".norm.flac")
    try:
        info = transcribe.probe(path)
        rec.duration_ms, rec.sample_rate, rec.channels = info["duration_ms"], info["sample_rate"], info["channels"]
        transcribe.normalise(path, derived)
        if rec.normalised_version_id is None:
            with derived.open("rb") as fh:
                _, version = ingestion.add_source(
                    db, fh, f"{rec.track}-normalised.flac", provider="generated", external_id=f"normalised:{rec.id}", kind="audio", client_id=rec.client_id,
                    title=f"{meeting.title} ({rec.track}, for transcription)", matter_id=meeting.matter_id, access_scope="matter" if meeting.matter_id else "client",
                    mime="audio/flac", derived_from=original.id, trusted=True, process=False,
                )  # fmt: skip
                rec.normalised_version_id = version.id
        db.commit()
        with gpu.lease(db, f"job:{row.id}", "transcription", speech := registry.speech_model(db)):
            try:
                result = transcribe.run(derived, speech)
            finally:
                if get_settings().gpu_enabled:
                    transcribe.unload()
        heartbeat(db, row)
        # The two capture tracks are separate, so a track name is a fact about the device, not about who spoke.
        label = {"microphone": "Microphone", "loopback": "Meeting audio"}.get(rec.track)
        for s in result["segments"]:
            s["speaker"] = label
        version_row = save_transcript(db, meeting, result["segments"], origin="model", recording_id=rec.id, source_version_id=original.id, model=f"{result['model']} ({result['device']}, {result['compute_type']})", language=result["language"])
        meeting.transcript_state = "available"
        if result["segments"]:
            publish_as_source(db, meeting, version_row)
        emit(db, "meeting", {"id": str(meeting.id), "transcript": "available"}, meeting.client_id, meeting.matter_id)
        return {"segments": len(result["segments"]), "real_time_factor": result["real_time_factor"], "device": result["device"]}
    finally:
        path.unlink(missing_ok=True)
        derived.unlink(missing_ok=True)


@job("meeting.live_chunk", "gpu")
def live_chunk(db: Session, row: m.Job) -> dict[str, Any]:
    """Transcribe the newest self-contained WAV piece for the private panel. The recording itself is unaffected."""
    from ..jobs import Defer

    meeting = db.get(m.Meeting, uuid.UUID(row.payload["meeting_id"]))
    pointer = row.payload["pointer"]
    if meeting is None:
        storage.delete(pointer)
        return {"skipped": True}
    path = storage.materialise(pointer, row.payload["size"], ".wav")
    try:
        with gpu.lease(db, f"job:{row.id}", "transcription", speech := registry.speech_model(db)):
            result = transcribe.run(path, speech)
    except Defer:
        if (m.now() - row.created_at).total_seconds() > 60:
            storage.delete(pointer)
            emit(db, "live", {"meeting_id": str(meeting.id), "state": "degraded", "reason": "The processor is busy. Audio is still being recorded"}, meeting.client_id, meeting.matter_id)
            return {"degraded": True}
        raise
    finally:
        path.unlink(missing_ok=True)
    storage.delete(pointer)  # A temporary copy: the full recording is kept separately.
    offset = int(row.payload["offset_ms"])
    for s in result["segments"]:
        s["start_ms"] += offset
        s["end_ms"] += offset
    row.checkpoint = {"segments": result["segments"], "track": row.payload["track"]}
    late = (m.now() - row.created_at).total_seconds()
    emit(db, "live", {"meeting_id": str(meeting.id), "state": "degraded" if late > 30 else "live", "job_id": str(row.id), "delay_s": round(late, 1)}, meeting.client_id, meeting.matter_id)
    return {"segments": len(result["segments"])}


def live_view(db: Session, meeting: m.Meeting) -> dict[str, Any]:
    rows = db.scalars(select(m.Job).where(m.Job.kind == "meeting.live_chunk", m.Job.payload["meeting_id"].astext == str(meeting.id)).order_by(m.Job.created_at)).all()
    segments = [{**s, "track": r.checkpoint.get("track")} for r in rows for s in r.checkpoint.get("segments", [])]
    waiting = [r for r in rows if r.status in ("queued", "running")]
    delay = (m.now() - waiting[0].created_at).total_seconds() if waiting else 0
    lost = sum(1 for r in rows if r.status == "dead" or r.result.get("degraded"))
    return {"segments": sorted(segments, key=lambda s: s["start_ms"]), "waiting": len(waiting), "delay_s": round(delay, 1), "not_transcribed": lost}


# --- Preparation ------------------------------------------------------------------------------------------------
RECENT = 10


def _on_file(db: Session, meeting: m.Meeting) -> dict[str, Any]:
    """Earlier meetings, open actions, correspondence and documents. For a meeting about a matter, only that matter's. For any other, only what the client has outside its matters, so that one matter never shows in another's pack."""
    mid = meeting.matter_id
    mine = lambda M: (M.client_id == meeting.client_id, M.matter_id == mid if mid else M.matter_id.is_(None), M.archived_at.is_(None))  # noqa: E731
    M, T, C, E, D, S, V = m.Meeting, m.Task, m.Commitment, m.Email, m.Document, m.Source, m.SourceVersion  # noqa: N806
    filed = select(m.MatterEmail.email_id).where(m.MatterEmail.matter_id == mid) if mid else select(m.MatterEmail.email_id)
    where = (or_(E.matter_id == mid, E.id.in_(filed)),) if mid else (E.matter_id.is_(None), E.id.not_in(filed))
    linked = select(m.MatterSource.source_id).where(m.MatterSource.matter_id == mid) if mid else select(m.MatterSource.source_id)
    files = db.scalars(select(S).where(S.client_id == meeting.client_id, S.id.in_(linked) if mid else S.id.not_in(linked) & S.matter_id.is_(None), S.kind.in_(("document", "attachment")), S.provider != "generated",
                                       S.state != "purged", S.archived_at.is_(None)).order_by(S.created_at.desc()).limit(RECENT)).all()  # fmt: skip
    latest = {v.source_id: v for v in db.scalars(select(V).where(V.source_id.in_([f.id for f in files])).order_by(V.number))}
    return {
        "scope": "matter" if mid else "client",
        "meetings": [{"id": str(x.id), "title": x.title, "starts_at": x.starts_at.isoformat(), "status": x.status, "has_minutes": bool(x.minutes), "has_transcript": x.transcript_state == "available"}
                     for x in db.scalars(select(M).where(*mine(M), M.id != meeting.id, M.starts_at < meeting.starts_at, M.status != "cancelled").order_by(M.starts_at.desc()).limit(RECENT))],
        "tasks": [{"id": str(t.id), "title": t.title, "state": t.state, "due_at": t.due_at.isoformat() if t.due_at else None, "waiting_for": t.waiting_for} for t in db.scalars(select(T).where(*mine(T), T.state.in_(("open", "waiting"))).order_by(T.due_at.nulls_last()))],
        "commitments": [{"id": str(c.id), "text": c.text, "direction": c.direction, "due_at": c.due_at.isoformat() if c.due_at else None} for c in db.scalars(select(C).where(*mine(C), C.state == "open").order_by(C.due_at.nulls_last()))],
        "emails": [{"id": str(e.id), "subject": e.subject, "last_message_at": e.last_message_at.isoformat(), "channel": e.channel, "status": e.status}
                   for e in db.scalars(select(E).where(E.client_id == meeting.client_id, *where, E.archived_at.is_(None)).order_by(E.last_message_at.desc()).limit(RECENT))],
        "documents": [{"id": str(d.id), "title": d.title, "status": d.status} for d in db.scalars(select(D).where(*mine(D)).order_by(D.updated_at.desc()).limit(RECENT))],
        "files": [{"id": str(f.id), "title": f.title, "source_version_id": str(latest[f.id].id)} for f in files if f.id in latest],
    }  # fmt: skip


def prepare(db: Session, meeting: m.Meeting) -> m.PrepPack:
    """Collect facts already on file. Every entry carries the record it came from; nothing here is generated."""
    content: dict[str, Any] = {"generated_at": m.now().isoformat(), "matter": None, "chronology": [], "allegations": [], "evidence": [], "gaps": [], "policies": [], "tasks": [], "deadlines": [], "terms": None}
    content |= _on_file(db, meeting)
    client = db.get(m.Client, meeting.client_id)
    assert client is not None
    content["client"] = {"name": client.name, "communication_preferences": client.communication_preferences}
    mid = meeting.matter_id
    if mid:
        matter = db.get(m.Matter, mid)
        assert matter is not None
        content["matter"] = {"reference": matter.reference, "title": matter.title, "stage": matter.stage, "next_action": matter.next_action}
        a = db.scalar(select(m.Assignment).where(m.Assignment.matter_id == mid))
        if a:
            content["terms"] = {"role": a.role, "terms_of_reference": a.terms_of_reference, "in_scope": a.in_scope, "out_of_scope": a.out_of_scope, "approved": a.terms_approved_at is not None, "conflict_status": a.conflict_status}
        E = m.ChronologyEvent
        old = select(E.supersedes_id).where(E.supersedes_id.is_not(None), E.matter_id == mid)
        content["chronology"] = [
            {"id": str(e.id), "at": e.occurred_at.isoformat(), "text": e.text, "verification": e.verification, "source_version_id": str(e.source_version_id) if e.source_version_id else None}
            for e in db.scalars(select(E).where(E.matter_id == mid, E.id.not_in(old)).order_by(E.occurred_at.desc()).limit(40))
        ][::-1]
        links = db.scalars(select(m.EvidenceLink).where(m.EvidenceLink.matter_id == mid, m.EvidenceLink.archived_at.is_(None))).all()
        for x in db.scalars(select(m.Allegation).where(m.Allegation.matter_id == mid, m.Allegation.archived_at.is_(None)).order_by(m.Allegation.number)):
            mine = [k for k in links if k.allegation_id == x.id]
            content["allegations"].append({"id": str(x.id), "number": x.number, "text": x.text, "supports": sum(k.relation == "supports" for k in mine), "contradicts": sum(k.relation == "contradicts" for k in mine)})
            if not mine:
                content["gaps"].append({"text": f"No evidence is linked to allegation {x.number}", "record": str(x.id)})
        content["evidence"] = [{"id": str(k.id), "allegation_id": str(k.allegation_id), "relation": k.relation, "quote": k.quote, "source_version_id": str(k.source_version_id), "locator": k.locator} for k in links[:60]]
        content["gaps"] += [{"text": g.description, "record": str(g.id)} for g in db.scalars(select(m.EvidenceGap).where(m.EvidenceGap.matter_id == mid, m.EvidenceGap.state == "open", m.EvidenceGap.kind != "not_applicable"))]
        content["deadlines"] = [{"id": str(d.id), "title": d.title, "due_at": d.due_at.isoformat(), "basis": d.basis, "verified": d.verified_at is not None} for d in db.scalars(select(m.Deadline).where(m.Deadline.matter_id == mid, m.Deadline.state == "open", m.Deadline.archived_at.is_(None)).order_by(m.Deadline.due_at))]
    day = meeting.starts_at.date()
    for v, p in db.execute(select(m.ClientPolicyVersion, m.ClientPolicy).join(m.ClientPolicy, m.ClientPolicy.id == m.ClientPolicyVersion.policy_id).where(
        m.ClientPolicyVersion.client_id == meeting.client_id, m.ClientPolicyVersion.effective_from <= day, m.ClientPolicyVersion.approved_at.is_not(None),
        (m.ClientPolicyVersion.effective_to.is_(None)) | (m.ClientPolicyVersion.effective_to >= day), m.ClientPolicyVersion.archived_at.is_(None),
    )):  # fmt: skip
        content["policies"].append({"title": p.title, "version": v.number, "source_version_id": str(v.source_version_id)})
    pack = m.PrepPack(client_id=meeting.client_id, meeting_id=meeting.id, content=content)
    db.add(pack)
    if not meeting.checklist:
        meeting.checklist = new_checklist(meeting.meeting_type)
    if meeting.status == "planned":
        meeting.status = "prepared"
    db.flush()
    return pack


@job("meeting.prepare", "interactive")
def prepare_job(db: Session, row: m.Job) -> dict[str, Any]:
    meeting = db.get(m.Meeting, uuid.UUID(row.payload["meeting_id"]))
    if meeting is None or meeting.status in ("cancelled", "completed"):
        return {"skipped": True}
    return {"pack_id": str(prepare(db, meeting).id)}


def cross_meeting(ctx: Ctx, matter_id: uuid.UUID) -> dict[str, Any]:
    """Who said what across a matter's meetings, from linked transcript evidence only."""
    ctx.get(m.Matter, matter_id)
    meetings = ctx.all(m.Meeting, m.Meeting.matter_id == matter_id, m.Meeting.archived_at.is_(None), order=m.Meeting.starts_at)
    allegations = ctx.all(m.Allegation, m.Allegation.matter_id == matter_id, m.Allegation.archived_at.is_(None), order=m.Allegation.number)
    by_source = {}
    for s in ctx.db.scalars(select(m.Source).where(m.Source.matter_id == matter_id, m.Source.kind == "transcript", m.Source.provider == "generated")):
        by_source[s.id] = s.external_id.split(":", 1)[1] if s.external_id else ""
    rows = ctx.db.execute(
        select(m.EvidenceLink, m.SourceVersion.source_id).join(m.SourceVersion, m.SourceVersion.id == m.EvidenceLink.source_version_id)
        .where(m.EvidenceLink.matter_id == matter_id, m.EvidenceLink.archived_at.is_(None))
    ).all()  # fmt: skip
    cells: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for link, source_id in rows:
        if source_id in by_source:
            cells.setdefault(str(link.allegation_id), {}).setdefault(by_source[source_id], []).append(
                {"id": str(link.id), "relation": link.relation, "quote": link.quote, "start_ms": link.locator.get("start_ms"), "participant_id": str(link.participant_id) if link.participant_id else None}
            )
    return {
        "meetings": [{"id": str(x.id), "title": x.title, "starts_at": x.starts_at.isoformat(), "transcript_state": x.transcript_state} for x in meetings],
        "rows": [{"allegation": {"id": str(a.id), "number": a.number, "text": a.text}, "cells": cells.get(str(a.id), {})} for a in allegations],
    }
