"""Copies events between two calendars, under one exact policy that the owner approved.

Each event belongs to the calendar where it was made. Only such originals are copied, so a copy is never copied on or back.
A run reads both calendars, works out what should change from the stored events, and queues each write by itself.
``calendar_write`` then checks the policy again just before it writes. A trial run stops after the first two steps."""

from __future__ import annotations

import re
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from .. import approvals, audit
from .. import models as m
from ..context import Ctx
from ..crypto import canonical_hash
from ..errors import ApiError, conflict, invalid
from ..events import emit
from ..jobs import Defer, enqueue, job, notify
from . import calendar_write as cw
from . import google, microsoft
from .base import Api, AuthExpired, CursorExpired, NotFound, ProviderError
from .matching import PUBLIC, own_addresses
from .sync import Busy, api_for, read_calendar

ACTION, REMOVE = "calendar.sync", "calendar.remove_copies"
YEAR, LOCK, TRIAL_COUNTS_FOR = timedelta(days=365), timedelta(minutes=10), timedelta(hours=24)
WRITES, LOOKS, SHOWN = 50, 200, 500  # Per run, so that a long list is spread out.
MANY, SHARE = 5, 0.1  # More deletions than this at once need a person.
TRIES = 5
LINK = re.compile(r"(?:https?://|www\.)\S+", re.I)
SUFFIX = re.compile(r"[\s,]+(?:ltd|limited|plc|llp|cic|inc)\.?$", re.I)
PAGE = "/settings/calendar-sync"


# --- The rules --------------------------------------------------------------------------------------------------
class Direction(BaseModel):
    """What a copy may say, and which events are copied. As it stands, a copy is a block called "Busy"."""

    model_config = ConfigDict(extra="forbid")
    title: bool = False
    location: bool = False
    description: bool = False
    link: bool = Field(False, description="The link to join an online meeting")
    include_private: bool = Field(False, description='Private events are never more than "Busy"')
    include_free: bool = False
    include_declined: bool = False


class Rules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to_second: Direction | None = Field(None, description="From the first calendar to the second. Empty: nothing is copied that way")
    to_first: Direction | None = None
    every_minutes: int = Field(2, ge=2, le=1440)
    ahead_days: int = Field(180, ge=1, le=180)
    delete_copies: bool = Field(True, description="Delete a copy when its original is cancelled or deleted")

    @model_validator(mode="after")
    def _one_way(self) -> Rules:
        if not self.to_second and not self.to_first:
            raise ValueError("Choose at least one direction")
        return self


def pair(db: Session, sync: m.CalendarSync) -> tuple[m.Calendar, m.Calendar]:
    first, second = db.get(m.Calendar, sync.first_calendar_id), db.get(m.Calendar, sync.second_calendar_id)
    assert first is not None and second is not None
    return first, second


def ways(db: Session, sync: m.CalendarSync, rules: Rules) -> list[tuple[str, Direction, m.Calendar, m.Calendar]]:
    first, second = pair(db, sync)
    both = [("to_second", rules.to_second, first, second), ("to_first", rules.to_first, second, first)]
    return [(name, rule, a, b) for name, rule, a, b in both if rule]


def terms(db: Session, sync: m.CalendarSync, rules: dict[str, Any]) -> dict[str, Any]:
    """Exactly what the owner approves. A different account or calendar behind the same record is a different policy."""
    sides = []
    for c in pair(db, sync):
        account = db.get(m.IntegrationAccount, c.account_id)
        assert account is not None
        sides.append({"account_id": str(account.id), "account": account.external_account, "calendar_id": str(c.id), "calendar": c.external_id})
    return {"sync_id": str(sync.id), "first": sides[0], "second": sides[1], "rules": rules}


def check_calendars(db: Session, sync: m.CalendarSync, rules: Rules, writing: bool = True) -> None:
    """Refuse unless both calendars may be used. Made-up events only, on both sides, because a copy discloses its original."""
    for c in pair(db, sync):
        if not c.is_test:
            raise conflict("not_a_test_calendar", f"{c.name} is not marked as a test calendar")
        if not c.is_read:
            raise conflict("calendar_not_read", f"Stratum does not read {c.name}")
        if c.missing_since:
            raise conflict("calendar_missing", f"{c.name} is no longer listed by its provider")
        account = db.get(m.IntegrationAccount, c.account_id)
        if account is None or account.archived_at or account.status not in ("connected", "error"):
            raise conflict("not_connected", f"The account of {c.name} needs to be connected again")
        if not account.capabilities.get("calendar_read"):
            raise conflict("permission_missing", f"The account of {c.name} has not given permission to read")
    if writing:
        for _, _, _, target in ways(db, sync, rules):
            cw.allowed(db, target)


def approved(db: Session, sync: m.CalendarSync) -> m.CalendarSyncPolicy:
    """The policy in force, compared again with what was approved."""
    policy = db.get(m.CalendarSyncPolicy, sync.policy_id) if sync.policy_id else None
    approval = db.get(m.Approval, policy.approval_id) if policy else None
    if policy is None or approval is None or approval.status != "used" or approval.action != ACTION:
        raise conflict("not_approved", "This synchronisation has no approved rules")
    if policy.expires_at <= m.now():
        raise conflict("policy_expired", "The approval of its rules has ended after 12 months")
    if approval.payload_hash != canonical_hash(terms(db, sync, policy.rules)):
        raise conflict("policy_changed", "The accounts, calendars or rules are no longer the ones that you approved")
    return policy


