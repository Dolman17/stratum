"""My Day, digests, weekly review and client reports. Everything listed is a stored fact, not a prediction."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import models as m
from ..context import Ctx
from ..events import emit
from ..jobs import job, notify
from . import meetings
from .clock import day_bounds, today
from .intake import TO_ASSESS

RANK = {"urgent": 0, "high": 1, "normal": 2, "low": 3}


def _iso(at: datetime | None) -> str | None:
    return at.isoformat() if at else None


def calendar_events(ctx: Ctx, *where: Any, meetings: Any = ()) -> list[m.CalendarEvent]:
    """Events to show: from calendars that are read, not cancelled, not declined, not a copy that Stratum made, each meeting once, and none that has a meeting record in ``meetings``."""
    E, C = m.CalendarEvent, m.Calendar
    read = E.calendar_id.is_(None) | E.calendar_id.in_(select(C.id).where(C.is_read))
    copies = select(m.CalendarLink.label)
    original = E.label.is_(None) | E.label.not_in(copies)
    rows = ctx.all(E, *where, original, E.status != "cancelled", E.my_response.is_distinct_from("declined"), read, order=E.starts_at)
    same = lambda e: (e.ical_uid, e.starts_at) if e.ical_uid else e.id  # noqa: E731
    linked = {x.calendar_event_id for x in meetings}
    # The copy that was filed under a client comes first, so that it is the one that stays.
    seen = {same(e) for e in rows if e.id in linked}
    out = []
    for e in sorted(rows, key=lambda e: (e.client_id is None, e.starts_at)):
        if same(e) not in seen:
            seen.add(same(e))
            out.append(e)
    return sorted(out, key=lambda e: e.starts_at)


def _agenda(ctx: Ctx, start: datetime, end: datetime, who: Any) -> list[dict[str, Any]]:
    """Meeting records and calendar events that touch a period, each once, whole days first."""
    M, E = m.Meeting, m.CalendarEvent  # noqa: N806
    meets = ctx.all(M, M.starts_at < end, or_(M.ends_at > start, M.starts_at >= start), M.status != "cancelled", M.archived_at.is_(None))
    events = calendar_events(ctx, E.starts_at < end, E.ends_at > start, meetings=meets)
    line = lambda kind, x, whole, busy: {"kind": kind, "id": str(x.id), "title": x.title, "starts_at": _iso(x.starts_at), "ends_at": _iso(x.ends_at), "status": x.status, "join_url": x.join_url, "all_day": whole, "busy": busy, **who(x)}  # noqa: E731
    out = [line("meeting", x, False, True) for x in meets] + [line("event", x, x.all_day, x.availability != "free") for x in events]
    return sorted(out, key=lambda a: (not a["all_day"], a["starts_at"]))


def _clashes(agenda: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Two things at the same time. Whole days and events that leave you free do not count. Without an end, only the start is known."""
    at = datetime.fromisoformat
    timed = {(a["kind"], a["id"]): (at(a["starts_at"]), at(a["ends_at"]) if a["ends_at"] else at(a["starts_at"]) + timedelta(minutes=1), a) for a in agenda if a["busy"] and not a["all_day"]}
    rows, out = sorted(timed.values(), key=lambda r: (r[0], r[1])), []
    for i, (_, end, a) in enumerate(rows):
        for start, end2, b in rows[i + 1 :]:
            if start >= end:
                break
            out.append({"title": f"{a['title'] or '(no title)'} and {b['title'] or '(no title)'}", "starts_at": _iso(start), "ends_at": _iso(min(end, end2)) if a["ends_at"] and b["ends_at"] else None,
                        "both": [{k: x[k] for k in ("kind", "id", "title")} for x in (a, b)]})  # fmt: skip
    return out


def _to_prepare(ctx: Ctx, start: datetime, end: datetime, who: Any) -> list[dict[str, Any]]:
    """Meetings that nobody has prepared, and events filed under a client that have no meeting record."""
    M, E = m.Meeting, m.CalendarEvent  # noqa: N806
    start = max(start, m.now())
    meets = ctx.all(M, M.starts_at >= start, M.starts_at < end, M.status != "cancelled", M.archived_at.is_(None))
    out = [{"kind": "meeting", "id": str(x.id), "title": x.title, "starts_at": _iso(x.starts_at), "basis": "No preparation yet", **who(x)} for x in meets if x.status == "planned"]
    recorded = set(ctx.db.scalars(select(M.calendar_event_id).where(M.calendar_event_id.is_not(None), M.archived_at.is_(None))))
    events = calendar_events(ctx, E.starts_at >= start, E.starts_at < end, E.client_id.is_not(None), E.all_day.is_(False), meetings=meets)
    out += [{"kind": "event", "id": str(x.id), "title": x.title, "starts_at": _iso(x.starts_at), "basis": "No meeting record yet", **who(x)} for x in events if x.id not in recorded]
    return sorted(out, key=lambda a: a["starts_at"])


