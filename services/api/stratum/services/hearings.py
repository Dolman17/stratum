"""Which hearings the user chairs, when each is prepared, and how the finished script reaches them.

A meeting is only prepared by itself when its case and its chair are known from the existing appointment, or when a person confirmed
both. Everything is checked again just before a script is published, because hours may have passed since the work began."""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .. import models as m
from ..ai import local
from ..context import Ctx
from ..errors import conflict, invalid
from ..events import emit
from ..jobs import Defer, enqueue, heartbeat, job, notify
from . import analysis, folders, hearing_reader, hearing_settings, meetings, policies, register, scripts

AHEAD = timedelta(days=14)
CHAIRS = {"hearing": "hearing_chair", "appeal": "appeal_chair"}  # The meeting type, and the appointment that makes the user its chair.
UNDER_WAY = ("started", "adjourned", "finished")
PREPARED = ("ready", "incomplete")
ACTIVE = ("queued", "syncing", "reading", "writing")
HEARING_WORDS = re.compile(r"\b(hearing|disciplinary|grievance|appeal|capability|probation review|redundancy consultation|investigation meeting|investigatory)\b", re.I)


# --- What is known about a meeting ---------------------------------------------------------------------------------
def hearing_type(meeting: m.Meeting, matter: m.Matter | None) -> str:
    """The kind of script to start from. The chair can change it."""
    if meeting.meeting_type == "appeal":
        return "appeal"
    if meeting.meeting_type == "investigation_interview":
        return "witness" if re.search(r"\bwitness\b", meeting.title, re.I) else "investigation"
    if matter and matter.subtype in scripts.SUBTYPES:
        return scripts.SUBTYPES[matter.subtype]
    words = f"{meeting.title} {matter.title if matter else ''}".lower()
    for word, kind in (("appeal", "appeal"), ("disciplinary", "disciplinary"), ("grievance", "grievance"), ("capability", "capability"), ("probation", "probation"), ("redundancy", "redundancy"), ("sickness", "sickness"), ("absence", "sickness"), ("investigat", "investigation")):
        if word in words:
            return kind
    return "general"


def appointed(db: Session, meeting: m.Meeting) -> m.Assignment | None:
    """The recorded appointment that makes the user the chair. A title, an organiser or an invitation is not enough."""
    role = CHAIRS.get(meeting.meeting_type)
    if role is None or meeting.matter_id is None:
        return None
    return db.scalar(select(m.Assignment).where(m.Assignment.matter_id == meeting.matter_id, m.Assignment.role == role, m.Assignment.conflict_status != "declared"))


def occurrence(db: Session, meeting: m.Meeting) -> str:
    """The same for every copy of one calendar entry, and different for each date of a series."""
    e = db.get(m.CalendarEvent, meeting.calendar_event_id) if meeting.calendar_event_id else None
    if e is None:
        return hashlib.sha256(f"meeting:{meeting.id}".encode()).hexdigest()
    L = m.CalendarLink
    for _ in range(3):  # A copy that Stratum made stands for the event it was copied from.
        link = db.scalar(select(L).where(L.target_calendar_id == e.calendar_id, L.target_external_id == e.external_id)) if e.calendar_id else None
        source = db.scalar(select(m.CalendarEvent).where(m.CalendarEvent.calendar_id == link.source_calendar_id, m.CalendarEvent.external_id == link.source_external_id)) if link else None
        if source is None:
            break
        e = source
    if e.ical_uid:
        at = e.original_start or (e.starts_at if e.recurring_event_id else None)
        key = f"ical:{e.ical_uid}:{at.isoformat() if at else ''}"
    else:
        key = f"event:{e.calendar_id}:{e.external_id}"
    return hashlib.sha256(key.encode()).hexdigest()


def lead(plan: m.HearingPlan, s: hearing_settings.HearingSettings) -> timedelta:
    """Elapsed time, so a clock change between the two does not shorten or lengthen it."""
    return timedelta(minutes=plan.lead_minutes) if plan.lead_minutes else timedelta(hours=s.lead_hours)