def may_write(db: Session, link: m.CalendarLink, data: dict[str, Any]) -> None:
    """The last check before a copy is written: by the policy in force, or by the approval of an exact list of deletions."""
    authority = data.get("authority") or {}
    if approval_id := authority.get("approval_id"):
        row = db.get(m.Approval, uuid.UUID(approval_id))
        if data["action"] == "delete" and row and row.status == "used" and row.action == REMOVE and row.target_id == str(link.sync_id):
            return
        raise conflict("not_approved", "The deletion of this copy was not approved")
    sync = db.get(m.CalendarSync, link.sync_id, populate_existing=True) if link.sync_id else None
    if sync is None or sync.state != "active" or sync.archived_at:
        raise conflict("sync_not_active", "This synchronisation is not running")
    policy = approved(db, sync)
    if str(policy.id) != authority.get("policy_id"):
        raise conflict("policy_changed", "Other rules were approved since this was prepared")
    check_calendars(db, sync, Rules.model_validate(policy.rules))


# --- What a copy says -------------------------------------------------------------------------------------------
class Confidential:
    """Whether an event may be about a client, also when that is uncertain. Errs towards yes."""

    def __init__(self, db: Session):
        C = m.Client
        self.own = own_addresses(db)
        self.emails = {e.lower() for e in db.scalars(select(m.Contact.email).where(m.Contact.email.is_not(None))) if e} - self.own
        clients = db.execute(select(C.name, C.email_domains)).all()
        self.domains = {d.lower() for _, domains in clients for d in domains} - PUBLIC
        words = {n for name, _ in clients for n in (name, SUFFIX.sub("", name)) if len(n) > 2}
        words |= set(db.scalars(select(m.Matter.reference)))
        for people in (m.Contact.name, m.Participant.name):
            words |= {n for n in db.scalars(select(people).distinct()) if n and " " in n.strip()}
        parts = [r"\s+".join(map(re.escape, w.split())) for w in sorted(words, key=len, reverse=True) if w and w.strip()]
        self.words = re.compile(rf"(?<!\w)(?:{'|'.join(parts)})(?!\w)", re.I) if parts else None
        self.meetings = set(db.scalars(select(m.Meeting.calendar_event_id).where(m.Meeting.calendar_event_id.is_not(None))))

    def __call__(self, e: m.CalendarEvent) -> bool:
        if e.client_id or e.matter_id or e.id in self.meetings:
            return True
        people = {a.lower() for a in [*e.attendees, e.organiser or ""] if "@" in a} - self.own
        if people & self.emails or {a.split("@")[-1] for a in people} & self.domains:
            return True
        return bool(self.words and self.words.search("\n".join(x for x in (e.title, e.location, e.description) if x)))


def copy_of(e: m.CalendarEvent, rule: Direction, confidential: bool) -> dict[str, Any]:
    """Everything that is sent to the other provider about an event. Guests are never part of it."""
    open_ = not confidential and e.visibility != "private"
    clean = lambda t: t if rule.link or not t else LINK.sub("[link removed]", t)  # noqa: E731
    lines = [clean(e.description) if rule.description else None, f"Join: {e.join_url}" if rule.link and e.join_url and not (rule.description and e.join_url in (e.description or "")) else None]
    now = cw.current(e)
    return {
        "title": (clean(e.title) if open_ and rule.title else None) or "Busy", "location": clean(e.location) if open_ and rule.location else None,
        "description": "\n\n".join(x for x in lines if x)[:8000] or None if open_ else None, "private": True, **{k: now[k] for k in ("availability", "all_day", "start", "end")},
    }  # fmt: skip


def left_out(e: m.CalendarEvent, rule: Direction, elsewhere: set[Any]) -> str | None:
    """Why an event has no copy."""
    if e.status == "cancelled":
        return "cancelled"
    if e.label:
        return "a copy"
    if _same(e) in elsewhere:
        return "in both calendars"
    if e.visibility == "private" and not rule.include_private:
        return "private"
    if e.my_response == "declined" and not rule.include_declined:
        return "declined"
    if e.availability == "free" and not rule.include_free:
        return "free"
    return None


def _same(e: m.CalendarEvent) -> Any:
    return (e.ical_uid, e.original_start) if e.ical_uid else e.id


# --- Working out what to do -------------------------------------------------------------------------------------
@dataclass
class Step:
    action: str  # create, change, delete, conflict, forget
    way: str
    external_id: str
    link: m.CalendarLink | None = None
    event: m.CalendarEvent | None = None
    fields: dict[str, Any] = field(default_factory=dict)
    why: str | None = None
    target: m.Calendar | None = None


@dataclass
class Outcome:
    steps: list[Step] = field(default_factory=list)
    counts: Counter[str] = field(default_factory=Counter)
    refreshed: list[tuple[m.CalendarLink, str]] = field(default_factory=list)  # Unchanged copies whose version the provider raised.


def _rows(db: Session, calendar: m.Calendar, links: Iterable[str | None], now: datetime) -> dict[str, m.CalendarEvent]:
    E = m.CalendarEvent
    known = [x for x in links if x]
    return {e.external_id: e for e in db.scalars(select(E).where(E.calendar_id == calendar.id, or_(E.ends_at > now, E.external_id.in_(known))).order_by(E.starts_at))}


def _in_hand(db: Session) -> set[str]:
    """Links that already have a write waiting, running or in doubt."""
    O = m.Outbox  # noqa: E741, N806
    link = O.payload["link_id"].astext
    return {x for x in db.scalars(select(link).where(O.topic == cw.ACTION, O.state.in_(("pending", "uncertain")), link.is_not(None))) if x}


