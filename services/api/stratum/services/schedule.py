"""When routine work runs. Each run is recorded under its London local date and time, so a second scheduler, a restart
or a clock change cannot run it twice."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .. import models as m
from ..jobs import enqueue
from .clock import zone
from .ops import put_setting


@dataclass(frozen=True)
class Schedule:
    name: str
    job: str
    label: str
    every: int | None = None  # minutes
    at: str | None = None  # London time
    weekday: int | None = None  # Monday is 0
    payload: tuple[tuple[str, Any], ...] = ()
    catch_up_hours: int = 6
    priority: str = "routine"


DEFAULTS = (
    Schedule("gmail", "sync.all", "Synchronise email", every=5, payload=(("kind", "sync.gmail"),)),
    Schedule("calendar", "sync.all", "Synchronise calendar", every=15, payload=(("kind", "sync.calendar"),)),
    Schedule("calendar_lists", "sync.all", "Refresh the list of calendars", every=360, payload=(("kind", "sync.calendar_lists"),)),
    Schedule("teams", "sync.all", "Check for Teams transcripts", every=15, payload=(("kind", "sync.teams"),)),
    Schedule("dropbox", "sync.all", "Synchronise Dropbox folders", every=60, payload=(("kind", "sync.dropbox"),)),
    Schedule("reminders", "notify.reminders", "Send reminders", every=5),
    Schedule("maintenance", "ops.maintenance", "Tidy temporary data", every=60),
    Schedule("morning", "report.morning", "Morning digest", at="07:00"),
    Schedule("tomorrow", "report.tomorrow", "Prepare tomorrow's meetings", at="18:00"),
    Schedule("weekly", "report.weekly", "Weekly review", at="16:00", weekday=4, catch_up_hours=48),
    Schedule("backup", "ops.backup", "Encrypted backup", at="02:00", catch_up_hours=20),
    Schedule("legal", "legal.refresh_due", "Check legal sources", at="03:00", catch_up_hours=20, priority="overnight"),
)


def configured(db: Session) -> list[Schedule]:
    row = db.get(m.Setting, "schedules")
    changes = row.value if row else {}
    out = []
    for s in DEFAULTS:
        c = changes.get(s.name, {})
        if c.get("enabled", True):
            out.append(Schedule(**{**s.__dict__, **{k: c[k] for k in ("every", "at", "weekday") if c.get(k) is not None}}))
    return out


def occurrence(s: Schedule, now: datetime) -> tuple[str, date] | None:
    """The latest due run, or None if there is none within the catch-up window."""
    local = now.astimezone(zone())
    if s.every:
        slot = int(now.timestamp()) // (s.every * 60)
        return f"slot:{s.every}:{slot}", local.date()
    assert s.at
    clock = time.fromisoformat(s.at)
    for back in range(8):
        day = local.date() - timedelta(days=back)
        if s.weekday is not None and day.weekday() != s.weekday:
            continue
        # In spring a missing local time maps to the hour after the change; in autumn fold=0 picks the first of two.
        due = datetime.combine(day, clock, zone()).astimezone(UTC)
        if due > now:
            continue
        return (f"day:{day.isoformat()}", day) if now - due <= timedelta(hours=s.catch_up_hours) else None
    return None


def tick(db: Session, now: datetime | None = None) -> list[str]:
    """Queue every due schedule exactly once."""
    from ..integrations import calendar_sync
    from . import folders, hearings

    now = now or m.now()
    started = []
    for s in configured(db):
        hit = occurrence(s, now)
        if hit is None:
            continue
        key, day = hit
        claimed = db.scalar(insert(m.ScheduleRun).values(schedule=s.name, occurrence=key).on_conflict_do_nothing().returning(m.ScheduleRun.id))
        if claimed is None:
            continue
        payload = {**dict(s.payload), **({"date": day.isoformat()} if s.job.startswith("report.") else {})}
        job = enqueue(db, s.job, payload, priority=s.priority, idempotency_key=f"schedule:{s.name}:{key}")
        run = db.get(m.ScheduleRun, claimed)
        assert run is not None
        run.job_id = job.id
        started.append(s.name)
    calendar_sync.start_due(db, now)
    folders.start_due(db, now)
    hearings.failed(db, now)
    hearings.start_due(db, now)
    db.execute(text("DELETE FROM schedule_runs WHERE occurrence LIKE 'slot:%' AND created_at < now() - interval '2 days'"))
    put_setting(db, "scheduler", {"seen_at": now.isoformat()})
    db.commit()
    return started