def _stopped(db: Session, plan: m.HearingPlan, meeting: m.Meeting) -> tuple[str, str] | None:
    """Why this hearing is not to be prepared, as a state and a sentence."""
    if meeting.archived_at or meeting.status == "cancelled":
        return "cancelled", "The meeting was cancelled"
    e = db.get(m.CalendarEvent, meeting.calendar_event_id) if meeting.calendar_event_id else None
    if e and e.status == "cancelled":
        return "cancelled", "The calendar event was cancelled"
    if e and e.my_response == "declined":
        return "cancelled", "You declined the calendar event"
    matter = db.get(m.Matter, meeting.matter_id) if meeting.matter_id else None
    if matter and (matter.status == "closed" or matter.archived_at):
        return "cancelled", "The case is closed"
    if plan.chair == "someone_else":
        return "off", "Someone else chairs this meeting"
    if matter is None:
        return "needs_confirmation", "Choose the case this hearing belongs to"
    if plan.confirmed_at is None or plan.chair != "me":
        return "needs_confirmation", "Confirm that you chair this hearing"
    if plan.chair_basis == "appointment" and appointed(db, meeting) is None:
        return "needs_confirmation", "Your appointment as chair is no longer recorded in this case. Confirm that you chair this hearing"
    P, M = m.HearingPlan, m.Meeting
    first = db.scalar(select(M).join(P, P.meeting_id == M.id).where(P.occurrence == plan.occurrence, P.id != plan.id, M.matter_id == meeting.matter_id, M.status != "cancelled", M.archived_at.is_(None), (M.created_at < meeting.created_at) | ((M.created_at == meeting.created_at) & (M.id < meeting.id))).limit(1))
    if first is not None:
        return "duplicate", "This is another copy of a hearing that is already prepared"
    return None


def auto_key(meeting: m.Meeting) -> str:
    return f"{meeting.id}:{meeting.starts_at.isoformat()}:auto"


def settle(db: Session, plan: m.HearingPlan, meeting: m.Meeting, now: datetime, s: hearing_settings.HearingSettings) -> bool:
    """Bring the plan into line with the calendar, the case and the settings. Returns whether it may be prepared by itself."""
    if plan.state in UNDER_WAY:
        return False
    plan.matter_id, plan.occurrence = meeting.matter_id, occurrence(db, meeting)
    plan.prepare_at = meeting.starts_at - lead(plan, s)
    halt = _stopped(db, plan, meeting)
    if halt:
        plan.state, plan.detail = halt
        _cancel_runs(db, meeting.id, halt[1])
        return False
    run = db.scalar(select(m.PreparationRun).where(m.PreparationRun.meeting_id == meeting.id, m.PreparationRun.starts_at == meeting.starts_at).order_by(m.PreparationRun.created_at.desc()).limit(1))
    if run is None or run.status == "cancelled":
        _cancel_runs(db, meeting.id, "The hearing moved to another time")
    if run is not None and run.status in ACTIVE:
        plan.state, plan.detail = "preparing", None
        return False
    automatic = plan.automation == "on" or (plan.automation == "default" and s.prepare_automatically)
    if run is not None and run.status != "cancelled":
        if plan.state not in (*PREPARED, "failed"):
            plan.state, plan.detail = ("failed" if run.status == "failed" else run.status), run.error
        return False
    if meeting.starts_at <= now:
        plan.state, plan.detail = ("incomplete", "The hearing time has passed") if plan.script_id else ("missed", "The hearing time has passed. You can still prepare a script now")
        return False
    if not automatic:
        plan.state, plan.detail = ("ready", None) if plan.script_id else ("off", "Automatic preparation is off for this hearing")
        return False
    if plan.state != "scheduled":
        plan.state, plan.detail = "scheduled", None
    return True


def _cancel_runs(db: Session, meeting_id: uuid.UUID, why: str) -> None:
    for run in db.scalars(select(m.PreparationRun).where(m.PreparationRun.meeting_id == meeting_id, m.PreparationRun.status.in_(ACTIVE))):
        run.status, run.error, run.finished_at = "cancelled", why, m.now()


def owner_of(db: Session, meeting: m.Meeting) -> uuid.UUID | None:
    matter = db.get(m.Matter, meeting.matter_id) if meeting.matter_id else None
    return (matter.owner_id if matter else None) or db.scalar(select(m.User.id).where(m.User.role == "owner", m.User.is_active).order_by(m.User.created_at).limit(1))


def adopt(db: Session, meeting: m.Meeting) -> m.HearingPlan:
    """The plan of a meeting, made when it is first needed. Making one does not start anything."""
    P = m.HearingPlan
    matter = db.get(m.Matter, meeting.matter_id) if meeting.matter_id else None
    mine = appointed(db, meeting) is not None
    db.execute(insert(P).values(
        id=uuid.uuid4(), created_at=m.now(), updated_at=m.now(), version=1, client_id=meeting.client_id, matter_id=meeting.matter_id, meeting_id=meeting.id, hearing_type=hearing_type(meeting, matter), chair="me" if mine else "undecided",
        chair_user_id=owner_of(db, meeting) if mine else None, chair_basis="appointment" if mine else None, confirmed_at=m.now() if mine else None, automation="default", occurrence=occurrence(db, meeting), state="needs_confirmation", progress={},
    ).on_conflict_do_nothing(index_elements=["meeting_id"]))  # fmt: skip
    plan = db.scalar(select(P).where(P.meeting_id == meeting.id).with_for_update().execution_options(populate_existing=True))
    assert plan is not None
    return plan


