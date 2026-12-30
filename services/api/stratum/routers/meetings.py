from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Header, Query, Request, UploadFile
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import select
from starlette.requests import ClientDisconnect

from .. import models as m
from .. import storage
from ..ai import benchmark, runner
from ..config import get_settings
from ..context import Context, Ctx
from ..crud import Resource, read_schema
from ..errors import ApiError, conflict, invalid
from ..jobs import enqueue
from ..services import calendar_view, ingestion, meetings, reports

router = APIRouter()
RecordingOut = read_schema(m.Recording)
TranscriptOut = read_schema(m.TranscriptVersion)
SpeakerOut = read_schema(m.Speaker)
BookmarkOut = read_schema(m.MeetingBookmark)
MeetingOut = read_schema(m.Meeting, name="MeetingDetail")
CalendarOut = read_schema(m.CalendarEvent)
AiJobRef = read_schema(m.AiJob, name="AiJobRef", exclude=["redacted_context"])


def _new(ctx: Ctx, x: m.Meeting) -> None:
    if x.ends_at and x.ends_at <= x.starts_at:
        raise invalid("The meeting ends before it starts", ends_at="Before the start")
    x.checklist = meetings.new_checklist(x.meeting_type or "general")


def _edit(ctx: Ctx, x: m.Meeting, changes: dict[str, Any]) -> None:
    if changes.get("capture_permission") == "granted" and not (changes.get("permission_note") or x.permission_note):
        raise invalid("Record how participants were told and who agreed", permission_note="Required")
    if "matter_id" in changes and ctx.db.scalar(select(m.Recording.id).where(m.Recording.meeting_id == x.id).limit(1)):
        raise conflict("has_recordings", "Recordings are already filed with this meeting, so its matter cannot change")
    if "matter_id" in changes and changes["matter_id"] != x.matter_id and ctx.db.scalar(select(m.ScriptVersion.id).where(m.ScriptVersion.meeting_id == x.id).limit(1)):
        raise conflict("has_script", "A hearing script was already made from this case's documents, so its matter cannot change")
    start, end = changes.get("starts_at", x.starts_at), changes.get("ends_at", x.ends_at)
    if end and end <= start:
        raise invalid("The meeting ends before it starts", ends_at="Before the start")


EDIT = ["title", "starts_at", "ends_at", "timezone", "organiser", "join_url", "meeting_type", "capture_mode", "capture_permission", "permission_note", "checklist", "notes", "minutes"]
Resource(m.Meeting, "/meetings", create=["client_id", "matter_id", "calendar_event_id", *[f for f in EDIT if f not in ("checklist", "minutes")]], update=["matter_id", *EDIT, "status"],
         filters=["client_id", "matter_id", "status", "meeting_type"], search=["title"], order="starts_at", before_create=_new, before_update=_edit).install(router)  # fmt: skip


@router.get("/calendar-events", response_model=list[CalendarOut], tags=["meetings"])
def calendar(start: AwareDatetime, end: AwareDatetime, ctx: Context):
    if (end - start).days > 100:
        raise invalid("Choose a shorter period", end="Up to 100 days")
    E = m.CalendarEvent
    return reports.calendar_events(ctx, E.ends_at > start, E.starts_at < end)


@router.get("/calendar/items", response_model=list[calendar_view.CalendarItemOut], tags=["calendar"])
def calendar_items(start: AwareDatetime, end: AwareDatetime, ctx: Context):
    """Meeting records and calendar events in a period, each once. Copies that Stratum made are left out."""
    if end <= start:
        raise invalid("The period ends before it starts", end="Before the start")
    if (end - start).days > 100:
        raise invalid("Choose a shorter period", end="Up to 100 days")
    return calendar_view.items(ctx, start, end)


@router.get("/calendar-events/{id}", response_model=calendar_view.CalendarEventDetail, tags=["calendar"])
def calendar_event(id: uuid.UUID, ctx: Context):
    """One event: where it is kept, its copies, and whether it can be changed from here."""
    return calendar_view.event(ctx, id)