def work_out(db: Session, sync: m.CalendarSync, rules: Rules, api: dict[uuid.UUID, Api]) -> Outcome:
    """Compare the stored events with the copies. Asks the provider about a copy only when it seems to have been changed by hand."""
    L, out, now, looks = m.CalendarLink, Outcome(), m.now(), 0
    confidential, busy = Confidential(db), _in_hand(db)
    noted = {(str(c.calendar_id), c.external_id) for c in db.scalars(select(m.CalendarConflict).where(m.CalendarConflict.sync_id == sync.id, m.CalendarConflict.kind == "unknown_copy"))}
    waiting = set(db.scalars(select(m.CalendarConflict.link_id).where(m.CalendarConflict.sync_id == sync.id, m.CalendarConflict.open_key.is_not(None))))
    for way, rule, source, target in ways(db, sync, rules):
        links = {x.source_external_id: x for x in db.scalars(select(L).where(L.source_calendar_id == source.id, L.target_calendar_id == target.id))}
        made = {x.label: x for x in db.scalars(select(L).where(L.target_calendar_id == source.id))}
        copies = {x.target_external_id for x in made.values()}
        events = _rows(db, source, links, now)
        there = _rows(db, target, [x.target_external_id for x in links.values()], now)
        elsewhere = {_same(e) for e in there.values() if e.status != "cancelled" and not e.label}
        provider: Any = {"google": google, "microsoft": microsoft}[api[target.id].account.provider]
        for external_id, e in events.items():
            link, why = links.get(external_id), left_out(e, rule, elsewhere)
            if external_id in copies and link is None:
                continue
            if link is None:
                if e.status != "cancelled" and e.label:
                    known = made.get(e.label)
                    if (known is None or known.target_external_id not in (None, external_id)) and (str(source.id), external_id) not in noted:
                        out.steps.append(Step("conflict", way, external_id, event=e, why="unknown_copy", target=source))
                    continue
                if why:
                    out.counts[f"left out ({why})"] += why != "cancelled"
                elif e.ends_at > now and e.starts_at < now + timedelta(days=rules.ahead_days):
                    out.steps.append(Step("create", way, external_id, event=e, fields=copy_of(e, rule, confidential(e)), target=target))
                continue
            if str(link.id) in busy:
                out.counts["being written"] += 1
                continue
            if link.state == "kept" or link.id in waiting and not (link.state == "deleted" and why == "cancelled"):
                out.counts["waiting for you" if link.id in waiting else "left as you changed them"] += 1
                continue
            if link.state == "deleted" and why != "cancelled":
                out.counts["deleted by you"] += 1
                continue
            if link.state in ("deleted", "pending") and why:
                out.steps.append(Step("forget", way, external_id, link, e, why=why))
                continue
            fields = copy_of(e, rule, confidential(e))
            if link.state in ("pending", "removed"):
                if not why and e.ends_at > now and e.starts_at < now + timedelta(days=rules.ahead_days):
                    out.steps.append(Step("create", way, external_id, link, e, fields, target=target))
                continue
            copy = there.get(link.target_external_id or "")
            if e.ends_at <= now and (copy is None or copy.ends_at <= now):
                continue  # Both are over.
            changed = bool(why) or link.wanted != cw.fingerprint(fields)
            if link.state == "held" or copy is None or copy.status == "cancelled" or copy.change_version != link.target_version:
                if looks >= LOOKS:
                    out.counts["next time"] += 1
                    continue
                looks += 1
                try:
                    found = provider.event(api[target.id], target, link.target_external_id)
                except (NotFound, CursorExpired):
                    found = None
                if found is None or found["status"] == "cancelled":
                    gone = why == "cancelled"
                    out.steps.append(Step("forget" if gone else "conflict", way, external_id, link, e, why=why if gone else "copy_deleted", target=target))
                    continue
                if cw.fingerprint(cw.current(found)) != link.fingerprint:
                    out.steps.append(Step("conflict", way, external_id, link, e, why="both_changed" if changed else "copy_changed", target=target))
                    continue
                out.refreshed.append((link, found["change_version"]))
            if why:
                if why == "cancelled" and not rules.delete_copies:
                    out.counts["left after its original was deleted"] += 1
                else:
                    out.steps.append(Step("delete", way, external_id, link, e, why=why, target=target))
            elif changed:
                out.steps.append(Step("change", way, external_id, link, e, fields, target=target))
            else:
                out.counts["up to date"] += 1
    return out


# --- Doing it ---------------------------------------------------------------------------------------------------
def _lock(db: Session, sync_id: uuid.UUID) -> int | None:
    S, now = m.CalendarSync, m.now()
    number = db.scalar(
        update(S).where(S.id == sync_id, or_(S.locked_until.is_(None), S.locked_until < now)).values(locked_until=now + LOCK, lock_number=S.lock_number + 1).returning(S.lock_number).execution_options(synchronize_session=False)
    )
    db.commit()
    return number


def _unlock(db: Session, sync_id: uuid.UUID, number: int) -> None:
    S = m.CalendarSync
    db.execute(update(S).where(S.id == sync_id, S.lock_number == number).values(locked_until=None).execution_options(synchronize_session=False))
    db.commit()


def hold(db: Session, sync: m.CalendarSync, reason: str) -> None:
    """Stop, and say why. Only the owner starts it again."""
    sync.state, sync.held_reason = "held", reason[:500]
    audit.record(db, "calendar.sync_held", target=sync)
    _tell(db, "Calendar synchronisation has stopped and needs you", f"calendar-sync:{sync.id}:held:{m.now().isoformat()}")
    emit(db, "calendar", {"sync": str(sync.id)})


def _tell(db: Session, title: str, key: str) -> None:
    for uid in db.scalars(select(m.User.id).where(m.User.role == "owner", m.User.is_active)):
        notify(db, uid, "calendar", title, PAGE, f"{key}:{uid}")