# --- The scheduler ------------------------------------------------------------------------------------------------
def start_due(db: Session, now: datetime) -> int:
    """Called every few seconds by the scheduler, which runs whether or not anyone has Stratum open."""
    s, since = hearing_settings.load(db), hearing_settings.started(db, now)
    M, P = m.Meeting, m.HearingPlan
    new = db.scalars(select(M).outerjoin(P, P.meeting_id == M.id).where(P.id.is_(None), M.meeting_type.in_(tuple(CHAIRS)), M.status.in_(("planned", "prepared")), M.archived_at.is_(None), M.created_at >= since, M.created_at < M.starts_at, M.starts_at > now - timedelta(days=1), M.starts_at < now + AHEAD))
    for fresh in new.all():
        adopt(db, fresh)
    started = 0
    ids = db.scalars(select(P.id).join(M, M.id == P.meeting_id).where(P.state.not_in(UNDER_WAY), M.starts_at > now - timedelta(days=1), M.starts_at < now + AHEAD).order_by(M.starts_at)).all()
    for id_ in ids:
        plan = db.scalar(select(P).where(P.id == id_).with_for_update(skip_locked=True).execution_options(populate_existing=True))
        if plan is None:
            continue
        meeting = db.get(M, plan.meeting_id)
        assert meeting is not None
        ready = settle(db, plan, meeting, now, s)
        assert plan.prepare_at is not None
        if ready and plan.prepare_at <= now:
            late = now - plan.prepare_at > timedelta(minutes=2)
            started += queue_run(db, plan, meeting, auto_key(meeting), "late" if late else "scheduled", now, s) is not None
        elif plan.state == "needs_confirmation" and s.notify_attention and plan.prepare_at <= now + timedelta(hours=24):
            _tell(db, meeting, "confirm", f"Confirm the hearing: {meeting.title}")
        elif plan.state in PREPARED and s.refresh_evidence and plan.script_id and meeting.starts_at > now:
            started += _refresh(db, plan, meeting, now, s)
    return started


def inputs(db: Session, matter_id: uuid.UUID, docs: list[register.Doc]) -> str:
    """Changes whenever something that a script is made from changes."""
    A, E, D, S = m.Allegation, m.EvidenceLink, m.DocumentAnalysis, m.CaseSuggestion
    rows = [scripts.fingerprint(docs)]
    rows += [f"{a}:{v}" for a, v in db.execute(select(A.id, A.version).where(A.matter_id == matter_id, A.archived_at.is_(None)).order_by(A.id))]
    rows += [f"{a}:{v}" for a, v in db.execute(select(E.id, E.version).where(E.matter_id == matter_id, E.archived_at.is_(None)).order_by(E.id))]
    rows += [f"{v}" for v in db.scalars(select(D.source_version_id).where(D.matter_id == matter_id, D.status.in_(("done", "partial")), D.source_version_id.in_({d.version.id for d in docs if d.version})).order_by(D.source_version_id))]
    rows += [f"{v}" for v in db.scalars(select(S.id).where(S.matter_id == matter_id, S.status == "dismissed").order_by(S.id))]
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def _refresh(db: Session, plan: m.HearingPlan, meeting: m.Meeting, now: datetime, s: hearing_settings.HearingSettings) -> bool:
    assert meeting.matter_id is not None
    R = m.PreparationRun
    last = db.scalar(select(R).where(R.meeting_id == meeting.id, R.status.in_(("ready", "incomplete"))).order_by(R.created_at.desc()).limit(1))
    if last is None or last.fingerprint is None:
        return False
    mark = inputs(db, meeting.matter_id, policies.for_script(db, meeting.matter_id))
    if mark == last.fingerprint:
        return False
    # Wait until the new files were read, but not for ever.
    if _waiting(db, meeting.matter_id, s) and last.finished_at and now - last.finished_at < timedelta(minutes=30):
        return False
    return queue_run(db, plan, meeting, f"{meeting.id}:{meeting.starts_at.isoformat()}:evidence:{mark[:24]}", "evidence", now, s) is not None


def queue_run(db: Session, plan: m.HearingPlan, meeting: m.Meeting, key: str, trigger: str, now: datetime, s: hearing_settings.HearingSettings) -> m.PreparationRun | None:
    """Start one preparation. The unique key makes a second attempt from anywhere do nothing."""
    R = m.PreparationRun
    room = timedelta(minutes=s.wait_minutes)
    deadline = now + room if meeting.starts_at <= now else max(now + timedelta(minutes=2), min(now + room, now + (meeting.starts_at - now) / 2))
    id_ = db.scalar(insert(R).values(
        id=uuid.uuid4(), created_at=m.now(), updated_at=m.now(), version=1, client_id=meeting.client_id, matter_id=meeting.matter_id, meeting_id=meeting.id, key=key, trigger=trigger, starts_at=meeting.starts_at, status="queued",
        deadline=deadline, links={}, manifest=[], coverage={}, unresolved=[], provenance={},
    ).on_conflict_do_nothing(index_elements=["key"]).returning(R.id))  # fmt: skip
    if id_ is None:
        return None
    if plan.state not in UNDER_WAY:
        plan.state, plan.detail = "preparing", None
    enqueue(db, "hearing.prepare", {"run_id": str(id_)}, client_id=meeting.client_id, matter_id=meeting.matter_id, priority="interactive", idempotency_key=f"prepare:{id_}")
    emit(db, "meeting", {"id": str(meeting.id), "hearing": "preparing"}, meeting.client_id, meeting.matter_id)
    return db.get(R, id_)