class FromEvent(BaseModel):
    client_id: uuid.UUID
    matter_id: uuid.UUID | None = None
    meeting_type: str = "general"


@router.post("/calendar-events/{id}/meeting", response_model=MeetingOut, status_code=201, tags=["meetings"])
def from_event(id: uuid.UUID, body: FromEvent, ctx: Context):
    e = calendar_view.original(ctx, ctx.get(m.CalendarEvent, id))
    if ctx.db.scalar(select(m.Meeting.id).where(m.Meeting.calendar_event_id == e.id)):
        raise conflict("already_created", "A meeting record already exists for this event")
    if e.client_id and e.client_id != body.client_id:
        raise conflict("different_client", "This event was matched to a different client")
    if body.meeting_type not in meetings.CHECKLISTS:
        raise invalid("Choose a meeting type", meeting_type="Not a listed value")
    e.client_id = body.client_id
    row = m.Meeting(client_id=body.client_id, matter_id=body.matter_id, calendar_event_id=e.id, title=e.title, starts_at=e.starts_at, ends_at=e.ends_at, timezone=e.timezone,
                    organiser=e.organiser, join_url=e.join_url, meeting_type=body.meeting_type, checklist=meetings.new_checklist(body.meeting_type))  # fmt: skip
    ctx.check_refs(row)
    ctx.db.add(row)
    ctx.db.flush()
    ctx.audit("meeting.created", row)
    ctx.db.commit()
    return row


class PackOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    content: dict[str, Any]


@router.post("/meetings/{id}/prepare", response_model=PackOut, tags=["meetings"])
def prepare(id: uuid.UUID, ctx: Context):
    meeting = ctx.get(m.Meeting, id, lock=True)
    pack = meetings.prepare(ctx.db, meeting)
    ctx.audit("meeting.prepared", meeting)
    ctx.db.commit()
    return {"id": pack.id, "created_at": pack.created_at, "content": pack.content}


@router.get("/meetings/{id}/pack", response_model=PackOut | None, tags=["meetings"])
def pack(id: uuid.UUID, ctx: Context):
    ctx.get(m.Meeting, id)
    row = ctx.db.scalar(select(m.PrepPack).where(m.PrepPack.meeting_id == id).order_by(m.PrepPack.created_at.desc()).limit(1))
    return {"id": row.id, "created_at": row.created_at, "content": row.content} if row else None


# --- Capture and recordings --------------------------------------------------------------------------------------
class CaptureOut(BaseModel):
    allowed: bool
    live: bool
    live_reason: str
    chunk_bytes: int
    mode: str


@router.post("/meetings/{id}/capture-session", response_model=CaptureOut, tags=["meetings"])
def capture_session(id: uuid.UUID, ctx: Context):
    """Checked by the Windows app before the microphone opens."""
    meeting = ctx.get(m.Meeting, id, lock=True)
    meetings.require_capture(meeting)
    if meeting.status in ("completed", "cancelled"):
        raise conflict("meeting_closed", f"This meeting is {meeting.status}")
    ready, reason = benchmark.live_ready(ctx.db)
    wants = meeting.capture_mode in ("live_transcript", "suggestions")
    meeting.status = "in_progress"
    ctx.audit("meeting.capture_started", meeting, details={"mode": meeting.capture_mode, "live": ready and wants})
    ctx.db.commit()
    if wants and not ready:
        reason += ". Stratum will transcribe after the meeting instead"
    return {"allowed": True, "live": ready and wants, "live_reason": reason if wants else "Recording only", "chunk_bytes": get_settings().recording_chunk_bytes, "mode": meeting.capture_mode}


class RecordingIn(BaseModel):
    upload_key: str = Field(min_length=8, max_length=100, pattern=r"^[\w-]+$")
    track: Literal["microphone", "loopback", "mixed", "import"] = "import"
    filename: str = Field(min_length=1, max_length=300)
    sample_rate: int | None = Field(None, ge=8000, le=384000)
    channels: int | None = Field(None, ge=1, le=32)
    started_at: AwareDatetime | None = None


