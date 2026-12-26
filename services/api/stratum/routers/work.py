"""My Day, captures, notifications, time, CPD."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, Response, UploadFile
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import func, or_, select, update

from .. import models as m
from ..context import Context, Ctx, Owner
from ..crud import IfMatch, Resource, check_version, read_schema
from ..errors import conflict, invalid, not_found
from ..jobs import enqueue
from ..services import advice, captures, ingestion, reports, richtext, timekeeping
from ..services.clock import today

router = APIRouter()
NotificationOut = read_schema(m.Notification)
ReportOut = read_schema(m.Report, name="ReportDetail")
CaptureOut = read_schema(m.Capture, name="CaptureDetail")
TimerOut = read_schema(m.Timer)
EntryOut = read_schema(m.TimeEntry, name="TimeEntryDetail")
CpdOut = read_schema(m.CpdEntry, name="CpdDetail")


# --- My Day -----------------------------------------------------------------------------------------------------
@router.get("/my-day", response_model=dict[str, Any], tags=["my-day"])
def my_day(ctx: Context, on: date | None = None):
    return reports.my_day(ctx, on or today())


@router.get("/my-day/week", response_model=dict[str, Any], tags=["my-day"])
def week(ctx: Context, on: date | None = None):
    day = on or today()
    return reports.week_plan(ctx, day - timedelta(days=day.weekday()))


@router.get("/my-day/reports", response_model=list[ReportOut], tags=["my-day"])
def my_reports(ctx: Context, kind: str = "morning_digest", limit: int = 10):
    if kind not in ("morning_digest", "weekly_review"):
        raise invalid("Choose a listed report", kind="Unknown")
    return ctx.db.scalars(select(m.Report).where(m.Report.user_id == ctx.user.id, m.Report.kind == kind).order_by(m.Report.created_at.desc()).limit(min(limit, 50))).all()


@router.get("/notifications", response_model=list[NotificationOut], tags=["notifications"])
def notifications(ctx: Context, unread: bool = True):
    N = m.Notification
    stmt = select(N).where(N.user_id == ctx.user.id)
    if not ctx.is_owner:  # Access can be withdrawn after a notification was written.
        stmt = stmt.where(or_(N.client_id.is_(None), N.client_id.in_(ctx.clients | ctx.matter_clients)))
    if unread:
        stmt = stmt.where(N.read_at.is_(None))
    return ctx.db.scalars(stmt.order_by(N.created_at.desc()).limit(100)).all()


@router.post("/notifications/read", status_code=204, tags=["notifications"])
def mark_read(ctx: Context, id: uuid.UUID | None = None) -> None:
    N = m.Notification
    stmt = update(N).where(N.user_id == ctx.user.id, N.read_at.is_(None)).values(read_at=m.now())
    ctx.db.execute(stmt.where(N.id == id) if id else stmt)
    ctx.db.commit()


# --- Quick capture ----------------------------------------------------------------------------------------------
Resource(m.Capture, "/captures", create=["client_id", "matter_id", "text"], update=["client_id", "matter_id", "text"], filters=["client_id", "matter_id", "status"]).install(router)


@router.post("/captures/voice", response_model=CaptureOut, status_code=202, tags=["captures"])
def voice(ctx: Context, file: Annotated[UploadFile, File()], client_id: Annotated[uuid.UUID, Form()], matter_id: Annotated[uuid.UUID | None, Form()] = None):
    row = m.Capture(client_id=client_id, matter_id=matter_id, user_id=ctx.user.id, text="", status="transcribing")
    ctx.check_refs(row)
    name = ingestion.safe_name(file.filename or "note.webm")
    _, version = ingestion.add_source(ctx.db, file.file, name, title=f"Voice note, {today():%-d %B %Y}", client_id=client_id, matter_id=matter_id, kind="audio", provider="upload", size_hint=file.size or 0,
                                      access_scope="matter" if matter_id else "client")  # fmt: skip
    if not version.mime.startswith(("audio/", "video/")):
        raise invalid("Choose an audio recording", file="Not audio")
    row.audio_version_id = version.id
    ctx.db.add(row)
    ctx.db.flush()
    enqueue(ctx.db, "capture.transcribe", {"capture_id": str(row.id)}, priority="interactive", client_id=client_id, matter_id=matter_id)
    ctx.audit("capture.voice", row)
    ctx.db.commit()
    return row


@router.post("/captures/{id}/suggest", status_code=202, tags=["captures"])
def suggest(id: uuid.UUID, ctx: Context) -> dict[str, str]:
    job = captures.suggest(ctx, ctx.get(m.Capture, id))
    ctx.db.commit()
    return {"ai_job_id": str(job.id)}


class Choice(BaseModel):
    type: Literal["task", "chronology", "commitment"]
    text: str = Field(min_length=1, max_length=5000)
    date: AwareDatetime | None = None


class ApplyIn(BaseModel):
    choices: list[Choice] = Field(min_length=1, max_length=50)


@router.post("/captures/{id}/apply", response_model=CaptureOut, tags=["captures"])
def apply(id: uuid.UUID, body: ApplyIn, ctx: Context):
    row = ctx.get(m.Capture, id, lock=True)
    captures.apply(ctx, row, [c.model_dump() for c in body.choices])
    ctx.audit("capture.applied", row, details={"count": len(body.choices)})
    ctx.db.commit()
    return row


@router.post("/captures/{id}/dismiss", response_model=CaptureOut, tags=["captures"])
def dismiss(id: uuid.UUID, ctx: Context):
    row = ctx.get(m.Capture, id, lock=True)
    if row.status == "applied":
        raise conflict("capture_closed", "This note is already applied")
    row.status = "dismissed"
    ctx.db.commit()
    return row


# --- Time -------------------------------------------------------------------------------------------------------
def _entry(ctx: Ctx, x: m.TimeEntry) -> None:
    x.user_id, x.origin, x.status = ctx.user.id, "manual", "approved"
    timekeeping.check(ctx, x)


def _entry_change(ctx: Ctx, x: m.TimeEntry, changes: dict[str, Any]) -> None:
    if x.user_id != ctx.user.id and not ctx.is_owner:
        raise not_found()
    for k, v in changes.items():
        setattr(x, k, v)
    timekeeping.check(ctx, x)


ENTRY = ["matter_id", "starts_at", "ends_at", "chargeable", "category", "description", "overlap_reason"]
Resource(m.TimeEntry, "/time/entries", create=["client_id", *ENTRY], update=ENTRY, filters=["client_id", "matter_id", "status", "chargeable"], search=["description"], order="starts_at",
         before_create=_entry, before_update=_entry_change).install(router)  # fmt: skip


class TimerIn(BaseModel):
    client_id: uuid.UUID
    matter_id: uuid.UUID | None = None
    category: str = Field("advice", max_length=60)
    chargeable: bool = True
    description: str = Field("", max_length=2000)


class StopIn(BaseModel):
    overlap_reason: str | None = Field(None, max_length=500)


@router.get("/time/timer", response_model=TimerOut | None, tags=["time"])
def timer(ctx: Context):
    return timekeeping.running(ctx)


@router.post("/time/timer", response_model=TimerOut, status_code=201, tags=["time"])
def start_timer(body: TimerIn, ctx: Context):
    row = timekeeping.start(ctx, body.model_dump())
    ctx.audit("timer.started", row)
    ctx.db.commit()
    return row


@router.post("/time/timer/stop", response_model=EntryOut | None, tags=["time"])
def stop_timer(body: StopIn, ctx: Context):
    row = timekeeping.stop(ctx, body.overlap_reason)
    if row:
        ctx.audit("timer.stopped", row)
    ctx.db.commit()
    return row


@router.post("/time/timer/discard", status_code=204, tags=["time"])
def discard_timer(ctx: Context) -> None:
    row = timekeeping.running(ctx)
    if row is None:
        raise conflict("no_timer", "No timer is running")
    row.stopped_at = m.now()
    ctx.audit("timer.discarded", row)
    ctx.db.commit()


@router.post("/time/suggestions", response_model=list[EntryOut], tags=["time"])
def suggest_time(ctx: Context):
    timekeeping.suggest(ctx)
    ctx.db.commit()
    return ctx.all(m.TimeEntry, m.TimeEntry.user_id == ctx.user.id, m.TimeEntry.status == "suggested", m.TimeEntry.archived_at.is_(None), order=m.TimeEntry.starts_at)


class DecideIn(BaseModel):
    approve: bool
    overlap_reason: str | None = Field(None, max_length=500)


@router.post("/time/entries/{id}/decide", response_model=EntryOut, tags=["time"])
def decide_time(id: uuid.UUID, body: DecideIn, ctx: Context):
    row = ctx.get(m.TimeEntry, id, lock=True)
    if row.user_id != ctx.user.id and not ctx.is_owner:
        raise not_found()
    if row.status != "suggested":
        raise conflict("wrong_state", f"This entry is already {row.status}")
    row.status = "approved" if body.approve else "rejected"
    row.overlap_reason = body.overlap_reason or row.overlap_reason
    timekeeping.check(ctx, row)
    ctx.audit("time.decided", row, details={"approved": body.approve})
    ctx.db.commit()
    return row


@router.get("/time/report", response_model=dict[str, Any], tags=["time"])
def time_report(ctx: Context, start: date, end: date, client_id: uuid.UUID | None = None, matter_id: uuid.UUID | None = None):
    _period(start, end)
    return timekeeping.report(ctx, start, end, client_id, matter_id)


def _period(start: date, end: date) -> None:
    if end < start or (end - start).days > 1100:
        raise invalid("Choose an end date after the start, within three years", end="Out of range")


@router.get("/time/export", tags=["time"], response_class=Response)
def time_export(ctx: Context, start: date, end: date, format: Literal["csv", "xlsx"], client_id: uuid.UUID | None = None, matter_id: uuid.UUID | None = None):
    _period(start, end)
    data = timekeeping.report(ctx, start, end, client_id, matter_id)
    ctx.audit("time.exported", None, details={"format": format, "entries": len(data["entries"])}, client_id=client_id)
    ctx.db.commit()
    body = timekeeping.to_csv(data) if format == "csv" else timekeeping.to_xlsx(data)
    kind = "text/csv" if format == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(body, media_type=kind, headers={"Content-Disposition": f"attachment; filename=time-{start}-{end}.{format}", "Cache-Control": "no-store"})


# --- CPD --------------------------------------------------------------------------------------------------------
def _cpd_check(ctx: Ctx, x: m.CpdEntry, changes: dict[str, Any] | None = None) -> None:
    if x.user_id not in (None, ctx.user.id):
        raise not_found()
    value = lambda k: (changes or {}).get(k, getattr(x, k)) or ""  # noqa: E731
    if changes is not None and not changes:
        return
    text = "\n".join(value(k) for k in ("title", "objective", "summary", "reflection"))
    flags = advice.anonymisation_flags(ctx, text)
    result = {"anonymisation_flags": flags, "anonymisation": "flagged" if flags else "not_reviewed", "status": "draft"}
    if changes is None:
        for k, v in result.items():
            setattr(x, k, v)
    else:
        changes.update(result)


def _mine(ctx: Ctx, id: uuid.UUID) -> m.CpdEntry:
    row = ctx.db.scalar(select(m.CpdEntry).where(m.CpdEntry.id == id, m.CpdEntry.user_id == ctx.user.id).with_for_update())
    if row is None:
        raise not_found()
    return row


CPD = ["occurred_on", "title", "kind", "objective", "summary", "reflection", "minutes"]
cpd = APIRouter()
Resource(m.CpdEntry, "/cpd", create=CPD, update=CPD, before_create=_cpd_check, before_update=_cpd_check, owner_only=False).install(cpd)
# The generated list and read are replaced below: CPD records are personal to their author.
cpd.routes[:] = [r for r in cpd.routes if "GET" not in r.methods]  # type: ignore[attr-defined]
router.include_router(cpd)


@router.get("/cpd", response_model=list[CpdOut], tags=["cpd"])
def list_cpd(ctx: Context, status: str | None = None, archived: bool = False):
    C = m.CpdEntry
    stmt = select(C).where(C.user_id == ctx.user.id, C.archived_at.is_not(None) if archived else C.archived_at.is_(None))
    if status:
        if status not in ("draft", "approved"):
            raise invalid("Choose draft or approved", status="Unknown")
        stmt = stmt.where(C.status == status)
    return ctx.db.scalars(stmt.order_by(C.occurred_on.desc()).limit(1000)).all()


class CpdReview(BaseModel):
    confirm_anonymised: bool


@router.post("/cpd/{id}/approve", response_model=CpdOut, tags=["cpd"])
def approve_cpd(id: uuid.UUID, body: CpdReview, ctx: Context, if_match: IfMatch = None):
    row = _mine(ctx, id)
    check_version(row, if_match)
    if not body.confirm_anonymised:
        raise invalid("Confirm that no person or client can be identified", confirm_anonymised="Required")
    row.anonymisation, row.status = "confirmed", "approved"
    ctx.audit("cpd.approved", row, details={"flags": len(row.anonymisation_flags)})
    ctx.db.commit()
    return row


@router.get("/cpd/export", tags=["cpd"], response_class=Response)
def export_cpd(ctx: Context, start: date, end: date):
    """Only approved entries whose anonymisation a person has confirmed."""
    C = m.CpdEntry
    rows = ctx.db.scalars(select(C).where(C.user_id == ctx.user.id, C.status == "approved", C.anonymisation == "confirmed", C.archived_at.is_(None), C.occurred_on >= start, C.occurred_on <= end).order_by(C.occurred_on)).all()
    content: list[dict[str, Any]] = [{"type": "heading", "attrs": {"level": 1}, "content": [{"type": "text", "text": f"CPD record, {start:%-d %B %Y} to {end:%-d %B %Y}"}]}]
    for r in rows:
        content.append({"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": r.title}]})
        for label, value in (("Date", f"{r.occurred_on:%-d %B %Y}"), ("Type", r.kind.replace("_", " ").capitalize()), ("Time", f"{r.minutes} minutes"), ("Objective", r.objective), ("Summary", r.summary), ("Reflection", r.reflection)):
            if value:
                content.append({"type": "paragraph", "content": [{"type": "text", "text": f"{label}: {value}"}]})
    ctx.audit("cpd.exported", None, details={"entries": len(rows)})
    ctx.db.commit()
    return Response(richtext.to_docx({"type": "doc", "content": content}, "CPD record"), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f"attachment; filename=cpd-{start}-{end}.docx", "Cache-Control": "no-store"})  # fmt: skip


@router.get("/cpd/suggestions", response_model=list[dict[str, Any]], tags=["cpd"])
def cpd_suggestions(ctx: Owner):
    """Study topics from the types of recent work. Only counts and topic names are used, never case content."""
    since = m.now() - timedelta(days=90)
    rows = ctx.db.execute(select(m.Matter.subtype, func.count()).where(m.Matter.opened_at >= since, m.Matter.subtype != "general").group_by(m.Matter.subtype).order_by(func.count().desc()))
    changes = ctx.db.execute(select(m.LegalSource.title).join(m.LegalChange, m.LegalChange.legal_source_id == m.LegalSource.id).where(m.LegalChange.created_at >= since).distinct())
    out = [{"title": f"{s.replace('_', ' ').capitalize()}: practice and recent guidance", "basis": f"{n} matter(s) of this type in 90 days"} for s, n in rows]
    return out + [{"title": f"Review the changes to {t}", "basis": "The stored legal text changed"} for (t,) in changes]