def prepare_now(ctx: Ctx, plan: m.HearingPlan, meeting: m.Meeting) -> m.PreparationRun:
    """Asked for by the chair, also for a hearing that is under way or was missed. An existing script is never replaced by it."""
    R = m.PreparationRun
    running = ctx.db.scalar(select(R).where(R.meeting_id == meeting.id, R.status.in_(ACTIVE)).limit(1))
    if running is not None:
        return running
    if plan.chair == "someone_else":
        raise conflict("not_the_chair", "Someone else chairs this meeting. Change that first")
    if meeting.status == "cancelled" or plan.state == "duplicate":
        raise conflict("not_active", plan.detail or "The meeting was cancelled")
    if plan.chair != "me" or plan.confirmed_at is None:
        confirm(ctx, plan, "me")
    n = ctx.db.scalar(select(func.count()).select_from(R).where(R.meeting_id == meeting.id)) or 0
    now = m.now()
    run = queue_run(ctx.db, plan, meeting, f"{meeting.id}:{meeting.starts_at.isoformat()}:manual:{n}", "manual", now, hearing_settings.load(ctx.db))
    if run is None:
        raise conflict("already_started", "This hearing is already being prepared")
    ctx.audit("hearing.prepare", meeting)
    return run


def stop(ctx: Ctx, plan: m.HearingPlan, meeting: m.Meeting) -> None:
    active = select(m.PreparationRun.id).where(m.PreparationRun.meeting_id == meeting.id, m.PreparationRun.status.in_(ACTIVE))
    ids = list(ctx.db.scalars(active))
    if not ids:
        raise conflict("not_running", "Nothing is being prepared")
    for x in ctx.db.scalars(select(m.Job).where(m.Job.idempotency_key.in_([f"{k}:{i}" for i in ids for k in ("prepare", "write")]), m.Job.status.in_(("queued", "running")))):
        x.status, x.finished_at = "cancelled", m.now()
    for run in ctx.db.scalars(select(m.PreparationRun).where(m.PreparationRun.id.in_(ids))):  # Failed, not cancelled: a cancelled one would start again by itself.
        run.status, run.error, run.finished_at = "failed", "Stopped by you", m.now()
    if plan.state not in UNDER_WAY:
        plan.state, plan.detail = ("incomplete" if plan.script_id else "failed"), "You stopped the preparation" + (". The earlier script is still here" if plan.script_id else "")
    ctx.audit("hearing.stopped", meeting)


def confirm(ctx: Ctx, plan: m.HearingPlan, chair: str) -> None:
    plan.chair = chair
    plan.chair_user_id = ctx.user.id if chair == "me" else None
    plan.chair_basis = "confirmed" if chair != "undecided" else None
    plan.confirmed_at = m.now() if chair != "undecided" else None


# --- Preparation --------------------------------------------------------------------------------------------------
def _waiting(db: Session, matter_id: uuid.UUID, s: hearing_settings.HearingSettings) -> list[str]:
    """What is still being read for this case. Files that failed are not waited for."""
    out = []
    links = [x.id for x in register.links_of(db, matter_id)]
    n = db.scalar(select(func.count()).select_from(m.FolderItem).where(m.FolderItem.link_id.in_(links), m.FolderItem.state == "waiting", or_(m.FolderItem.retry_at.is_(None), m.FolderItem.retry_at <= m.now() + timedelta(minutes=5))))
    if n:
        out.append(f"{n} files are still being fetched from Dropbox")
    docs = register.eligible(db, matter_id)
    pending = sum(1 for d in register.documents(db, matter_id) if d.version and d.why_not() in ("not read", "not scanned") and d.version.scan_status != "infected" and d.version.extraction_status in ("pending", "processing"))
    if pending:
        out.append(f"{pending} files are still being read")
    if analysis.wanted(db, matter_id):
        A = m.DocumentAnalysis
        n = db.scalar(select(func.count()).select_from(A).where(A.matter_id == matter_id, A.status.in_(("waiting", "running")), A.source_version_id.in_({d.version.id for d in docs if d.version})))
        if n:
            out.append(f"{n} documents are still being analysed")
    return out


