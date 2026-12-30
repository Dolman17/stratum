"""Changes to a calendar at Google or Microsoft: approved, written once, and found again when the reply was lost.

Writing is off. While it is, nothing can be prepared, approved or written, and the permission is not even offered.
When it is set to "test", only calendars that the owner has marked as test calendars can be written to."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import approvals
from .. import models as m
from ..context import Ctx
from ..crypto import canonical_hash
from ..errors import ApiError, conflict, invalid
from ..events import emit
from ..jobs import Permanent, Retry, enqueue, job, notify
from ..services.clock import zone
from ..services.ops import put_setting
from . import google, microsoft
from .base import AuthExpired, Changed, ProviderError, Temporary, Uncertain, require
from .sync import _store_event, api_for

ACTION = "calendar.write"
ATTEMPTS = 6
Availability = Literal["free", "tentative", "busy", "out_of_office", "working_elsewhere"]


# --- What may be written ----------------------------------------------------------------------------------------
def mode(db: Session) -> str:
    row = db.get(m.Setting, "calendar_writing")
    return row.value.get("mode", "off") if row else "off"


def require_on(db: Session) -> None:
    if mode(db) != "test":  # The only other value so far. Real calendars need a change to this rule, not to a setting.
        raise conflict("calendar_writing_off", "Changing calendars is switched off")


def allowed(db: Session, calendar: m.Calendar) -> m.IntegrationAccount:
    """The account to write with. Checked when a change is prepared, when it is carried out, and again just before it is written."""
    require_on(db)
    account = db.get(m.IntegrationAccount, calendar.account_id)
    if account is None or account.archived_at or account.status not in ("connected", "error"):
        raise conflict("not_connected", "Connect this calendar's account again first")
    require(account, "calendar_write", "change calendar events")
    if not calendar.is_test:
        raise conflict("not_a_test_calendar", "Only calendars that you marked as test calendars can be changed")
    if calendar.missing_since or calendar.access != "owner":
        raise conflict("calendar_not_writable", "Only calendars that belong to this account can be changed")
    return account


def installation(db: Session) -> str:
    """Names this copy of Stratum in the labels that it puts on events, so that two copies cannot mistake each other's."""
    row = db.get(m.Setting, "installation")
    if row is None:
        put_setting(db, "installation", {"id": uuid.uuid4().hex[:12]})
        row = db.get(m.Setting, "installation")
    assert row is not None
    return row.value["id"]


def new_label(db: Session) -> str:
    return f"{installation(db)}:{uuid.uuid4().hex}"