class UploadState(BaseModel):
    recording: RecordingOut  # type: ignore[valid-type]
    received: list[int]


@router.post("/meetings/{id}/recordings", response_model=UploadState, tags=["meetings"])
def start_recording(id: uuid.UUID, body: RecordingIn, ctx: Context):
    """Start or resume an upload. The same ``upload_key`` always returns the same recording."""
    meeting = ctx.get(m.Meeting, id)
    existing = ctx.db.scalar(select(m.Recording).where(m.Recording.upload_key == body.upload_key))
    if existing:
        if existing.meeting_id != id:
            raise conflict("upload_key_used", "That upload belongs to a different meeting")
        return {"recording": existing, "received": meetings.received(ctx.db, existing.id)}
    if body.track != "import":
        meetings.require_capture(meeting)
    mime = ingestion.EXTENSIONS.get("." + body.filename.lower().rsplit(".", 1)[-1], "")
    if not mime.startswith(ingestion.AUDIO):
        raise invalid("Import an MP3, WAV, MP4, M4A, OGG, FLAC or WebM recording", filename="Not a recording")
    rec = m.Recording(client_id=meeting.client_id, meeting_id=id, mime=mime, **body.model_dump())
    rec.filename = ingestion.safe_name(body.filename)
    ctx.db.add(rec)
    ctx.db.flush()
    ctx.audit("recording.started", rec, details={"track": body.track})
    ctx.db.commit()
    return {"recording": rec, "received": []}


@router.get("/meetings/{id}/recordings", response_model=list[RecordingOut], tags=["meetings"])
def recordings(id: uuid.UUID, ctx: Context):
    ctx.get(m.Meeting, id)
    return ctx.all(m.Recording, m.Recording.meeting_id == id, order=m.Recording.created_at)


@router.get("/recordings/{id}/upload", response_model=UploadState, tags=["meetings"])
def upload_state(id: uuid.UUID, ctx: Context):
    rec = ctx.get(m.Recording, id)
    return {"recording": rec, "received": meetings.received(ctx.db, id)}


@router.put("/recordings/{id}/chunks/{sequence}", status_code=204, tags=["meetings"], openapi_extra={"requestBody": {"content": {"application/octet-stream": {}}, "required": True}})
async def chunk(id: uuid.UUID, sequence: int, request: Request, ctx: Context, x_chunk_sha256: Annotated[str, Header(min_length=64, max_length=64)]):
    from fastapi.concurrency import run_in_threadpool

    limit, data = get_settings().recording_chunk_bytes, bytearray()
    if not 0 <= sequence < 100_000:
        raise invalid("The chunk number is out of range", sequence="Out of range")
    try:
        async for block in request.stream():
            data += block
            if len(data) > limit:
                raise ApiError(422, "too_large", "The chunk is too large")
    except ClientDisconnect as exc:  # Normal when a connection drops. Nothing was saved, and the app sends this part again.
        raise ApiError(400, "interrupted", "The upload was interrupted. Send this part again") from exc

    def save() -> None:
        meetings.put_chunk(ctx, ctx.get(m.Recording, id, lock=True), sequence, bytes(data), x_chunk_sha256)
        ctx.db.commit()

    await run_in_threadpool(save)


class CompleteIn(BaseModel):
    total_chunks: int = Field(ge=1, le=100_000)
    sha256: str = Field(min_length=64, max_length=64)


@router.post("/recordings/{id}/complete", response_model=RecordingOut, tags=["meetings"])
def complete(id: uuid.UUID, body: CompleteIn, ctx: Context):
    rec = meetings.complete(ctx, ctx.get(m.Recording, id, lock=True), body.total_chunks, body.sha256)
    ctx.db.commit()
    return rec