@job("hearing.prepare", "interactive")
def prepare(db: Session, row: m.Job) -> dict[str, Any]:
    """Fetch, read, write. Each step ends by giving the worker back, so nothing is held while files are on their way."""
    run = db.get(m.PreparationRun, uuid.UUID(row.payload["run_id"]))
    if run is None or run.status not in ACTIVE:
        return {"skipped": run.status if run else "missing"}
    s, now = hearing_settings.load(db), m.now()
    meeting = db.get(m.Meeting, run.meeting_id)
    assert meeting is not None and run.deadline is not None
    if stale := _stale(db, run, meeting):
        run.status, run.error, run.finished_at = "cancelled", stale, now
        return {"cancelled": stale}
    if run.status == "queued":
        if run.matter_id:
            register.refresh(db, run.matter_id)
            if run.trigger != "evidence":
                for link in register.links_of(db, run.matter_id):
                    if link.state == "active":
                        folders.start(db, link, "interactive")
        run.status = "syncing"
    if run.status == "syncing":
        behind = [x for x in register.links_of(db, run.matter_id) if x.state == "active" and (x.last_attempt_at is None or x.last_attempt_at < run.created_at or x.listing or (x.running_until and x.running_until > now))] if run.matter_id and run.trigger != "evidence" else []
        if behind and now < run.deadline:
            _pause(db, meeting, run, f"Fetching {behind[0].path}", 5)
        run.links = {str(x.id): {"path": x.path, "last_success_at": x.last_success_at.isoformat() if x.last_success_at else None, "error": x.last_error, "state": x.state, "fresh": bool(x.last_success_at and x.last_success_at >= run.created_at)} for x in (register.links_of(db, run.matter_id) if run.matter_id else [])}
        times = [x.last_success_at for x in (register.links_of(db, run.matter_id) if run.matter_id else []) if x.last_success_at]
        run.synced_at = min(times) if times else None
        run.status = "reading"
    if run.status == "reading":
        if run.matter_id:
            register.refresh(db, run.matter_id)
            if analysis.wanted(db, run.matter_id):
                analysis.plan_all(db, run.matter_id, "interactive")  # Each version is only read once, however often this asks.
        waiting = _waiting(db, run.matter_id, s) if run.matter_id else []
        why = hearing_reader.Reader(db, run.matter_id, meeting.id).why_not(db) if run.matter_id else None
        if waiting and why is not None:  # Nothing to gain from waiting for a model that is not there.
            waiting = [x for x in waiting if "analysed" not in x]
        if waiting and now < run.deadline:
            _pause(db, meeting, run, waiting[0], 10)
        run.status = "writing"
        run.unresolved = waiting
        if run.matter_id and why is None:
            enqueue(db, "hearing.write", {"run_id": str(run.id)}, client_id=run.client_id, matter_id=run.matter_id, priority="interactive", idempotency_key=f"write:{run.id}")
            _pause(db, meeting, run, "Writing the script", 15)
    # The model has its own worker. When it does not answer in time, a script made without it is published here.
    writer = db.scalar(select(m.Job).where(m.Job.idempotency_key == f"write:{run.id}"))
    limit = run.deadline + timedelta(minutes=s.wait_minutes)
    if meeting.starts_at > run.created_at:
        limit = min(limit, max(run.deadline, meeting.starts_at - timedelta(minutes=10)))
    if writer is not None and writer.status in ("queued", "running") and now < limit:
        _pause(db, meeting, run, "Writing the script", 15)
    if run.matter_id:
        policies.settle(db, run.matter_id, None, f"job:{row.id}")
    return write_script(db, row, run, None, "Neither Claude nor the local model was available, so the questions come only from what is recorded in the case" if s.engine == "claude" else "The local model was not available, so the questions come only from what is recorded in the case" if s.use_local_ai else "Local AI is switched off in Settings")


def _pause(db: Session, meeting: m.Meeting, run: m.PreparationRun, why: str, after: float) -> None:
    run.error = None
    plan = db.scalar(select(m.HearingPlan).where(m.HearingPlan.meeting_id == meeting.id))
    if plan is not None and plan.state == "preparing" and plan.detail != why:
        plan.detail = why
        emit(db, "meeting", {"id": str(meeting.id), "hearing": run.status}, meeting.client_id, meeting.matter_id)
    db.commit()
    raise Defer(why, after=after)


def _stale(db: Session, run: m.PreparationRun, meeting: m.Meeting) -> str | None:
    """Whether the world moved on while the work was going on."""
    plan = db.scalar(select(m.HearingPlan).where(m.HearingPlan.meeting_id == meeting.id))
    if plan is None:
        return "The hearing is not prepared any more"
    if meeting.starts_at != run.starts_at:
        return "The hearing moved to another time"
    if meeting.matter_id != run.matter_id:
        return "The meeting was filed with another case"
    halt = _stopped(db, plan, meeting)
    if halt and not (run.trigger == "manual" and halt[0] == "needs_confirmation" and plan.chair == "me"):
        return halt[1]
    return None