def my_day(ctx: Ctx, day: date) -> dict[str, Any]:
    start, end = day_bounds(day)
    names = {c.id: c.name for c in ctx.all(m.Client)}
    refs = {x.id: x.reference for x in ctx.all(m.Matter)}
    who = lambda r: {"client": names.get(r.client_id), "matter_id": str(r.matter_id) if r.matter_id else None, "reference": refs.get(r.matter_id)}  # noqa: E731
    agenda = _agenda(ctx, start, end, who)
    after = _agenda(ctx, *day_bounds(day + timedelta(days=1)), who)
    T, D = m.Task, m.Deadline
    soon = end + timedelta(days=7)
    tasks = ctx.all(T, T.state == "open", T.archived_at.is_(None), (T.due_at < soon) | T.priority.in_(("urgent", "high")), limit=200)
    priorities: list[dict[str, Any]] = [{"kind": "task", "id": str(t.id), "version": t.version, "title": t.title, "due_at": _iso(t.due_at), "priority": t.priority, "overdue": bool(t.due_at and t.due_at < m.now()), "basis": t.basis, **who(t)} for t in tasks]
    for d in ctx.all(D, D.state == "open", D.archived_at.is_(None), D.due_at < soon, limit=200):
        priorities.append({"kind": "deadline", "id": str(d.id), "version": d.version, "title": d.title, "due_at": _iso(d.due_at), "priority": "urgent" if d.due_at < end else "high", "overdue": d.due_at < m.now(),
                           "basis": f"{d.basis}{'' if d.verified_at else ', not verified'}", **who(d)})  # fmt: skip
    priorities.sort(key=lambda p: (not p["overdue"], RANK[p["priority"]], p["due_at"] or "9999"))
    waiting = [{"kind": "task", "id": str(t.id), "version": t.version, "title": t.title, "waiting_for": t.waiting_for, "since": _iso(t.updated_at), **who(t)} for t in ctx.all(T, T.state == "waiting", T.archived_at.is_(None), order=T.updated_at)]
    waiting += [{"kind": "commitment", "id": str(c.id), "version": c.version, "title": c.text[:300], "waiting_for": names.get(c.client_id), "since": _iso(c.created_at), "due_at": _iso(c.due_at), **who(c)}
                for c in ctx.all(m.Commitment, m.Commitment.direction == "theirs", m.Commitment.state == "open", m.Commitment.archived_at.is_(None))]  # fmt: skip
    drafts = [{"kind": "email", "id": str(d.id), "title": d.subject or "(no subject)", "status": d.status, "link": f"/intake/{d.email_id}" if d.email_id else f"/matters/{d.matter_id}", **who(d)}
              for d in ctx.all(m.OutboundDraft, m.OutboundDraft.status.in_(("draft", "reviewed", "approved", "uncertain", "failed")), m.OutboundDraft.archived_at.is_(None))]  # fmt: skip
    drafts += [{"kind": "document", "id": str(d.id), "title": d.title, "status": d.status, "link": f"/documents/{d.id}", **who(d)}
               for d in ctx.all(m.Document, m.Document.status.in_(("draft", "reviewed")), m.Document.archived_at.is_(None), order=m.Document.updated_at.desc(), limit=30)]  # fmt: skip
    drafts += [{"kind": "advice", "id": str(a.id), "title": a.question[:200], "status": a.status, "link": f"/matters/{a.matter_id}?tab=advice", **who(a)}
               for a in ctx.all(m.Advice, m.Advice.status.in_(("research", "draft")), m.Advice.archived_at.is_(None), limit=30)]  # fmt: skip
    ours = [{"kind": "commitment", "id": str(c.id), "version": c.version, "title": c.text[:300], "due_at": _iso(c.due_at), **who(c)}
            for c in ctx.all(m.Commitment, m.Commitment.direction == "ours", m.Commitment.state == "open", m.Commitment.archived_at.is_(None))]  # fmt: skip
    intake = ctx.db.scalar(ctx.scope(select(func.count()).select_from(m.Email).where(m.Email.status.in_(TO_ASSESS), m.Email.archived_at.is_(None)), m.Email)) or 0
    approvals = ctx.db.scalar(select(func.count()).select_from(m.Approval).where(m.Approval.status == "pending", m.Approval.expires_at > m.now())) if ctx.is_owner else 0
    return {"date": day.isoformat(), "agenda": agenda, "priorities": priorities, "waiting": waiting, "drafts": drafts, "commitments": ours, "new_intake": intake, "pending_approvals": approvals or 0,
            "tomorrow": after, "clashes": _clashes([*agenda, *after]), "to_prepare": _to_prepare(ctx, start, soon, who)}  # fmt: skip