@router.post("/recordings/{id}/transcribe", status_code=202, tags=["meetings"])
def transcribe_again(id: uuid.UUID, ctx: Context) -> dict[str, str]:
    rec = ctx.get(m.Recording, id)
    if rec.status != "verified":
        raise conflict("not_ready", "The recording has not finished uploading")
    row = enqueue(ctx.db, "meeting.transcribe", {"recording_id": str(id), "again": True}, client_id=rec.client_id, priority="post_meeting", max_attempts=3)
    ctx.db.commit()
    return {"job_id": str(row.id)}


# --- Live panel -------------------------------------------------------------------------------------------------
@router.post("/meetings/{id}/live-audio", status_code=202, tags=["meetings"])
def live_audio(id: uuid.UUID, ctx: Context, file: Annotated[UploadFile, File()], offset_ms: Annotated[int, Query(ge=0)], track: Literal["microphone", "loopback"] = "microphone") -> dict[str, str]:
    """A short WAV copy for live transcription. The full recording is uploaded separately."""
    meeting = ctx.get(m.Meeting, id)
    meetings.require_capture(meeting)
    ready, reason = benchmark.live_ready(ctx.db)
    if not ready:
        raise conflict("live_unavailable", f"{reason}. Stratum will transcribe after the meeting instead")
    if (file.size or 0) > 10 * 1024 * 1024:
        raise ApiError(422, "too_large", "Send up to 10 MB of live audio at a time")
    blob = storage.put(file.file, file.size or 0)
    payload = {"pointer": blob.pointer, "size": blob.size, "meeting_id": str(id), "offset_ms": offset_ms, "track": track}
    row = enqueue(ctx.db, "meeting.live_chunk", payload, priority="live", client_id=meeting.client_id, matter_id=meeting.matter_id, max_attempts=2)
    ctx.db.commit()
    return {"job_id": str(row.id)}


class LiveOut(BaseModel):
    segments: list[dict[str, Any]]
    waiting: int
    delay_s: float
    not_transcribed: int
    available: bool
    reason: str


@router.get("/meetings/{id}/live", response_model=LiveOut, tags=["meetings"])
def live(id: uuid.UUID, ctx: Context):
    meeting = ctx.get(m.Meeting, id)
    ready, reason = benchmark.live_ready(ctx.db)
    return {**meetings.live_view(ctx.db, meeting), "available": ready and meeting.capture_mode in ("live_transcript", "suggestions"), "reason": reason}


class BookmarkIn(BaseModel):
    at_ms: int = Field(ge=0)
    label: str = Field("Bookmark", min_length=1, max_length=300)
    note: str | None = Field(None, max_length=5000)


@router.get("/meetings/{id}/bookmarks", response_model=list[BookmarkOut], tags=["meetings"])
def bookmarks(id: uuid.UUID, ctx: Context):
    ctx.get(m.Meeting, id)
    return ctx.all(m.MeetingBookmark, m.MeetingBookmark.meeting_id == id, order=m.MeetingBookmark.at_ms)


@router.post("/meetings/{id}/bookmarks", response_model=BookmarkOut, status_code=201, tags=["meetings"])
def add_bookmark(id: uuid.UUID, body: BookmarkIn, ctx: Context):
    meeting = ctx.get(m.Meeting, id)
    row = m.MeetingBookmark(client_id=meeting.client_id, meeting_id=id, **body.model_dump())
    ctx.db.add(row)
    ctx.db.commit()
    return row


@router.delete("/meetings/{id}/bookmarks/{bookmark_id}", status_code=204, tags=["meetings"])
def delete_bookmark(id: uuid.UUID, bookmark_id: uuid.UUID, ctx: Context):
    row = ctx.get(m.MeetingBookmark, bookmark_id)
    if row.meeting_id != id:
        raise ApiError(404, "not_found", "That bookmark is not part of this meeting")
    ctx.db.delete(row)
    ctx.db.commit()


# --- Transcripts ------------------------------------------------------------------------------------------------
class SegmentOut(BaseModel):
    ordinal: int
    start_ms: int
    end_ms: int
    speaker_id: uuid.UUID | None
    speaker: str
    text: str
    confidence: float | None
    flag: str | None