@job("hearing.write", "gpu")
def write(db: Session, row: m.Job) -> dict[str, Any]:
    run = db.get(m.PreparationRun, uuid.UUID(row.payload["run_id"]))
    if run is None or run.status not in ("writing", "incomplete"):
        return {"skipped": run.status if run else "missing"}
    try:
        who = hearing_reader.Reader(db, run.matter_id, run.meeting_id)
        if why := who.why_not(db):
            return {"unavailable": why}
        if run.matter_id and policies.settle(db, run.matter_id, who, f"job:{row.id}"):
            db.commit()
        return write_script(db, row, run, who, None)
    except local.NotReady as exc:
        db.rollback()
        return {"unavailable": str(exc)}  # The preparation sees that this ended, and publishes a script without the model.


def write_script(db: Session, row: m.Job, run: m.PreparationRun, model: hearing_reader.Reader | None, without: str | None) -> dict[str, Any]:
    """Write from one exact set of versions, then publish only if that set and the hearing are still what they were."""
    run_id, meeting = run.id, db.get(m.Meeting, run.meeting_id)
    assert meeting is not None
    plan = db.scalar(select(m.HearingPlan).where(m.HearingPlan.meeting_id == meeting.id))
    assert plan is not None
    matter = db.get(m.Matter, run.matter_id) if run.matter_id else None
    docs = policies.for_script(db, matter.id) if matter else []
    mark = inputs(db, matter.id, docs) if matter else None
    b = scripts.Builder(db, meeting, matter, plan.hearing_type, docs, beat=lambda **at: heartbeat(db, row, **at), holder=f"job:{row.id}")
    content = b.build(model)
    if plan.continues_id:
        content["sections"].insert(0, _recap(db, plan.continues_id))
    used, papers, by_hand = {d.version.id for d in docs if d.version}, scripts.manifest(docs), sum(1 for d in docs if d.doc.item_id is None)
    db.flush()
    db.expire_all()  # What was read before the work began may have changed since.
    # --- Publish. From here on, nothing slow happens. ---
    db.scalar(select(m.HearingPlan).where(m.HearingPlan.id == plan.id).with_for_update().execution_options(populate_existing=True))
    run = db.scalar(select(m.PreparationRun).where(m.PreparationRun.id == run_id).with_for_update().execution_options(populate_existing=True))  # type: ignore[assignment]
    if run.status == "cancelled" or (run.status in ("ready", "incomplete") and not (model is not None and run.provenance.get("without_model"))):
        db.rollback()
        return {"skipped": "already published or cancelled"}
    if stale := _stale(db, run, meeting):
        db.rollback()
        run = db.get(m.PreparationRun, run_id)  # type: ignore[assignment]
        run.status, run.error, run.finished_at = "cancelled", stale, m.now()
        return {"cancelled": stale}
    now_docs = policies.for_script(db, matter.id) if matter else []
    if used - {d.version.id for d in now_docs if d.version}:
        db.rollback()  # Something it rests on was withdrawn or replaced. Nothing of it is kept.
        raise Defer("The documents changed while the script was written. Writing it again", after=1)
    cover = register.coverage(db, matter.id) if matter else {"summary": "No case is linked", "complete": False}
    gaps = [*run.unresolved, *b.unresolved, *([without] if without else [])]
    run.manifest, run.fingerprint, run.coverage = papers, mark, cover
    run.provenance = {**b.provenance, "without_model": model is None, "manual_documents": by_hand, "written_at": m.now().isoformat()}
    if any(not x["fresh"] for x in run.links.values()):
        gaps.append("A linked folder could not be brought up to date, so newer files may be missing")
    run.unresolved, run.finished_at, run.error = list(dict.fromkeys(gaps)), m.now(), None
    whole = bool(docs) and cover["complete"] and model is not None and not gaps
    run.status = "ready" if whole else "incomplete"
    changes = _publish(db, plan, meeting, run, content, now_docs)
    detail: str | None = None if whole else ("No documents could be read, so this is a procedural outline" if not docs else str(cover["summary"]) if not cover["complete"] else "Some points need your attention")
    if plan.state not in UNDER_WAY:
        plan.state, plan.detail = run.status, detail
    s = hearing_settings.load(db)
    if run.trigger != "evidence" and (s.notify_ready if whole else s.notify_attention):
        _tell(db, meeting, "ready", f"{'Hearing script ready' if whole else 'Hearing script needs attention'}: {meeting.title}")
    elif changes and s.notify_attention:
        _tell(db, meeting, f"changes:{run.id}", f"New evidence suggests {changes} change{'s' if changes != 1 else ''}: {meeting.title}")
    emit(db, "meeting", {"id": str(meeting.id), "hearing": run.status}, meeting.client_id, meeting.matter_id)
    if plan.claude_approval_id and docs and plan.state not in UNDER_WAY:  # The script is there already. What Claude adds comes as suggestions.
        enqueue(db, "hearing.claude", {"run_id": str(run.id)}, client_id=run.client_id, matter_id=run.matter_id, max_attempts=1, idempotency_key=f"claude:{run.id}:{'plain' if model is None else 'model'}")
    return {"run": str(run.id), "status": run.status, "suggested_changes": changes}