def week_plan(ctx: Ctx, monday: date) -> dict[str, Any]:
    return {"start": monday.isoformat(), "days": [_day_plan(ctx, monday + timedelta(days=i)) for i in range(7)]}


def _day_plan(ctx: Ctx, day: date) -> dict[str, Any]:
    start, end = day_bounds(day)
    tasks = ctx.all(m.Task, m.Task.due_at >= start, m.Task.due_at < end, m.Task.state.in_(("open", "waiting")), m.Task.archived_at.is_(None), order=m.Task.due_at)
    deadlines = ctx.all(m.Deadline, m.Deadline.due_at >= start, m.Deadline.due_at < end, m.Deadline.state == "open", m.Deadline.archived_at.is_(None), order=m.Deadline.due_at)
    agenda = _agenda(ctx, start, end, lambda x: {})
    out: list[dict[str, Any]] = [{"kind": a["kind"], "id": a["id"], "title": a["title"], "at": a["starts_at"], "all_day": a["all_day"], "continues": datetime.fromisoformat(a["starts_at"]) < start} for a in agenda]
    out += [{"kind": "deadline", "id": str(x.id), "title": x.title, "at": _iso(x.due_at), "matter_id": str(x.matter_id)} for x in deadlines]
    out += [{"kind": "task", "id": str(x.id), "title": x.title, "at": _iso(x.due_at), "version": x.version, "matter_id": str(x.matter_id) if x.matter_id else None} for x in tasks]
    return {"date": day.isoformat(), "items": out}


# --- Client reports ---------------------------------------------------------------------------------------------
def client_briefing(db: Session, client: m.Client, user_id: uuid.UUID | None) -> m.Report:
    cid = client.id
    live = lambda M: M.archived_at.is_(None)  # noqa: E731
    matters = db.scalars(select(m.Matter).where(m.Matter.client_id == cid, live(m.Matter)).order_by(m.Matter.opened_at.desc())).all()
    advice = db.scalars(select(m.Advice).where(m.Advice.client_id == cid, live(m.Advice), m.Advice.approved_text.is_not(None)).order_by(m.Advice.approved_at.desc()).limit(10)).all()
    content = {
        "client": {"name": client.name, "sector": client.sector, "scope": client.commercial_scope, "preferences": client.communication_preferences, "recurring_meetings": client.recurring_meetings, "structure": client.structure},
        "contacts": [{"name": c.name, "role": c.role_title, "email": c.email, "primary": c.is_primary} for c in db.scalars(select(m.Contact).where(m.Contact.client_id == cid, live(m.Contact)).order_by(m.Contact.name))],
        "active_matters": [{"id": str(x.id), "reference": x.reference, "title": x.title, "stage": x.stage, "next_action": x.next_action} for x in matters if x.status != "closed"],
        "historical_matters": [{"id": str(x.id), "reference": x.reference, "title": x.title, "closed_at": _iso(x.closed_at)} for x in matters if x.status == "closed"][:20],
        "previous_advice": [{"id": str(a.id), "matter_id": str(a.matter_id), "question": a.question, "approved_at": _iso(a.approved_at), "needs_review": a.needs_review} for a in advice],
        "policies": [{"title": p.title, "version": v.number, "effective_from": v.effective_from.isoformat(), "approved": v.approved_at is not None}
                     for v, p in db.execute(select(m.ClientPolicyVersion, m.ClientPolicy).join(m.ClientPolicy, m.ClientPolicy.id == m.ClientPolicyVersion.policy_id).where(m.ClientPolicyVersion.client_id == cid, live(m.ClientPolicyVersion)).order_by(m.ClientPolicy.title))],
        "commitments": [{"text": c.text, "direction": c.direction, "due_at": _iso(c.due_at)} for c in db.scalars(select(m.Commitment).where(m.Commitment.client_id == cid, m.Commitment.state == "open", live(m.Commitment)))],
    }  # fmt: skip
    return _save(db, "client_briefing", today(), today(), content, cid, user_id)