class TranscriptDetail(TranscriptOut):  # type: ignore[valid-type,misc]
    segments: list[SegmentOut] = []
    evidence_version_id: uuid.UUID | None = None


@router.post("/meetings/{id}/import-transcript", response_model=TranscriptOut, status_code=201, tags=["meetings"])
def import_file(id: uuid.UUID, ctx: Context, file: Annotated[UploadFile, File()]):
    meeting = ctx.get(m.Meeting, id, lock=True)
    if (file.size or 0) > 30 * 1024 * 1024:
        raise ApiError(422, "too_large", "Transcripts can be up to 30 MB", {"file": "Too large"})
    row = meetings.import_transcript(ctx.db, meeting, ingestion.safe_name(file.filename or "transcript.txt"), file.file.read())
    if row is None:
        raise conflict("duplicate_import", "This transcript was already imported")
    ctx.audit("transcript.imported", row)
    ctx.db.commit()
    return row


@router.get("/meetings/{id}/transcripts", response_model=list[TranscriptOut], tags=["meetings"])
def transcripts(id: uuid.UUID, ctx: Context):
    ctx.get(m.Meeting, id)
    return ctx.all(m.TranscriptVersion, m.TranscriptVersion.meeting_id == id, order=m.TranscriptVersion.number.desc())


@router.get("/transcripts/{id}", response_model=TranscriptDetail, tags=["meetings"])
def transcript(id: uuid.UUID, ctx: Context):
    row = ctx.get(m.TranscriptVersion, id)
    out = TranscriptDetail.model_validate(row)
    people = {s.id: meetings.label_of(s) for s in ctx.db.scalars(select(m.Speaker).where(m.Speaker.meeting_id == row.meeting_id))}
    out.segments = [
        SegmentOut(ordinal=s.ordinal, start_ms=s.start_ms, end_ms=s.end_ms, speaker_id=s.speaker_id, speaker=people.get(s.speaker_id, "Unknown speaker"), text=s.text, confidence=s.confidence, flag=s.flag)  # type: ignore[arg-type]
        for s in ctx.db.scalars(select(m.TranscriptSegment).where(m.TranscriptSegment.transcript_id == id).order_by(m.TranscriptSegment.ordinal))
    ]
    out.evidence_version_id = ctx.db.scalar(
        select(m.SourceVersion.id).join(m.Source, m.Source.id == m.SourceVersion.source_id).where(m.Source.external_id.startswith(f"transcript:{row.meeting_id}"), m.SourceVersion.filename == f"transcript-v{row.number}.txt")
    )
    return out


class SegmentEdit(BaseModel):
    ordinal: int
    text: str | None = Field(None, min_length=1, max_length=20000)
    speaker_id: uuid.UUID | None = None
    flag: Literal["inaudible", "uncertain", "overlap"] | None = None


class CorrectIn(BaseModel):
    segments: list[SegmentEdit] = Field(min_length=1, max_length=5000)
    note: str = Field(min_length=3, max_length=1000)


@router.post("/transcripts/{id}/correct", response_model=TranscriptOut, status_code=201, tags=["meetings"])
def correct(id: uuid.UUID, body: CorrectIn, ctx: Context):
    base = ctx.get(m.TranscriptVersion, id)
    row = meetings.correct(ctx, base, [{"ordinal": s.ordinal, **{k: getattr(s, k) for k in s.model_fields_set if k != "ordinal"}} for s in body.segments], body.note)
    ctx.audit("transcript.corrected", row, details={"parent": str(id), "lines": len(body.segments)})
    ctx.db.commit()
    return row


@router.get("/meetings/{id}/speakers", response_model=list[SpeakerOut], tags=["meetings"])
def speakers(id: uuid.UUID, ctx: Context):
    ctx.get(m.Meeting, id)
    return ctx.all(m.Speaker, m.Speaker.meeting_id == id, order=m.Speaker.label)