def _publish(db: Session, plan: m.HearingPlan, meeting: m.Meeting, run: m.PreparationRun, content: dict[str, Any], docs: list[register.Doc]) -> int:
    """A first script is used straight away. After that, only suggestions are made."""
    now = db.get(m.ScriptVersion, plan.script_id) if plan.script_id else None
    origin = "generated" if docs else "outline"
    if now is None or (now.origin == "outline" and docs and plan.state not in UNDER_WAY):
        plan.script_id = scripts.save(db, meeting, content, origin, parent=now, run=run).id
        if plan.state in UNDER_WAY:
            plan.frozen_script_id = plan.script_id
        if meeting.status == "planned":
            meeting.status = "prepared"
        return 0
    return scripts.suggest(db, meeting, now, content, docs) if meeting.matter_id else 0


def _recap(db: Session, meeting_id: uuid.UUID) -> dict[str, Any]:
    """What was left open when the earlier session was adjourned."""
    before, plan = db.get(m.Meeting, meeting_id), db.scalar(select(m.HearingPlan).where(m.HearingPlan.meeting_id == meeting_id))
    script = db.get(m.ScriptVersion, plan.script_id) if plan and plan.script_id else None
    done = {k for k, v in (plan.progress.get("blocks", {}) if plan else {}).items() if v.get("state") == "covered"}
    left = [b["text"] for b in scripts.blocks(script.content).values() if b["type"] == "question" and b["id"] not in done] if script else []
    assert before is not None
    out = scripts.section("reconvened", "Continuing the hearing", [
        ("say", f"This hearing continues the one that began on {before.starts_at:%-d %B %Y} and was adjourned."),
        ("say", "Is there anything you would like to add about what was said last time, or anything that has changed since?"),
    ])  # fmt: skip
    if left:
        out["blocks"].append(scripts.block("reconvened.left", "prompt", "Questions that were not marked as covered last time:\n" + "\n".join(f"• {x[:300]}" for x in left[:30]), "case_record"))
    return out


def _tell(db: Session, meeting: m.Meeting, what: str, title: str) -> None:
    """Once for each hearing time and reason, however often the work is repeated."""
    user = owner_of(db, meeting)
    if user:
        notify(db, user, "hearing", title, f"/meetings/{meeting.id}?tab=script", f"hearing-{what}:{meeting.id}:{meeting.starts_at.isoformat()}", meeting.client_id)


def failed(db: Session, now: datetime) -> int:
    """A preparation whose job died is shown as failed. The last good script stays, and the chair is told once."""
    R, J = m.PreparationRun, m.Job
    rows = db.scalars(select(R).join(J, J.idempotency_key == func.concat("prepare:", R.id)).where(R.status.in_(ACTIVE), J.status.in_(("dead", "cancelled")))).all()
    for run in rows:
        meeting, plan = db.get(m.Meeting, run.meeting_id), db.scalar(select(m.HearingPlan).where(m.HearingPlan.meeting_id == run.meeting_id))
        job_row = db.scalar(select(J).where(J.idempotency_key == f"prepare:{run.id}"))
        assert meeting is not None and plan is not None and job_row is not None
        stopped = job_row.status == "cancelled"
        run.status, run.error, run.finished_at = "cancelled" if stopped else "failed", "Stopped by you" if stopped else (job_row.error or "The preparation failed")[:500], now
        if plan.state not in UNDER_WAY:
            plan.state, plan.detail = ("incomplete" if plan.script_id else "failed"), "Preparation was stopped" if stopped else "The last preparation failed. " + ("The earlier script is still here" if plan.script_id else "Try again with Prepare now")
        if not stopped and hearing_settings.load(db).notify_attention:
            _tell(db, meeting, "failed", f"Hearing preparation failed: {meeting.title}")
    return len(rows)