def client_activity(db: Session, client: m.Client, start_day: date, end_day: date, user_id: uuid.UUID | None) -> m.Report:
    a, b = day_bounds(start_day)[0], day_bounds(end_day)[1]
    cid = client.id
    inside = lambda col: (col >= a) & (col < b)  # noqa: E731
    seconds = dict(db.execute(select(m.TimeEntry.chargeable, func.sum(m.TimeEntry.seconds)).where(m.TimeEntry.client_id == cid, m.TimeEntry.status == "approved", m.TimeEntry.archived_at.is_(None), inside(m.TimeEntry.starts_at)).group_by(m.TimeEntry.chargeable)).tuples().all())
    content = {
        "client": client.name,
        "matters_opened": [{"reference": x.reference, "title": x.title} for x in db.scalars(select(m.Matter).where(m.Matter.client_id == cid, inside(m.Matter.opened_at)))],
        "matters_closed": [{"reference": x.reference, "title": x.title} for x in db.scalars(select(m.Matter).where(m.Matter.client_id == cid, inside(m.Matter.closed_at)))],
        "meetings": [{"title": x.title, "starts_at": _iso(x.starts_at)} for x in db.scalars(select(m.Meeting).where(m.Meeting.client_id == cid, m.Meeting.status == "completed", inside(m.Meeting.starts_at)).order_by(m.Meeting.starts_at))],
        "advice_approved": [{"question": x.question} for x in db.scalars(select(m.Advice).where(m.Advice.client_id == cid, inside(m.Advice.approved_at)))],
        "documents_approved": [{"title": x.title} for x in db.scalars(select(m.Document).where(m.Document.client_id == cid, inside(m.Document.approved_at)))],
        "tasks_completed": db.scalar(select(func.count()).select_from(m.Task).where(m.Task.client_id == cid, inside(m.Task.completed_at))) or 0,
        "chargeable_seconds": int(seconds.get(True, 0)), "non_chargeable_seconds": int(seconds.get(False, 0)),
    }  # fmt: skip
    return _save(db, "client_activity", start_day, end_day, content, cid, user_id)


def _save(db: Session, kind: str, a: date, b: date, content: dict[str, Any], client_id: uuid.UUID | None, user_id: uuid.UUID | None) -> m.Report:
    row = m.Report(kind=kind, period_start=a, period_end=b, content=content, client_id=client_id, user_id=user_id)
    db.add(row)
    db.flush()
    return row


# --- Scheduled packs --------------------------------------------------------------------------------------------
def _people(db: Session) -> list[m.User]:
    return list(db.scalars(select(m.User).where(m.User.is_active)))


def _once(db: Session, kind: str, start_day: date, user_id: uuid.UUID) -> bool:
    return db.scalar(select(m.Report.id).where(m.Report.kind == kind, m.Report.period_start == start_day, m.Report.user_id == user_id).limit(1)) is None


@job("report.morning", "interactive")
def morning(db: Session, row: m.Job) -> dict[str, Any]:
    day = date.fromisoformat(row.payload["date"])
    made = 0
    for user in _people(db):
        if _once(db, "morning_digest", day, user.id):
            data = my_day(Ctx(db, user), day)
            _save(db, "morning_digest", day, day, data, None, user.id)
            overdue = sum(p["overdue"] for p in data["priorities"])
            notify(db, user.id, "digest", f"Today: {len(data['agenda'])} in the diary, {len(data['priorities'])} priorities, {overdue} overdue{f', {len(clashes)} at the same time as another' if (clashes := data['clashes']) else ''}", "/", f"morning:{user.id}:{day}")
            made += 1
    return {"digests": made}


@job("report.weekly", "interactive")
def weekly(db: Session, row: m.Job) -> dict[str, Any]:
    end_day = date.fromisoformat(row.payload["date"])
    start_day = end_day - timedelta(days=6)
    a, b = day_bounds(start_day)[0], day_bounds(end_day)[1]
    for user in _people(db):
        if not _once(db, "weekly_review", start_day, user.id):
            continue
        ctx = Ctx(db, user)
        done = ctx.all(m.Task, m.Task.completed_at >= a, m.Task.completed_at < b, m.Task.state == "done")
        stale = ctx.all(m.Matter, m.Matter.status == "open", m.Matter.updated_at < b - timedelta(days=14), m.Matter.archived_at.is_(None))
        entries = ctx.all(m.TimeEntry, m.TimeEntry.user_id == user.id, m.TimeEntry.status == "approved", m.TimeEntry.archived_at.is_(None), m.TimeEntry.starts_at >= a, m.TimeEntry.starts_at < b, limit=5000)
        day = my_day(ctx, end_day)
        content = {
            "facts": {
                "tasks_completed": [{"id": str(t.id), "title": t.title} for t in done], "quiet_matters": [{"id": str(x.id), "reference": x.reference, "title": x.title, "last_change": _iso(x.updated_at)} for x in stale],
                "overdue": [p for p in day["priorities"] if p["overdue"]], "waiting": day["waiting"], "chargeable_seconds": sum(e.seconds for e in entries if e.chargeable), "total_seconds": sum(e.seconds for e in entries),
                "next_week": [_day_plan(ctx, end_day + timedelta(days=i)) for i in range(1, 8)],
            },
            "suggestions": [],
        }  # fmt: skip
        _save(db, "weekly_review", start_day, end_day, content, None, user.id)
        notify(db, user.id, "weekly", "Your weekly review is ready", "/?view=weekly", f"weekly:{user.id}:{start_day}")
    return {"done": True}