class SpeakerIn(BaseModel):
    label: str = Field(min_length=1, max_length=100)


class SpeakerPatch(BaseModel):
    display_name: str | None = Field(None, max_length=200)
    participant_id: uuid.UUID | None = None
    confirmed: bool = False


@router.post("/meetings/{id}/speakers", response_model=SpeakerOut, status_code=201, tags=["meetings"])
def add_speaker(id: uuid.UUID, body: SpeakerIn, ctx: Context):
    row = meetings.speaker_for(ctx.db, ctx.get(m.Meeting, id), body.label)
    ctx.db.commit()
    return row


@router.patch("/speakers/{id}", response_model=SpeakerOut, tags=["meetings"])
def name_speaker(id: uuid.UUID, body: SpeakerPatch, ctx: Context):
    row = ctx.get(m.Speaker, id, lock=True)
    if body.confirmed and not body.display_name:
        raise invalid("Enter the speaker's name before confirming", display_name="Required")
    meeting = ctx.get(m.Meeting, row.meeting_id)
    if body.participant_id and ctx.get(m.Participant, body.participant_id).matter_id != meeting.matter_id:
        raise invalid("That participant belongs to a different matter", participant_id="Different matter")
    row.display_name, row.participant_id, row.confirmed = body.display_name, body.participant_id, body.confirmed
    ctx.audit("speaker.named", row, details={"confirmed": body.confirmed})
    ctx.db.commit()
    return row


@router.post("/meetings/{id}/complete", response_model=MeetingOut, tags=["meetings"])
def finish(id: uuid.UUID, ctx: Context):
    meeting = ctx.get(m.Meeting, id, lock=True)
    if meeting.status == "cancelled":
        raise conflict("meeting_cancelled", "This meeting was cancelled")
    meeting.status = "completed"
    ctx.audit("meeting.completed", meeting)
    ctx.db.commit()
    return meeting


class AnalyseIn(BaseModel):
    task: Literal["meeting_extract", "minutes", "meeting_prep"]
    instruction: str = Field("", max_length=5000)


@router.post("/meetings/{id}/analyse", response_model=AiJobRef, status_code=202, tags=["meetings"])
def analyse(id: uuid.UUID, body: AnalyseIn, ctx: Context):
    """Analysis by the AI chosen in Settings. Results are drafts until reviewed in the AI workbench."""
    meeting = ctx.get(m.Meeting, id)
    versions: list[uuid.UUID] = []
    if body.task == "meeting_prep":
        if not meeting.matter_id:
            raise invalid("Link the meeting to a matter first", matter_id="Required")
        ids = ctx.db.scalars(select(m.MatterSource.source_id).where(m.MatterSource.matter_id == meeting.matter_id)).all()
    else:
        ids = ctx.db.scalars(select(m.Source.id).where(m.Source.external_id.startswith(f"transcript:{id}"))).all()
        if not ids:
            raise conflict("no_transcript", "Import or create a transcript first")
    for sid in ids:
        latest = ctx.db.scalar(select(m.SourceVersion).where(m.SourceVersion.source_id == sid).order_by(m.SourceVersion.number.desc()).limit(1))
        if latest and latest.extraction_status == "done" and ingestion.usable(latest):
            versions.append(latest.id)
    mode = {"investigation_interview": "investigator", "hearing": "hearing_assistant", "appeal": "hearing_assistant"}.get(meeting.meeting_type, "hr_adviser")
    row = runner.create(ctx, client_id=meeting.client_id, matter_id=meeting.matter_id, task=body.task, mode=mode, instruction=body.instruction or f"Meeting: {meeting.title}",
                        comprehensive=body.task != "meeting_prep", version_ids=versions, target={"kind": "meeting", "id": str(id)})  # fmt: skip
    ctx.db.commit()
    return row


@router.get("/matters/{id}/meeting-matrix", response_model=dict[str, Any], tags=["matters"])
def meeting_matrix(id: uuid.UUID, ctx: Context):
    return meetings.cross_meeting(ctx, id)