# --- During the hearing -------------------------------------------------------------------------------------------
def act(ctx: Ctx, plan: m.HearingPlan, meeting: m.Meeting, action: str) -> None:
    now = m.now()
    allowed = {"start": plan.state not in UNDER_WAY and meeting.status != "cancelled", "adjourn": plan.state == "started", "resume": plan.state in ("adjourned", "finished"), "finish": plan.state in ("started", "adjourned")}
    if not allowed[action]:
        raise conflict("not_possible", f"This hearing is {plan.state.replace('_', ' ')}")
    if action == "start":
        if plan.script_id is None:
            raise conflict("no_script", "Prepare a script first")
        plan.frozen_script_id, plan.started_at = plan.script_id, now
        meeting.status = "in_progress"
    elif action == "finish":
        plan.finished_at, meeting.status = now, "completed"
    elif action == "resume":
        plan.finished_at, meeting.status = None, "in_progress"
    plan.state, plan.detail = {"start": "started", "adjourn": "adjourned", "resume": "started", "finish": "finished"}[action], None
    plan.progress = {**plan.progress, "log": [*plan.progress.get("log", []), {"event": action, "at": now.isoformat()}]}
    _cancel_runs(ctx.db, meeting.id, "The hearing started")
    ctx.audit(f"hearing.{action}", meeting)


def mark(plan: m.HearingPlan, block_id: str | None, state: str | None, note: str | None, current: str | None, known: set[str]) -> None:
    """Merge one change of the chair's progress, so that two windows do not undo each other."""
    if (block_id and block_id not in known) or (current and current not in known):
        raise invalid("That part is not in the script", block_id="Unknown")
    p = {**plan.progress, "blocks": dict(plan.progress.get("blocks", {}))}
    if block_id:
        entry = {**p["blocks"].get(block_id, {}), "at": m.now().isoformat()}
        if state is not None:
            entry["state"] = None if state == "open" else state
        if note is not None:
            entry["note"] = note
        p["blocks"][block_id] = entry
    if current:
        p["current"] = current
    plan.progress = p


def reconvene(ctx: Ctx, meeting: m.Meeting, starts_at: datetime, ends_at: datetime | None, join_url: str | None) -> m.Meeting:
    """A further session is a meeting of its own, with its own script, transcript and record."""
    if starts_at <= m.now():
        raise invalid("Choose a time in the future", starts_at="Already past")
    if ends_at and ends_at <= starts_at:
        raise invalid("The meeting ends before it starts", ends_at="Before the start")
    row = m.Meeting(client_id=meeting.client_id, matter_id=meeting.matter_id, title=f"{meeting.title} (reconvened)"[:500], starts_at=starts_at, ends_at=ends_at, timezone=meeting.timezone, organiser=meeting.organiser, join_url=join_url,
                    meeting_type=meeting.meeting_type, checklist=meetings.new_checklist(meeting.meeting_type))  # fmt: skip
    ctx.check_refs(row)
    ctx.db.add(row)
    ctx.db.flush()
    old, plan = adopt(ctx.db, meeting), adopt(ctx.db, row)
    plan.continues_id, plan.hearing_type = meeting.id, old.hearing_type
    confirm(ctx, plan, "me" if old.chair == "me" else old.chair)
    settle(ctx.db, plan, row, m.now(), hearing_settings.load(ctx.db))
    ctx.audit("hearing.reconvened", row, details={"continues": str(meeting.id)})
    return row


# --- What needs a decision ----------------------------------------------------------------------------------------
def candidates(ctx: Ctx, now: datetime) -> list[dict[str, Any]]:
    """Upcoming meetings and calendar entries that look like hearings and are not set up. Only a suggestion: nothing is made."""
    M, E, P = m.Meeting, m.CalendarEvent, m.HearingPlan
    out: list[dict[str, Any]] = []
    for x in ctx.all(M, M.starts_at > now, M.starts_at < now + timedelta(days=60), M.status.in_(("planned", "prepared")), M.archived_at.is_(None), M.id.not_in(select(P.meeting_id)), order=M.starts_at):
        if x.meeting_type in CHAIRS or HEARING_WORDS.search(x.title):
            out.append({"meeting_id": x.id, "event_id": None, "title": x.title, "starts_at": x.starts_at, "client_id": x.client_id, "matter_id": x.matter_id})
    copies = {(a, b) for a, b in ctx.db.execute(select(m.CalendarLink.target_calendar_id, m.CalendarLink.target_external_id))}
    seen: set[tuple[str, datetime]] = set()
    if ctx.is_owner:
        for e in ctx.all(E, E.starts_at > now, E.starts_at < now + timedelta(days=60), E.status != "cancelled", E.all_day.is_(False), E.id.not_in(select(M.calendar_event_id).where(M.calendar_event_id.is_not(None))), order=E.starts_at):
            if (e.calendar_id, e.external_id) in copies or e.label or e.my_response == "declined" or not HEARING_WORDS.search(e.title) or (e.ical_uid and (e.ical_uid, e.starts_at) in seen):
                continue
            if e.ical_uid:
                seen.add((e.ical_uid, e.starts_at))
            out.append({"meeting_id": None, "event_id": e.id, "title": e.title, "starts_at": e.starts_at, "client_id": e.client_id, "matter_id": e.matter_id})
    return sorted(out, key=lambda x: x["starts_at"])[:50]
