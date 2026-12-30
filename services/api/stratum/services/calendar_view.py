"""What the Calendar screen shows: meeting records and events of the calendars that are read, each once."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from .. import models as m
from ..context import Ctx
from ..errors import ApiError, conflict
from ..integrations import calendar_write
from . import reports
from .clock import zone

L, E, C, A = m.CalendarLink, m.CalendarEvent, m.Calendar, m.IntegrationAccount


class CalendarItemOut(BaseModel):
    kind: Literal["meeting", "event"]
    id: uuid.UUID
    event_id: uuid.UUID | None = Field(description="The calendar event. A planned meeting may have none")
    title: str
    starts_at: datetime
    ends_at: datetime | None
    all_day: bool
    first_day: date = Field(description="In London")
    last_day: date = Field(description="In London. The last day itself, not the day after it")
    status: str
    availability: str | None
    private: bool
    repeats: bool
    join_url: str | None
    source: Literal["google", "microsoft", "stratum"]
    calendar_id: uuid.UUID | None
    calendar: str | None = Field(description="Named for the owner only")
    client: str | None
    matter_id: uuid.UUID | None
    reference: str | None
    attention: bool = Field(description="A copy of this event waits for a decision")


class CalendarCopyOut(BaseModel):
    calendar: str
    source: str
    state: Literal["waiting", "in_step", "paused", "decide", "deleted", "kept"]
    says: str | None = Field(description="The title of the copy")
    problem: str | None
    last_success_at: datetime | None


class CalendarEventDetail(BaseModel):
    id: uuid.UUID
    title: str
    starts_at: datetime
    ends_at: datetime
    all_day: bool
    first_day: date
    last_day: date
    timezone: str
    status: str
    availability: str
    private: bool
    repeats: bool
    location: str | None
    description: str | None
    organiser: str | None
    attendees: list[str]
    my_response: str | None
    join_url: str | None
    source: Literal["google", "microsoft", "stratum"]
    calendar: str | None
    account: str | None
    also_in: list[str] = Field(description="Other calendars that hold the same event")
    client: str | None
    client_id: uuid.UUID | None
    matter_id: uuid.UUID | None
    meeting_id: uuid.UUID | None
    copies: list[CalendarCopyOut]
    can_change: bool
    why_not: str | None = Field(description="Why Stratum cannot change this event")


class WritableCalendarOut(BaseModel):
    id: uuid.UUID
    name: str
    account: str | None
    source: str


def _days(x: Any) -> tuple[date, date]:
    """The first and the last day in London. An event that ends at midnight does not reach the next day."""
    if getattr(x, "all_day", False) and x.start_date and x.end_date:
        return x.start_date, max(x.start_date, x.end_date - timedelta(days=1))
    first = x.starts_at.astimezone(zone()).date()
    last = (x.ends_at - timedelta(microseconds=1)).astimezone(zone()).date() if x.ends_at else first
    return first, max(first, last)


def _sources(ctx: Ctx, ids: set[uuid.UUID]) -> dict[uuid.UUID, tuple[m.Calendar, m.IntegrationAccount]]:
    return {c.id: (c, a) for c, a in ctx.db.execute(select(C, A).join(A, A.id == C.account_id).where(C.id.in_(ids)))}


def items(ctx: Ctx, start: datetime, end: datetime) -> list[CalendarItemOut]:
    M = m.Meeting  # noqa: N806
    meets = ctx.all(M, M.starts_at < end, or_(M.ends_at > start, M.starts_at >= start), M.status != "cancelled", M.archived_at.is_(None))
    events = reports.calendar_events(ctx, E.starts_at < end, E.ends_at > start, meetings=meets)
    linked = {e.id: e for e in ctx.all(E, E.id.in_([x.calendar_event_id for x in meets if x.calendar_event_id]))}
    known = [*events, *linked.values()]
    sources = _sources(ctx, {e.calendar_id for e in known if e.calendar_id})
    names = {c.id: c.name for c in ctx.all(m.Client)}
    refs = {x.id: x.reference for x in ctx.all(m.Matter)}
    waiting: set[Any] = set()
    if ctx.is_owner:
        stmt = select(L.source_calendar_id, L.source_external_id).join(m.CalendarConflict, m.CalendarConflict.link_id == L.id).where(m.CalendarConflict.open_key.is_not(None))
        waiting = {(a, b) for a, b in ctx.db.execute(stmt)}

    def item(x: Any, e: m.CalendarEvent | None) -> CalendarItemOut:
        calendar, account = sources.get(e.calendar_id, (None, None)) if e and e.calendar_id else (None, None)
        first, last = _days(x)
        return CalendarItemOut(
            kind="event" if x is e else "meeting", id=x.id, event_id=e.id if e else None, title=x.title or "(no title)", starts_at=x.starts_at, ends_at=x.ends_at, all_day=bool(x is e and e and e.all_day),
            first_day=first, last_day=last, status=x.status, availability=e.availability if e else None, private=bool(e and e.visibility == "private"), repeats=bool(e and e.recurring_event_id), join_url=x.join_url,
            source=account.provider if account else "stratum" if e is None else "google", calendar_id=calendar.id if calendar and ctx.is_owner else None, calendar=calendar.name if calendar and ctx.is_owner else None,
            client=names.get(x.client_id), matter_id=x.matter_id, reference=refs.get(x.matter_id), attention=bool(e and (e.calendar_id, e.external_id) in waiting),
        )  # fmt: skip

    out = [item(x, linked.get(x.calendar_event_id) if x.calendar_event_id else None) for x in meets] + [item(e, e) for e in events]
    return sorted(out, key=lambda x: (x.starts_at, not x.all_day, x.title))


def _copies(ctx: Ctx, e: m.CalendarEvent) -> list[CalendarCopyOut]:
    out = []
    links = select(L, m.CalendarSync, C, A).join(m.CalendarSync, m.CalendarSync.id == L.sync_id).join(C, C.id == L.target_calendar_id).join(A, A.id == C.account_id)
    for link, sync, target, account in ctx.db.execute(links.where(L.source_calendar_id == e.calendar_id, L.source_external_id == e.external_id, L.state != "removed", m.CalendarSync.archived_at.is_(None)).order_by(L.created_at)):
        open_ = ctx.db.scalar(select(m.CalendarConflict.kind).where(m.CalendarConflict.link_id == link.id, m.CalendarConflict.open_key.is_not(None)).limit(1))
        state: Any
        if open_:
            state = "decide"
        elif link.state in ("deleted", "kept"):
            state = link.state
        elif sync.state != "active":
            state = "paused"
        else:
            state = "in_step" if link.state == "active" and link.source_version == e.change_version else "waiting"
        says = ctx.db.scalar(select(E.title).where(E.calendar_id == target.id, E.external_id == link.target_external_id, E.status != "cancelled")) if link.target_external_id else None
        out.append(CalendarCopyOut(calendar=target.name, source=account.provider, state=state, says=says, problem=sync.held_reason or sync.last_error, last_success_at=sync.last_success_at))
    return out


def event(ctx: Ctx, id_: uuid.UUID) -> CalendarEventDetail:
    e = ctx.get(E, id_)
    calendar, account = _sources(ctx, {e.calendar_id}).get(e.calendar_id, (None, None)) if e.calendar_id else (None, None)
    why = "Only the owner can change calendar events"
    copies, also = [], []
    if ctx.is_owner:
        try:
            calendar_write.check_event(ctx, e)
            why = ""
        except ApiError as exc:
            why = exc.message
        copies = _copies(ctx, e)
        if e.ical_uid:
            made = select(L.label)
            also = list(ctx.db.scalars(select(C.name).join(E, E.calendar_id == C.id).where(C.is_read, E.ical_uid == e.ical_uid, E.starts_at == e.starts_at, E.id != e.id, E.status != "cancelled", E.label.is_(None) | E.label.not_in(made)).order_by(C.name)))
    meeting = ctx.all(m.Meeting, m.Meeting.calendar_event_id == e.id, m.Meeting.archived_at.is_(None), limit=1)
    client = ctx.all(m.Client, m.Client.id == e.client_id, limit=1) if e.client_id else []
    first, last = _days(e)
    return CalendarEventDetail(
        id=e.id, title=e.title or "(no title)", starts_at=e.starts_at, ends_at=e.ends_at, all_day=e.all_day, first_day=first, last_day=last, timezone=e.timezone, status=e.status, availability=e.availability, private=e.visibility == "private",
        repeats=bool(e.recurring_event_id), location=e.location, description=e.description, organiser=e.organiser, attendees=e.attendees, my_response=e.my_response, join_url=e.join_url, source=account.provider if account else "google",
        calendar=calendar.name if calendar and ctx.is_owner else None, account=account.external_account if account and ctx.is_owner else None, also_in=also, client=client[0].name if client else None, client_id=e.client_id, matter_id=e.matter_id,
        meeting_id=meeting[0].id if meeting else None, copies=copies, can_change=not why, why_not=why or None,
    )  # fmt: skip


def original(ctx: Ctx, e: m.CalendarEvent) -> m.CalendarEvent:
    """The event itself, or the one that it is a copy of. A meeting record never hangs on a copy, which can say only "Busy" and may be deleted by a rule."""
    link = ctx.db.scalar(select(L).where(L.label == e.label)) if e.label else None
    if link is None:
        return e
    source = ctx.all(E, E.calendar_id == link.source_calendar_id, E.external_id == link.source_external_id, limit=1)
    if not source:
        raise conflict("copy_without_original", "This is a copy, and its original is not in Stratum")
    return source[0]


def writable(ctx: Ctx) -> list[WritableCalendarOut]:
    """Calendars in which Stratum may make an event now. None while changing calendars is switched off."""
    out = []
    for c, a in ctx.db.execute(select(C, A).join(A, A.id == C.account_id).where(C.is_test).order_by(A.created_at, C.name)):
        try:
            calendar_write.allowed(ctx.db, c)
        except ApiError:
            continue
        out.append(WritableCalendarOut(id=c.id, name=c.name, account=a.external_account, source=a.provider))
    return out