@job("report.tomorrow", "interactive")
def tomorrow(db: Session, row: m.Job) -> dict[str, Any]:
    day = date.fromisoformat(row.payload["date"]) + timedelta(days=1)
    start, end = day_bounds(day)
    due = db.scalars(select(m.Meeting).where(m.Meeting.starts_at >= start, m.Meeting.starts_at < end, m.Meeting.status.in_(("planned", "prepared")), m.Meeting.archived_at.is_(None))).all()
    for x in due:
        meetings.prepare(db, x)
    for user in _people(db):
        mine = Ctx(db, user).all(m.Meeting, m.Meeting.id.in_([x.id for x in due])) if due else []
        if mine:
            notify(db, user.id, "packs", f"{len(mine)} meeting pack(s) ready for tomorrow", "/meetings", f"packs:{user.id}:{day}")
    return {"prepared": len(due)}


@job("notify.reminders", "interactive")
def reminders(db: Session, row: m.Job) -> dict[str, Any]:
    """Due reminders, reminders for deadlines within 24 hours, follow-ups, and client secrets that end soon. Each is sent once."""
    from ..connections import secrets_ending
    from ..integrations import sync

    at, count = m.now(), 0
    owners = [u.id for u in _people(db) if u.role == "owner"]
    for t in db.scalars(select(m.Task).where(m.Task.reminder_at <= at, m.Task.state.in_(("open", "waiting")), m.Task.archived_at.is_(None))):
        for uid in [t.owner_id] if t.owner_id else owners:
            count += notify(db, uid, "task", f"Reminder: {t.title}", f"/matters/{t.matter_id}?tab=tasks" if t.matter_id else "/", f"task:{t.id}:{_iso(t.reminder_at)}", t.client_id)
    D = m.Deadline
    for d in db.scalars(select(D).where(D.state == "open", D.archived_at.is_(None), (D.reminder_at <= at) | (D.due_at <= at + timedelta(hours=24)))):
        phase = "overdue" if d.due_at < at else "due"
        matter = db.get(m.Matter, d.matter_id)
        for uid in {matter.owner_id if matter and matter.owner_id else owners[0]} if owners or matter else set():
            count += notify(db, uid, "deadline", f"Deadline {'missed' if phase == 'overdue' else 'approaching'}: {d.title}", f"/matters/{d.matter_id}?tab=tasks", f"deadline:{d.id}:{_iso(d.due_at)}:{phase}", d.client_id)
    for a in db.scalars(select(m.Advice).where(m.Advice.follow_up_at <= at, m.Advice.status.in_(("delivered", "follow_up")), m.Advice.archived_at.is_(None))):
        for uid in owners:
            count += notify(db, uid, "advice", f"Follow up advice: {a.question[:120]}", f"/matters/{a.matter_id}?tab=advice", f"advice:{a.id}:{_iso(a.follow_up_at)}", a.client_id)
    for name, ends in secrets_ending(db):
        left = (ends - today()).days
        phase = "ended" if left < 0 else "week" if left <= 7 else "month"
        for uid in owners if left <= 30 else []:
            text = f"The client secret for {sync.oauth_for(name).label} {'has ended' if left < 0 else f'ends on {ends.day} {ends:%B %Y}'}. Make a new one and save it"
            count += notify(db, uid, "connection", text, "/settings/integrations", f"secret:{uid}:{name}:{ends}:{phase}")
    if count:
        emit(db, "notification", {"count": count})
    return {"sent": count}


@job("sync.all", "ingestion")
def sync_all(db: Session, row: m.Job) -> dict[str, Any]:
    from ..integrations import sync

    n = 0
    for account in db.scalars(select(m.IntegrationAccount).where(m.IntegrationAccount.status.in_(("connected", "error")), m.IntegrationAccount.archived_at.is_(None))):
        if row.payload["kind"] in sync.STREAMS[account.provider]:
            n += len(sync.start(db, account, row.payload["kind"]))
    return {"started": n}