def raise_conflict(db: Session, kind: str, link: m.CalendarLink | None = None, *, sync_id: uuid.UUID | None = None, calendar_id: uuid.UUID | None = None, external_id: str | None = None) -> None:
    sync_id = sync_id or (link.sync_id if link else None)
    if sync_id is None:
        return
    key = f"link:{link.id}" if link else f"event:{calendar_id}:{external_id}"
    if db.scalar(select(m.CalendarConflict.id).where(m.CalendarConflict.open_key == canonical_hash(key))):
        return
    db.add(m.CalendarConflict(sync_id=sync_id, link_id=link.id if link else None, calendar_id=calendar_id or (link.target_calendar_id if link else None), external_id=external_id or (link.target_external_id if link else None), kind=kind, open_key=canonical_hash(key)))
    _tell(db, "A calendar copy needs your decision", f"calendar-sync:{sync_id}:conflict:{m.now().date()}")


def settle_link(db: Session, link: m.CalendarLink, choice: str) -> None:
    for row in db.scalars(select(m.CalendarConflict).where(m.CalendarConflict.link_id == link.id, m.CalendarConflict.open_key.is_not(None))):
        row.open_key, row.choice, row.settled_at = None, choice, m.now()


def _carry_out(db: Session, sync: m.CalendarSync, policy: m.CalendarSyncPolicy, out: Outcome) -> None:
    writes = 0
    for link, version in out.refreshed:
        link.target_version = version
        if link.state == "held":
            link.state = "active"
    for s in out.steps:
        if s.action == "conflict":
            if s.link:
                s.link.state = "deleted" if s.why == "copy_deleted" else "held"
            assert s.why is not None and s.target is not None
            raise_conflict(db, s.why, s.link, sync_id=sync.id, calendar_id=s.target.id, external_id=s.link.target_external_id if s.link else s.external_id)
            continue
        if s.action == "forget":
            assert s.link is not None
            s.link.state = "removed"
            settle_link(db, s.link, "original_gone")
            continue
        if writes >= WRITES:
            out.counts["next time"] += 1
            continue
        writes += 1
        link_ = s.link
        if s.action == "create":
            assert s.target is not None and s.event is not None and s.event.calendar_id is not None
            if link_ is None:
                link_ = m.CalendarLink(source_calendar_id=s.event.calendar_id, source_external_id=s.external_id, target_calendar_id=s.target.id, label=cw.new_label(db))
                db.add(link_)
            elif link_.state == "removed":  # A copy that is gone is not brought back. The new one has a name of its own.
                link_.label, link_.target_external_id = cw.new_label(db), None
            link_.state = "pending"
        assert link_ is not None
        link_.sync_id = sync.id
        db.flush()
        cw.write_copy(db, link_, s.action, s.fields, {"policy_id": str(policy.id)}, s.event.change_version if s.event else None)  # type: ignore[arg-type]


def _too_many(db: Session, sync: m.CalendarSync, out: Outcome) -> list[Step]:
    deletes = [s for s in out.steps if s.action == "delete"]
    total = db.scalar(select(func.count()).select_from(m.CalendarLink).where(m.CalendarLink.sync_id == sync.id, m.CalendarLink.state == "active")) or 0
    return deletes if len(deletes) > MANY or len(deletes) > 1 and len(deletes) > total * SHARE else []


def _record(db: Session, sync: m.CalendarSync, trial: bool, rules: dict[str, Any], out: Outcome) -> m.SyncRun:
    counts = Counter(s.action for s in out.steps if s.action != "forget")
    row = m.SyncRun(
        account_id=pair(db, sync)[0].account_id, stream="calendar-sync", sync_id=sync.id, is_trial=trial, status="succeeded", finished_at=m.now(), stats={**counts, **out.counts, "rules": canonical_hash(rules)},
        proposals=[{"action": s.action, "way": s.way, "external_id": s.external_id, "why": s.why} for s in out.steps if s.action != "forget"][:SHOWN],
    )  # fmt: skip
    db.add(row)
    return row


@job(ACTION, "ingestion")
def run(db: Session, row: m.Job) -> dict[str, Any]:
    sync_id, trial = uuid.UUID(row.payload["sync_id"]), bool(row.payload.get("trial"))
    sync = db.get(m.CalendarSync, sync_id)
    if sync is None or sync.archived_at or not trial and sync.state != "active":
        return {"skipped": "not running"}
    number = _lock(db, sync_id)
    if number is None:
        if trial:
            raise Defer("Another run is reading these calendars", 10)
        return {"skipped": "already running"}
    try:
        return _run(db, sync_id, number, trial)
    except Busy as exc:
        db.rollback()
        raise Defer(str(exc), 10) from exc
    except (ProviderError, ApiError) as exc:
        db.rollback()
        return _failed(db, sync_id, trial, exc)
    finally:
        db.rollback()
        _unlock(db, sync_id, number)