# --- One change, prepared for approval --------------------------------------------------------------------------
class ChangeIn(BaseModel):
    """To create, give a calendar. To change or delete, give an event and only the details that change."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["create", "change", "delete"]
    calendar_id: uuid.UUID | None = None
    event_id: uuid.UUID | None = None
    title: str | None = Field(None, min_length=1, max_length=500)
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    start_date: date | None = Field(None, description="The first day of an all-day event")
    end_date: date | None = Field(None, description="The last day of an all-day event")
    location: str | None = Field(None, max_length=1000)
    description: str | None = Field(None, max_length=8000)
    availability: Availability | None = None
    private: bool | None = None


class ChangeOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    action: str
    calendar_id: uuid.UUID
    title: str | None
    state: str
    error: str | None


def _fields(body: ChangeIn) -> dict[str, Any]:
    given = body.model_fields_set
    out: dict[str, Any] = {k: getattr(body, k) for k in ("title", "location", "description", "availability", "private") if k in given}
    for k in ("title", "availability", "private"):
        if k in out and out[k] is None:
            raise invalid("Enter a value, or leave it out", **{k: "Required"})
    times, days = {"starts_at", "ends_at"} & given, {"start_date", "end_date"} & given
    if times and days:
        raise invalid("Choose times or whole days, not both", start_date="Not with times")
    if days:
        if not body.start_date or not body.end_date:
            raise invalid("Enter the first and the last day", end_date="Required")
        if body.end_date < body.start_date:
            raise invalid("The event ends before it starts", end_date="Before the first day")
        out |= {"all_day": True, "start": body.start_date.isoformat(), "end": (body.end_date + timedelta(days=1)).isoformat()}
    if times:
        if not body.starts_at or not body.ends_at:
            raise invalid("Enter the start and the end", ends_at="Required")
        if body.ends_at <= body.starts_at:
            raise invalid("The event ends before it starts", ends_at="Before the start")
        out |= {"all_day": False, "start": body.starts_at.astimezone(UTC).isoformat(), "end": body.ends_at.astimezone(UTC).isoformat()}
    return out


def current(event: Any) -> dict[str, Any]:
    """An event, stored or just read, in the form that changes are written in."""
    get: Any = event.get if isinstance(event, dict) else lambda k: getattr(event, k)
    day = bool(get("all_day") and get("start_date"))
    return {
        "title": get("title"), "location": get("location"), "description": get("description"), "availability": get("availability"), "private": get("visibility") == "private", "all_day": day,
        "start": get("start_date").isoformat() if day else get("starts_at").astimezone(UTC).isoformat(), "end": get("end_date").isoformat() if day else get("ends_at").astimezone(UTC).isoformat(),
    }  # fmt: skip


def _plain(provider: str, fields: dict[str, Any]) -> dict[str, Any]:
    """For comparing what was asked for with what a provider kept: Google knows only free and busy, and spacing in a text may change."""
    out = dict(fields)
    if provider == "google" and "availability" in out:
        out["availability"] = "free" if out["availability"] == "free" else "busy"
    for k in ("location", "description"):
        if k in out:
            out[k] = " ".join((out[k] or "").split())
    return out


def matches(provider: str, fields: dict[str, Any], event: dict[str, Any]) -> bool:
    now = _plain(provider, current(event))
    return all(now[k] == v for k, v in _plain(provider, fields).items())


def fingerprint(fields: dict[str, Any]) -> str:
    """Spacing and empty details do not count, because providers change them."""
    return canonical_hash(_plain("", fields))


def when(f: dict[str, Any]) -> str:
    if f["all_day"]:
        a, b = date.fromisoformat(f["start"]), date.fromisoformat(f["end"]) - timedelta(days=1)
        return f"{a.day} {a:%B %Y}, all day" if a == b else f"{a.day} {a:%B %Y} to {b.day} {b:%B %Y}, all day"
    a2, b2 = (datetime.fromisoformat(f[k]).astimezone(zone()) for k in ("start", "end"))
    return f"{a2.day} {a2:%B %Y, %H:%M} to {f'{b2:%H:%M}' if a2.date() == b2.date() else f'{b2.day} {b2:%B %Y, %H:%M}'} London time"


def _shown(f: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {k: f[k] for k in ("title", "location", "description", "private") if k in f}
    if "availability" in f:
        out["availability"] = f["availability"].replace("_", " ")
    if "start" in f:
        out["when"] = when(f)
    return out


def _calendar_of(ctx: Ctx, event: m.CalendarEvent) -> m.Calendar:
    if event.calendar_id is None or event.status == "cancelled" or not event.change_version:
        raise conflict("event_not_ready", "Synchronise this calendar first")
    return ctx.get(m.Calendar, event.calendar_id)


def _guests(event: m.CalendarEvent, account: m.IntegrationAccount) -> list[str]:
    """Those who are emailed about a change."""
    guests = sorted(a for a in event.attendees if a != account.external_account)
    if (guests or event.organiser) and event.is_organiser is False:
        raise conflict("not_organiser", "Someone else organises this event. Answer or change it in your calendar")
    return guests


def check_event(ctx: Ctx, event: m.CalendarEvent) -> None:
    """Raises the reason when this event cannot be changed from here."""
    _guests(event, allowed(ctx.db, _calendar_of(ctx, event)))


def request(ctx: Ctx, body: ChangeIn) -> m.Approval:
    """Store the change, and ask for approval of exactly that."""
    require_on(ctx.db)
    fields, guests, event = _fields(body), [], None
    if body.action == "create":
        if body.calendar_id is None or body.event_id:
            raise invalid("Choose a calendar", calendar_id="Required")
        if "title" not in fields or "start" not in fields:
            raise invalid("Enter a title and a time", title="Required")
        calendar = ctx.get(m.Calendar, body.calendar_id)
        fields = {"location": None, "description": None, "availability": "busy", "private": False, **fields}
    else:
        if body.event_id is None or body.calendar_id:
            raise invalid("Choose an event", event_id="Required")
        event = ctx.get(m.CalendarEvent, body.event_id)
        calendar = _calendar_of(ctx, event)
    account = allowed(ctx.db, calendar)
    summary: dict[str, Any] = {"account": account.external_account, "calendar": calendar.name}
    if event is None:
        summary |= {"new_event": _shown(fields)}
    else:
        before = current(event)
        if body.action == "delete":
            if fields:
                raise invalid("Only choose the event to delete it", action="Nothing else is needed")
            summary |= {"delete_event": _shown(before)}
        else:
            fields = {k: v for k, v in fields.items() if before[k] != v}
            if {"all_day", "start", "end"} & fields.keys():
                fields |= {k: body_time for k, body_time in _fields(body).items() if k in ("all_day", "start", "end")}
            if not fields:
                raise invalid("Nothing would change", action="Same as now")
            if account.provider == "microsoft" and "description" in fields and event.join_url:
                raise conflict("keeps_meeting_link", "Changing this description would remove its online meeting link. Change it in Outlook")
            old, new = _shown({k: before[k] for k in fields}), _shown(fields)
            summary |= {"event": f"{event.title}, {when(before)}", "change": {k: {"from": old[k], "to": new[k]} for k in new}}
        guests = _guests(event, account)
        if event.recurring_event_id:
            summary["repeats"] = "Only this date changes. The rest of the series stays as it is"
        summary["guests_who_are_emailed"] = guests
    data: dict[str, Any] = {
        "action": body.action, "calendar_id": str(calendar.id), "external_id": event.external_id if event else (uuid.uuid4().hex if account.provider == "google" else None),
        "label": None if event else new_label(ctx.db), "version": event.change_version if event else None, "fields": fields, "guests": guests, "quiet": False, "link_id": None,
    }  # fmt: skip
    row = approvals.request(ctx, ACTION, event.id if event else calendar.id, data, summary, event.client_id if event else None)
    ctx.db.add(m.Outbox(topic=ACTION, idempotency_key=f"{ACTION}:{row.id}", payload=data))
    return row


def execute(ctx: Ctx, approval: m.Approval) -> m.Job:
    box = ctx.db.scalar(select(m.Outbox).where(m.Outbox.idempotency_key == f"{ACTION}:{approval.id}").with_for_update())
    if box is None:
        raise conflict("approval_required", "This change is no longer prepared. Start again")
    allowed(ctx.db, ctx.get(m.Calendar, box.payload["calendar_id"]))
    approvals.consume(ctx.db, approval.id, ACTION, approval.target_id, box.payload)
    ctx.audit("calendar.approved_write", None, client_id=approval.client_id, details={"action": box.payload["action"], "calendar_id": box.payload["calendar_id"], "guests": len(box.payload["guests"])})
    return _enqueue(ctx.db, box)


def _enqueue(db: Session, box: m.Outbox) -> m.Job:
    return enqueue(db, ACTION, {"outbox_id": str(box.id)}, priority="interactive", max_attempts=ATTEMPTS)


# --- Copies -----------------------------------------------------------------------------------------------------
def write_copy(db: Session, link: m.CalendarLink, action: Literal["create", "change", "delete"], fields: dict[str, Any], authority: dict[str, str], source_version: str | None = None) -> m.Job:
    """Queue one write to a copy, by the approved policy or the approval of a deletion. Either is checked again before it is written. Copies have no guests and no reminders."""
    target = db.get(m.Calendar, link.target_calendar_id)
    assert target is not None
    provider = allowed(db, target).provider
    if action == "create" and provider == "google" and link.target_external_id is None:
        link.target_external_id = uuid.uuid4().hex
    data: dict[str, Any] = {"action": action, "calendar_id": str(target.id), "external_id": link.target_external_id, "label": link.label if action == "create" else None, "version": link.target_version,
            "fields": fields, "guests": [], "quiet": True, "link_id": str(link.id),
            "authority": authority, "was": link.fingerprint, "wanted": fingerprint(fields) if fields else None, "source_version": source_version}  # fmt: skip
    box = m.Outbox(topic=ACTION, idempotency_key=f"{ACTION}:copy:{uuid.uuid4()}", payload=data)
    db.add(box)
    db.flush()
    return _enqueue(db, box)


# --- Writing ----------------------------------------------------------------------------------------------------
@job(ACTION, "ingestion")
def deliver(db: Session, row: m.Job) -> dict[str, Any]:
    box = db.scalar(select(m.Outbox).where(m.Outbox.id == uuid.UUID(row.payload["outbox_id"])).with_for_update())
    if box is None or box.state in ("delivered", "failed"):
        return {"skipped": True}
    data = box.payload
    calendar = db.get(m.Calendar, uuid.UUID(data["calendar_id"]))
    assert calendar is not None
    tried, looked = box.attempts > 0, False
    try:
        account = allowed(db, calendar)
        writer = _Writer({"google": google, "microsoft": microsoft}[account.provider], account.provider, api_for(db, account), calendar, data)
        done, event = writer.look(tried)
        looked = True
        if not done:
            if data["link_id"]:
                _policy(db, data)
            box.attempts += 1
            box.state = "uncertain"  # Stays so if this process dies during the call.
            db.commit()
            event = writer.write()
        return _finish(db, box, account, calendar, event)
    except (Uncertain, Temporary) as exc:
        db.rollback()
        box = db.get(m.Outbox, box.id, populate_existing=True)
        assert box is not None
        if isinstance(exc, Temporary) and not tried and box.state == "uncertain":  # The provider refused the only attempt, so nothing was written.
            box.state, box.attempts = "pending", 0
        last = row.attempts >= row.max_attempts
        if last:
            _problem(db, box, "was not confirmed. Check it" if box.state == "uncertain" else "could not be written", str(exc), "uncertain" if box.state == "uncertain" else "failed", exc)
        db.commit()
        raise Retry(str(exc), getattr(exc, "after", None) or 60) from exc
    except (ProviderError, ApiError) as exc:
        db.rollback()
        box = db.get(m.Outbox, box.id, populate_existing=True)
        assert box is not None
        # An earlier attempt may have got through unless the provider has now said how the event stands.
        doubt = tried and not isinstance(exc, Changed) and not (looked and isinstance(exc, ApiError))
        _problem(db, box, "was not confirmed. Check it" if doubt else "was not written", str(exc), "uncertain" if doubt else "failed", exc)
        if isinstance(exc, Changed) and calendar.is_read:
            enqueue(db, "sync.calendar", {"account_id": str(calendar.account_id)})
        db.commit()
        raise Permanent(str(exc)) from exc


def _sync() -> Any:
    from . import calendar_sync

    return calendar_sync


def _policy(db: Session, data: dict[str, Any]) -> None:
    link = db.get(m.CalendarLink, uuid.UUID(data["link_id"]))
    assert link is not None
    _sync().may_write(db, link, data)


class _Writer:
    def __init__(self, provider: Any, name: str, api: Any, calendar: m.Calendar, data: dict[str, Any]):
        self.provider, self.name, self.api, self.calendar, self.data = provider, name, api, calendar, data
        self.version = data["version"]

    def look(self, tried: bool) -> tuple[bool, dict[str, Any] | None]:
        """How the event stands before anything is written, and whether that already is what was asked for."""
        d = self.data
        if d["action"] == "create":
            found = self.provider.written(self.api, self.calendar, d["external_id"], d["label"]) if tried else None
            if found and found.get("label") != d["label"]:
                raise Changed("Another event has this ID. Nothing was written")
            return found is not None, found
        found = self.provider.written(self.api, self.calendar, d["external_id"])
        unclear = ". An earlier attempt had no reply, so look at the event before you try again"
        gone = found is None or found["status"] == "cancelled"
        if d["action"] == "delete" and gone:
            return True, None
        if gone:
            raise Changed("The event was deleted in the meantime" + (unclear if tried else ". Nothing was written"))
        assert found is not None
        if tried and d["action"] == "change" and matches(self.name, d["fields"], found):
            return True, found
        if d.get("was") and fingerprint(current(found)) == d["was"]:
            self.version = found["change_version"]  # Only the version was raised. The copy still is what Stratum wrote.
        elif found["change_version"] != d["version"]:
            raise Changed("The event was changed in the meantime" + (unclear if tried else ". Nothing was written"))
        return False, found

    def write(self) -> dict[str, Any] | None:
        d, guests = self.data, bool(self.data["guests"])
        if d["action"] == "create":
            return self.provider.create(self.api, self.calendar, d["external_id"], d["label"], d["fields"], d["quiet"])
        if d["action"] == "change":
            return self.provider.change(self.api, self.calendar, d["external_id"], self.version, d["fields"], guests)
        self.provider.remove(self.api, self.calendar, d["external_id"], self.version, guests)
        return None


def _finish(db: Session, box: m.Outbox, account: m.IntegrationAccount, calendar: m.Calendar, event: dict[str, Any] | None) -> dict[str, Any]:
    data = box.payload
    if event and event["status"] == "cancelled":  # Created by a lost attempt, and deleted by hand since.
        event = None
    external_id = event["external_id"] if event else data["external_id"]
    if data["link_id"] and (link := db.get(m.CalendarLink, uuid.UUID(data["link_id"]))):
        link.target_external_id = external_id
        link.target_version = event["change_version"] if event else None
        link.fingerprint = fingerprint(current(event)) if event else None
        link.state = "active" if event else "removed"
        link.wanted, link.source_version, link.failures = data["wanted"], data["source_version"], 0
        _sync().settle_link(db, link, "written")
    if external_id:
        _store_event(db, account, calendar, event or {"external_id": external_id, "status": "cancelled"})
    box.state, box.delivered_at = "delivered", m.now()
    box.payload = {**data, "external_id": external_id, "fields": {}, "guests": [], "error": None}  # The content is no longer needed.
    emit(db, "calendar", {"changed": 1})
    return {"written": data["action"]}


def _problem(db: Session, box: m.Outbox, what: str, error: str, state: str, exc: Exception | None = None) -> None:
    box.state = state
    box.payload = {**box.payload, "error": error[:300]}
    if box.payload["link_id"]:  # Shown with the synchronisation that it belongs to, not one by one.
        if link := db.get(m.CalendarLink, uuid.UUID(box.payload["link_id"])):
            if state == "uncertain":
                link.state = "held"
                _sync().raise_conflict(db, "uncertain", link)
                return
            _sync().settle_link(db, link, "looked")
            if not link.fingerprint:
                link.state = "pending"  # There is no copy yet.
            elif isinstance(exc, Changed):
                link.state = "held"  # The next run looks at what happened to it.
            elif link.state == "held":
                link.state = "active"
            if isinstance(exc, ProviderError) and not isinstance(exc, (Temporary, AuthExpired)):
                link.failures += 1  # Tried again by the next runs, but not for ever.
                if link.failures >= _sync().TRIES:
                    link.state = "held"
                    _sync().raise_conflict(db, "failed", link)
        return
    for uid in db.scalars(select(m.User.id).where(m.User.role == "owner", m.User.is_active)):
        notify(db, uid, "calendar", f"A calendar change {what}", "/calendar", f"calendar-write:{uid}:{box.id}:{box.attempts}:{state}")


# --- After a problem --------------------------------------------------------------------------------------------
def unfinished(db: Session) -> list[ChangeOut]:
    O = m.Outbox  # noqa: E741, N806
    rows = db.scalars(select(O).where(O.topic == ACTION, O.payload["link_id"].astext.is_(None), O.payload["dismissed"].astext.is_(None), O.state.in_(("uncertain", "failed"))).order_by(O.created_at.desc()).limit(100))
    return [ChangeOut(id=r.id, created_at=r.created_at, action=r.payload["action"], calendar_id=r.payload["calendar_id"], title=r.payload["fields"].get("title"), state=r.state, error=r.payload.get("error")) for r in rows]


def check_again(ctx: Ctx, id_: uuid.UUID) -> m.Job:
    box = ctx.db.scalar(select(m.Outbox).where(m.Outbox.id == id_, m.Outbox.topic == ACTION).with_for_update())
    if box is None or box.state != "uncertain":
        raise conflict("not_uncertain", "This change is not in doubt")
    waiting = ctx.db.scalar(select(m.Job).where(m.Job.kind == ACTION, m.Job.status.in_(("queued", "running")), m.Job.payload["outbox_id"].astext == str(box.id)).limit(1))
    ctx.audit("calendar.check_write", None, details={"action": box.payload["action"], "calendar_id": box.payload["calendar_id"]})
    return waiting or _enqueue(ctx.db, box)


def dismiss(ctx: Ctx, id_: uuid.UUID) -> None:
    """Take a failed change off the list. One that is in doubt stays until it has been checked."""
    box = ctx.db.scalar(select(m.Outbox).where(m.Outbox.id == id_, m.Outbox.topic == ACTION).with_for_update())
    if box is None or box.state != "failed" or box.payload["link_id"]:
        raise conflict("not_failed", "Only a change that failed can be taken off the list")
    box.payload = {**box.payload, "dismissed": True, "fields": {}, "guests": []}  # The content is no longer needed.
    ctx.audit("calendar.dismiss_write", None, details={"action": box.payload["action"], "calendar_id": box.payload["calendar_id"]})