def _run(db: Session, sync_id: uuid.UUID, number: int, trial: bool) -> dict[str, Any]:
    sync = db.get(m.CalendarSync, sync_id, populate_existing=True)
    assert sync is not None
    if trial:
        policy, rules = None, sync.rules
        check_calendars(db, sync, Rules.model_validate(rules), writing=False)
    else:
        try:
            policy = approved(db, sync)
            rules = policy.rules
            check_calendars(db, sync, Rules.model_validate(rules))
        except ApiError as exc:
            if exc.code in ("not_connected", "permission_missing"):  # Goes on by itself once the account is connected again.
                raise
            hold(db, sync, exc.message)
            db.commit()
            return {"held": exc.code}
        if policy.expires_at < m.now() + timedelta(days=30):
            _tell(db, f"The approval of a calendar synchronisation ends on {policy.expires_at:%d %B %Y}. Approve it again to go on", f"calendar-sync:{policy.id}:ending")
    apis: dict[uuid.UUID, Api] = {}
    for calendar in pair(db, sync):
        account = db.get(m.IntegrationAccount, calendar.account_id)
        assert account is not None
        try:
            read_calendar(db, account, calendar)
        except AuthExpired as exc:
            account.status, account.last_error = "expired", str(exc)[:500]
            db.commit()
            raise
        db.commit()
        if calendar.missing_since:
            raise conflict("calendar_missing", f"{calendar.name} is no longer listed by its provider")
        apis[calendar.id] = api_for(db, account)
        apis[calendar.id].read_only = True
    out = work_out(db, sync, Rules.model_validate(rules), apis)
    # Nothing was written so far. From here on there are no calls, so the lock and the state cannot change under this.
    sync = db.scalar(select(m.CalendarSync).where(m.CalendarSync.id == sync_id).with_for_update().execution_options(populate_existing=True))
    assert sync is not None
    if sync.lock_number != number or not trial and (sync.state != "active" or policy is None or sync.policy_id != policy.id):
        db.rollback()
        return {"skipped": "changed in the meantime"}
    if trial:
        done = _record(db, sync, True, rules, out)
        emit(db, "calendar", {"sync": str(sync_id)})
        db.commit()
        return dict(done.stats)
    assert policy is not None
    if many := _too_many(db, sync, out):
        sync.awaiting = [str(s.link.id) for s in many if s.link]
        hold(db, sync, f"{len(many)} copies would be deleted at once. Nothing was changed. Look at the list and decide")
        _record(db, sync, False, rules, out)
        db.commit()
        return {"held": "many_deletions"}
    _carry_out(db, sync, policy, out)
    now = m.now()
    sync.last_success_at, sync.failures, sync.failing_since, sync.last_error = now, 0, None, None
    sync.next_run_at = now + timedelta(minutes=Rules.model_validate(rules).every_minutes)
    counts = dict(out.counts)
    if out.steps:
        counts = dict(_record(db, sync, False, rules, out).stats)
        emit(db, "calendar", {"sync": str(sync_id)})
    db.commit()
    return counts


def _failed(db: Session, sync_id: uuid.UUID, trial: bool, exc: ProviderError | ApiError) -> dict[str, Any]:
    """An outage slows the next runs down and is told once."""
    sync = db.scalar(select(m.CalendarSync).where(m.CalendarSync.id == sync_id).with_for_update().execution_options(populate_existing=True))
    assert sync is not None
    text = str(exc)[:500]
    if trial or not sync.failing_since:
        db.add(m.SyncRun(account_id=pair(db, sync)[0].account_id, stream="calendar-sync", sync_id=sync.id, is_trial=trial, status="failed", error=text, finished_at=m.now()))
    if not trial:
        if isinstance(exc, ApiError) and exc.code == "calendar_missing":
            hold(db, sync, text)
        sync.failures += 1
        sync.failing_since = sync.failing_since or m.now()
        sync.last_error = text
        every = Rules.model_validate(sync.rules).every_minutes
        wait = max(every, min(60, every * 2 ** min(sync.failures, 6))) * 60
        sync.next_run_at = m.now() + timedelta(seconds=max(wait, getattr(exc, "after", None) or 0))
        if sync.failures >= 3 or isinstance(exc, (AuthExpired, ApiError)):
            _tell(db, "Calendar synchronisation is not working", f"calendar-sync:{sync.id}:failing:{sync.failing_since.isoformat()}")
    emit(db, "calendar", {"sync": str(sync_id)})
    db.commit()
    return {"failed": text}


def start(db: Session, sync: m.CalendarSync, trial: bool = False) -> m.Job:
    J = m.Job
    same = J.payload["trial"].astext == ("true" if trial else "false")
    waiting = db.scalar(select(J).where(J.kind == ACTION, J.status.in_(("queued", "running")), J.payload["sync_id"].astext == str(sync.id), same).limit(1))
    return waiting or enqueue(db, ACTION, {"sync_id": str(sync.id), "trial": trial}, priority="interactive" if trial else "live", max_attempts=3)


def start_due(db: Session, now: datetime) -> int:
    """Called by the scheduler on every pass."""
    S, n = m.CalendarSync, 0
    for sync in db.scalars(select(S).where(S.state == "active", S.archived_at.is_(None), or_(S.next_run_at.is_(None), S.next_run_at <= now), or_(S.locked_until.is_(None), S.locked_until < now))):
        start(db, sync)
        n += 1
    return n


# --- What the owner does ----------------------------------------------------------------------------------------
class SyncIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    first_calendar_id: uuid.UUID
    second_calendar_id: uuid.UUID
    rules: Rules


class RulesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: Rules


class SideOut(BaseModel):
    id: uuid.UUID
    name: str
    account: str
    provider: str


class SyncOut(BaseModel):
    id: uuid.UUID
    version: int
    first: SideOut
    second: SideOut
    state: Literal["draft", "active", "paused", "held"]
    held_reason: str | None
    rules: Rules
    approved_rules: Rules | None = Field(description="In force while the synchronisation is active. Differs from the rules while a change waits for approval")
    approved_until: datetime | None
    tried: bool = Field(description="A trial run of exactly these rules was made in the last day, so that they can be approved")
    awaiting: int = Field(description="Copies that would be deleted at once, and wait for a decision")
    copies: int
    conflicts: int
    last_success_at: datetime | None
    last_error: str | None
    next_run_at: datetime | None


class StepOut(BaseModel):
    action: str
    way: Literal["to_second", "to_first"]
    why: str | None
    title: str | None
    when: str | None
    copy_says: str | None = Field(description="What would be sent to the other calendar, apart from the time")


class CalendarRunOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    status: str
    is_trial: bool
    error: str | None
    counts: dict[str, int]
    steps: list[StepOut]


class ConflictOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    sync_id: uuid.UUID
    kind: str
    open: bool
    choice: str | None
    choices: list[str]
    calendar: str | None
    original: str | None
    copy_: str | None = Field(alias="copy", serialization_alias="copy")


CHOICES = {"copy_changed": ["restore", "keep"], "both_changed": ["restore", "keep"], "copy_deleted": ["restore", "keep"], "unknown_copy": ["keep"], "uncertain": ["check"], "failed": ["restore", "keep"]}


def create(ctx: Ctx, body: SyncIn) -> m.CalendarSync:
    S = m.CalendarSync
    a, b = body.first_calendar_id, body.second_calendar_id
    if a == b:
        raise invalid("Choose two different calendars", second_calendar_id="Same as the first")
    for id_ in sorted((a, b)):  # In one order, so that two requests cannot both add the same pair.
        ctx.get(m.Calendar, id_, lock=True)
    row = ctx.db.scalar(select(S).where(or_((S.first_calendar_id == a) & (S.second_calendar_id == b), (S.first_calendar_id == b) & (S.second_calendar_id == a))))
    if row and not row.archived_at:
        raise conflict("already_there", "These two calendars already have a synchronisation")
    rules = body.rules
    if row is None:
        row = S(first_calendar_id=a, second_calendar_id=b, rules={})
        ctx.db.add(row)
    elif row.first_calendar_id != a:  # Set up before, the other way round. Its copies are still known.
        rules = rules.model_copy(update={"to_second": rules.to_first, "to_first": rules.to_second})
    row.rules, row.state, row.archived_at, row.policy_id, row.held_reason, row.awaiting = rules.model_dump(), "draft", None, None, None, []
    ctx.db.flush()
    check_calendars(ctx.db, row, rules, writing=False)
    ctx.audit("calendar.sync_created", row)
    return row


def change(ctx: Ctx, row: m.CalendarSync, rules: Rules) -> None:
    """Prepare other rules. The approved ones stay in force until these are approved."""
    row.rules = rules.model_dump()
    ctx.audit("calendar.sync_rules_drafted", row)


def pause(ctx: Ctx, row: m.CalendarSync) -> None:
    if row.state not in ("active", "held"):
        raise conflict("not_running", "This synchronisation is not running")
    row.state, row.held_reason, row.awaiting = "paused", None, []
    ctx.audit("calendar.sync_paused", row)


def tried(db: Session, sync: m.CalendarSync) -> m.SyncRun | None:
    R = m.SyncRun
    row = db.scalar(select(R).where(R.sync_id == sync.id, R.is_trial, R.status == "succeeded").order_by(R.created_at.desc()).limit(1))
    return row if row and row.created_at > m.now() - TRIAL_COUNTS_FOR and row.stats.get("rules") == canonical_hash(sync.rules) else None


def _said(rule: Direction | None) -> Any:
    if rule is None:
        return "Nothing is copied"
    also = [n for n, on in (("title", rule.title), ("place", rule.location), ("description", rule.description), ("meeting link", rule.link)) if on]
    kinds = {"private events": rule.include_private, "events that show you as free": rule.include_free, "events that you declined": rule.include_declined}
    return {
        "a_copy_shows": f"The time and the {', '.join(also)}" if also else 'The time, and the word "Busy"', "also_copied": [k for k, on in kinds.items() if on], "never_copied": [k for k, on in kinds.items() if not on],
    }  # fmt: skip


def ask(ctx: Ctx, row: m.CalendarSync) -> m.Approval:
    """Ask for approval of the exact rules. This is how it starts, how it starts again after a pause, and how rules change."""
    db, rules = ctx.db, Rules.model_validate(row.rules)
    check_calendars(db, row, rules)
    run_ = tried(db, row)
    if run_ is None:
        raise conflict("trial_first", "Do a trial run of these rules first, and look at what it would change")
    if row.awaiting:
        raise conflict("decide_first", "First decide about the copies that would be deleted")
    first, second = pair(db, row)
    names = {}
    for c in (first, second):
        account = db.get(m.IntegrationAccount, c.account_id)
        assert account is not None
        names[c.id] = f"{c.name} ({account.external_account}, {account.provider.capitalize()})"
    counts = {k: run_.stats.get(k, 0) for k in ("create", "change", "delete", "conflict")}
    summary = {
        "first_calendar": names[first.id], "second_calendar": names[second.id], "from_first_to_second": _said(rules.to_second), "from_second_to_first": _said(rules.to_first),
        "always": ['Events that may be about a client, and private events, show only "Busy"', "Guests are never copied, and nobody is invited or emailed", "A copy is marked private and has no reminder"],
        "period": f"From now to {rules.ahead_days} days ahead", "how_often": f"About every {rules.every_minutes} minutes",
        "when_an_original_is_deleted": "Its copy is deleted. More than five at once wait for you" if rules.delete_copies else "Its copy stays",
        "the_trial_run_would": f"make {counts['create']}, change {counts['change']} and delete {counts['delete']} copies, and leave {counts['conflict']} for you to decide", "ends": "After 12 months, or when you pause it",
    }  # fmt: skip
    return approvals.request(ctx, ACTION, row.id, terms(db, row, row.rules), summary, None)


def activate(ctx: Ctx, approval: m.Approval) -> m.Job:
    db, P = ctx.db, m.CalendarSyncPolicy
    row = ctx.get(m.CalendarSync, approval.target_id, lock=True)
    if row.archived_at or row.awaiting:
        raise conflict("approval_required", "This synchronisation has changed since. Start again")
    check_calendars(db, row, Rules.model_validate(row.rules))
    approvals.consume(db, approval.id, ACTION, row.id, terms(db, row, row.rules))
    number = (db.scalar(select(func.max(P.number)).where(P.sync_id == row.id)) or 0) + 1
    policy = P(sync_id=row.id, number=number, rules=row.rules, approval_id=approval.id, expires_at=m.now() + YEAR)
    db.add(policy)
    db.flush()
    row.policy_id, row.state, row.held_reason, row.next_run_at = policy.id, "active", None, m.now()
    row.failures, row.failing_since, row.last_error = 0, None, None
    ctx.audit("calendar.sync_activated", row, details={"policy": number})
    return start(db, row)


def _listed(db: Session, row: m.CalendarSync) -> list[tuple[m.CalendarLink, m.CalendarEvent]]:
    """The copies that a removal is about: those that wait for a decision, or else all that are still to come."""
    L, E = m.CalendarLink, m.CalendarEvent
    stmt = select(L, E).join(E, (E.calendar_id == L.target_calendar_id) & (E.external_id == L.target_external_id)).where(L.sync_id == row.id, E.status != "cancelled", L.state.in_(("active", "held", "kept")))
    stmt = stmt.where(L.id.in_([uuid.UUID(x) for x in row.awaiting])) if row.awaiting else stmt.where(E.ends_at > m.now())
    return [(a, b) for a, b in db.execute(stmt.order_by(E.starts_at)).all()]


def _removal(row: m.CalendarSync, found: list[tuple[m.CalendarLink, m.CalendarEvent]]) -> dict[str, Any]:
    return {"sync_id": str(row.id), "resume": bool(row.awaiting), "copies": [{"link_id": str(x.id), "external_id": e.external_id, "version": e.change_version} for x, e in found]}


def ask_removal(ctx: Ctx, row: m.CalendarSync) -> m.Approval:
    if row.state == "active":
        raise conflict("pause_first", "Pause this synchronisation first. Otherwise it makes the copies again")
    found = _listed(ctx.db, row)
    if not found:
        raise conflict("no_copies", "There are no copies to delete")
    for c in {x.target_calendar_id for x, _ in found}:
        cw.allowed(ctx.db, ctx.get(m.Calendar, c))
    names = {c.id: c.name for c in pair(ctx.db, row)}
    summary = {
        "copies_to_delete": [f"{e.title}, {cw.when(cw.current(e))}, in {names[x.target_calendar_id]}" for x, e in found], "originals": "None is deleted or changed",
        "afterwards": "The synchronisation goes on under the rules that you approved" if row.awaiting else "The synchronisation stays stopped",
    }  # fmt: skip
    return approvals.request(ctx, REMOVE, row.id, _removal(row, found), summary, None)


def remove_copies(ctx: Ctx, approval: m.Approval) -> int:
    db = ctx.db
    row = ctx.get(m.CalendarSync, approval.target_id, lock=True)
    if row.state == "active":
        raise conflict("pause_first", "Pause this synchronisation first")
    found = _listed(db, row)
    approvals.consume(db, approval.id, REMOVE, row.id, _removal(row, found))
    busy = _in_hand(db)
    for link, e in found:
        if str(link.id) in busy:
            raise conflict("being_written", "A copy on this list is being written at this moment. Try again in a minute")
        link.target_version, link.fingerprint = e.change_version, cw.fingerprint(cw.current(e))  # As listed, also when it was changed by hand.
        settle_link(db, link, "deleted")
        cw.write_copy(db, link, "delete", {}, {"approval_id": str(approval.id)}, link.source_version)
    if row.awaiting:
        row.awaiting = []
        try:
            approved(db, row)
            row.state, row.held_reason, row.next_run_at = "active", None, m.now()
        except ApiError as exc:
            row.held_reason = exc.message
    ctx.audit("calendar.copies_removed", row, details={"copies": len(found)})
    return len(found)


def keep_copies(ctx: Ctx, row: m.CalendarSync) -> None:
    """Leave the copies that would be deleted. Stratum does not touch them again."""
    if not row.awaiting:
        raise conflict("nothing_waiting", "No copies are waiting for a decision")
    for link in ctx.db.scalars(select(m.CalendarLink).where(m.CalendarLink.id.in_([uuid.UUID(x) for x in row.awaiting]))):
        link.state = "kept"
    row.awaiting, row.state, row.held_reason = [], "paused", None
    ctx.audit("calendar.copies_kept", row)


def archive(ctx: Ctx, row: m.CalendarSync) -> None:
    """Take the synchronisation away. Copies stay where they are, and are still recognised."""
    if row.state == "active":
        raise conflict("pause_first", "Pause this synchronisation first")
    row.archived_at = m.now()
    ctx.audit("calendar.sync_archived", row)


def settle(ctx: Ctx, id_: uuid.UUID, choice: str) -> m.CalendarConflict:
    db = ctx.db
    row = ctx.get(m.CalendarConflict, id_, lock=True)
    link = db.get(m.CalendarLink, row.link_id) if row.link_id else None
    # A copy that was left deleted, or left as it was changed, can still be restored later.
    again = row.open_key is None and choice == "restore" and link is not None and link.state in ("deleted", "kept")
    if row.open_key is None and not again:
        raise conflict("already_settled", "This was already decided")
    if choice not in CHOICES[row.kind]:
        raise invalid("That is not possible here", choice="Not offered")
    if link is None:
        pass
    elif choice == "check":
        box = db.scalar(select(m.Outbox).where(m.Outbox.topic == cw.ACTION, m.Outbox.state == "uncertain", m.Outbox.payload["link_id"].astext == str(link.id)).order_by(m.Outbox.created_at.desc()).limit(1))
        if box is None:
            raise conflict("not_uncertain", "This copy is no longer in doubt")
        cw.check_again(ctx, box.id)
        return row  # Settled when the answer is in.
    elif choice == "keep":
        link.state = "deleted" if row.kind == "copy_deleted" else "kept"
    else:
        _restore(db, link, row.kind == "copy_deleted")
    row.open_key, row.choice, row.settled_at = None, choice, m.now()
    ctx.audit("calendar.conflict_settled", row, details={"kind": row.kind, "choice": choice})
    if choice == "restore" and (sync := db.get(m.CalendarSync, row.sync_id)) and sync.state == "active":
        start(db, sync)
    return row


def _restore(db: Session, link: m.CalendarLink, gone: bool) -> None:
    """Let the next run write the copy again as the rules say, over exactly the version that is there now."""
    link.failures = 0
    E = m.CalendarEvent
    copy = db.scalar(select(E).where(E.calendar_id == link.target_calendar_id, E.external_id == link.target_external_id)) if link.target_external_id else None
    if gone or copy is None or copy.status == "cancelled":
        link.state = "removed"
        return
    link.state, link.target_version, link.fingerprint, link.wanted = "active", copy.change_version, cw.fingerprint(cw.current(copy)), None


# --- What the owner sees ----------------------------------------------------------------------------------------
def _side(db: Session, c: m.Calendar) -> SideOut:
    account = db.get(m.IntegrationAccount, c.account_id)
    assert account is not None
    return SideOut(id=c.id, name=c.name, account=account.external_account, provider=account.provider)


def shown(db: Session, row: m.CalendarSync) -> SyncOut:
    first, second = pair(db, row)
    policy = db.get(m.CalendarSyncPolicy, row.policy_id) if row.policy_id else None
    count = lambda *w: db.scalar(select(func.count()).where(*w)) or 0  # noqa: E731
    L, K = m.CalendarLink, m.CalendarConflict
    return SyncOut(
        id=row.id, version=row.version, first=_side(db, first), second=_side(db, second), state=row.state, held_reason=row.held_reason, rules=Rules.model_validate(row.rules),  # type: ignore[arg-type]
        approved_rules=Rules.model_validate(policy.rules) if policy else None, approved_until=policy.expires_at if policy else None, tried=tried(db, row) is not None, awaiting=len(row.awaiting),
        copies=count(L.sync_id == row.id, L.state.in_(("active", "held", "kept"))), conflicts=count(K.sync_id == row.id, K.open_key.is_not(None)),
        last_success_at=row.last_success_at, last_error=row.last_error, next_run_at=row.next_run_at if row.state == "active" else None,
    )  # fmt: skip


def listed(db: Session) -> list[SyncOut]:
    return [shown(db, x) for x in db.scalars(select(m.CalendarSync).where(m.CalendarSync.archived_at.is_(None)).order_by(m.CalendarSync.created_at))]


def _name(e: m.CalendarEvent | None) -> str | None:
    return f"{e.title or '(no title)'}, {cw.when(cw.current(e))}" if e else None


def runs(db: Session, sync: m.CalendarSync, limit: int = 20) -> list[CalendarRunOut]:
    """Runs keep only IDs. The titles are looked up now, so an event that was permanently removed is not named."""
    R, E, first_second = m.SyncRun, m.CalendarEvent, pair(db, sync)
    rules, confidential, out = Rules.model_validate(sync.rules), Confidential(db), []
    for r in db.scalars(select(R).where(R.sync_id == sync.id).order_by(R.created_at.desc()).limit(limit)):
        current = r.stats.get("rules") == canonical_hash(sync.rules)
        steps = []
        found: dict[Any, m.CalendarEvent] = {}
        for n, c in enumerate(first_second):
            ids = [p["external_id"] for p in r.proposals if (p["way"] == "to_first") == bool(n)]
            found |= {("to_first" if n else "to_second", e.external_id): e for e in db.scalars(select(E).where(E.calendar_id == c.id, E.external_id.in_(ids)))}
        for p in r.proposals:
            e, rule = found.get((p["way"], p["external_id"])), getattr(rules, p["way"])
            says = None
            if e and rule and current and p["action"] in ("create", "change"):
                f = copy_of(e, rule, confidential(e))
                says = "\n".join(x for x in (f["title"], f["location"], f["description"]) if x)
            steps.append(StepOut(action=p["action"], way=p["way"], why=p["why"], title=e.title if e else None, when=cw.when(cw.current(e)) if e else None, copy_says=says))
        out.append(CalendarRunOut(id=r.id, created_at=r.created_at, status=r.status, is_trial=r.is_trial, error=r.error, counts={k: v for k, v in r.stats.items() if isinstance(v, int)}, steps=steps))
    return out


def conflicts(db: Session) -> list[ConflictOut]:
    """Those that wait, and copies that were left alone but can still be restored."""
    K, L, E = m.CalendarConflict, m.CalendarLink, m.CalendarEvent
    out, seen = [], set()
    stmt = select(K, L).outerjoin(L, L.id == K.link_id).join(m.CalendarSync, m.CalendarSync.id == K.sync_id).where(m.CalendarSync.archived_at.is_(None), or_(K.open_key.is_not(None), L.state.in_(("deleted", "kept"))))
    for k, link in db.execute(stmt.order_by(K.open_key.is_(None), K.created_at.desc()).limit(200)):
        if link and link.id in seen:
            continue
        seen.add(link.id if link else k.id)
        event = lambda c, x: db.scalar(select(E).where(E.calendar_id == c, E.external_id == x))  # noqa: E731
        original = event(link.source_calendar_id, link.source_external_id) if link else None
        copy = event(k.calendar_id, link.target_external_id if link else k.external_id)
        if k.open_key is None and (original is None or original.ends_at <= m.now()):
            continue
        calendar = db.get(m.Calendar, k.calendar_id)
        choices = CHOICES[k.kind] if k.open_key else ["restore"]
        out.append(ConflictOut(id=k.id, created_at=k.created_at, sync_id=k.sync_id, kind=k.kind, open=k.open_key is not None, choice=k.choice, choices=choices, calendar=calendar.name if calendar else None, original=_name(original), copy=_name(copy)))
    return out
