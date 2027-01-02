from __future__ import annotations

import email.utils
import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from .. import models as m
from ..connections import PERSONAL_CALENDAR
from ..converter.core import html_text
from ..errors import ApiError
from ..events import emit
from ..jobs import Permanent, Retry, enqueue, heartbeat, job
from ..services import erase, ingestion
from ..services.clock import today
from ..services.intake import TO_ASSESS
from . import dropbox, google, matching, microsoft
from .base import Api, AuthExpired, CursorExpired, Forbidden, NotFound, OAuth, ProviderError, Temporary, require

FIRST_DAYS, RESYNC_DAYS, LIMIT = 60, 30, 1000


def oauth_for(connection: str) -> OAuth:
    """By the name of the connection, which for most is the provider."""
    if connection == PERSONAL_CALENDAR:
        return microsoft.calendar_oauth()
    return {"google": google.OAUTH, "dropbox": dropbox.OAUTH, "microsoft": microsoft.oauth()}[connection]


def api_for(db: Session, account: m.IntegrationAccount) -> Api:
    return Api(db, oauth_for(account.application or account.provider), account)


def cursor_row(db: Session, account: m.IntegrationAccount, stream: str) -> m.SyncCursor:
    row = db.scalar(select(m.SyncCursor).where(m.SyncCursor.account_id == account.id, m.SyncCursor.stream == stream))
    if row is None:
        row = m.SyncCursor(account_id=account.id, stream=stream)
        db.add(row)
        db.flush()
    return row


def _account(db: Session, row: m.Job) -> m.IntegrationAccount | None:
    account = db.get(m.IntegrationAccount, uuid.UUID(row.payload["account_id"]))
    return account if account and account.status in ("connected", "error") and account.archived_at is None else None


def run_stream(db: Session, row: m.Job, account: m.IntegrationAccount, stream: str, work: Any) -> dict[str, Any]:
    """Record the run, and translate provider errors into retry, reconnect or stop."""
    run = m.SyncRun(account_id=account.id, stream=stream)
    db.add(run)
    db.commit()
    run_id, account_id = run.id, account.id
    try:
        stats = work()
        run.status, run.stats, run.finished_at = "succeeded", stats, m.now()
        account.status, account.last_success_at, account.last_error = "connected", m.now(), None
        emit(db, "sync", {"provider": account.provider, "stream": stream, "status": "succeeded"})
        db.commit()
        return stats
    except (ProviderError, ApiError) as exc:
        db.rollback()
        run = db.get(m.SyncRun, run_id, populate_existing=True)  # type: ignore[assignment]
        fresh = db.get(m.IntegrationAccount, account_id, populate_existing=True)
        assert run is not None and fresh is not None
        run.status, run.error, run.finished_at = "failed", str(exc)[:500], m.now()
        fresh.last_error = str(exc)[:500]
        fresh.status = "expired" if isinstance(exc, AuthExpired) else "error"
        emit(db, "sync", {"provider": fresh.provider, "stream": stream, "status": "failed"})
        db.commit()
        if isinstance(exc, Temporary):
            raise Retry(str(exc), exc.after) from exc
        raise Permanent(str(exc)) from exc


# --- Gmail ------------------------------------------------------------------------------------------------------
def _addresses(msg: Any, *names: str) -> list[str]:
    values = [str(v) for n in names for v in msg.get_all(n, [])]
    return [a.lower() for _, a in email.utils.getaddresses(values) if a]


def store_message(db: Session, account: m.IntegrationAccount, item: dict[str, Any]) -> bool:
    """Save one message as an immutable source. Returns False if it was already stored."""
    thread = db.scalar(select(m.Email).where(m.Email.account_id == account.id, m.Email.external_thread_id == item["thread_id"]).with_for_update())
    if thread and db.scalar(select(m.EmailMessage.id).where(m.EmailMessage.email_id == thread.id, m.EmailMessage.external_id == item["id"])):
        return False
    msg = BytesParser(policy=policy.default).parsebytes(item["raw"])
    at = datetime.fromtimestamp(item["internal_date"], UTC)
    sender, to, cc = _addresses(msg, "from"), _addresses(msg, "to"), _addresses(msg, "cc")
    subject, rfc_id = str(msg["subject"] or "(no subject)")[:1000], str(msg["message-id"] or "").strip()[:500] or None
    outbound = account.external_account in sender
    if thread is None:
        thread = m.Email(account_id=account.id, external_thread_id=item["thread_id"], subject=subject, channel="gmail", last_message_at=at)
        db.add(thread)
        thread.match_candidates = matching.candidates(db, sender + to + cc)
        thread.match_status, client_id = matching.decide(thread.match_candidates)
        thread.client_id = client_id
        db.flush()
        if rfc_id:
            twin = db.scalar(select(m.EmailMessage.email_id).where(m.EmailMessage.rfc_message_id == rfc_id, m.EmailMessage.email_id != thread.id).limit(1))
            thread.duplicate_of_id = twin
    elif thread.archived_at and thread.subject == erase.ERASED:
        # Its earlier messages were permanently removed. This is a new one, so the thread is shown again.
        thread.archived_at, thread.subject, thread.status = None, subject, "sent" if outbound else "new"
    elif not outbound and thread.status not in TO_ASSESS:
        thread.status = "new"  # A new message puts the thread back among those to assess, whatever was decided before.
    thread.participants = sorted(set(thread.participants) | set(sender + to + cc))
    thread.last_message_at = max(thread.last_message_at, at)
    body_part = msg.get_body(preferencelist=("plain", "html"))
    body = ""
    if body_part is not None:
        try:
            body = body_part.get_content()
        except (LookupError, UnicodeError):
            body = body_part.get_payload(decode=True).decode("latin-1")  # type: ignore[union-attr]
        if body_part.get_content_type() == "text/html":
            body = html_text(body)
    source, version = ingestion.add_source(
        db, ingestion.bytes_io(item["raw"]), f"{item['id']}.eml", title=subject[:500], provider="gmail", external_id=f"gmail:{account.id}:{item['id']}",
        kind="email", client_id=thread.client_id, mime="message/rfc822",
    )  # fmt: skip
    row = m.EmailMessage(
        email_id=thread.id, client_id=thread.client_id, external_id=item["id"], rfc_message_id=rfc_id, direction="outbound" if outbound else "inbound",
        sender=(sender or [""])[0][:500], recipients=to, cc=cc, received_at=at, body_text=body.replace("\x00", "")[:500_000], source_version_id=version.id,
    )  # fmt: skip
    db.add(row)
    db.flush()
    for n, part in enumerate(msg.iter_attachments()):
        data = part.get_payload(decode=True)
        if not isinstance(data, bytes) or not data:
            continue
        name = ingestion.safe_name(part.get_filename() or f"attachment-{n + 1}")
        attached = None
        try:
            _, attached = ingestion.add_source(
                db, ingestion.bytes_io(data), name, provider="gmail", external_id=f"gmail:{account.id}:{item['id']}:{n}", kind="attachment",
                client_id=thread.client_id, derived_from=version.id,
            )  # fmt: skip
        except ApiError as exc:
            if exc.status != 422:
                raise  # An unsupported type is listed without a file. It is still inside the stored original email.
        db.add(m.Attachment(message_id=row.id, client_id=thread.client_id, filename=name, mime=part.get_content_type()[:200], size=len(data),
                            sha256=hashlib.sha256(data).hexdigest(), source_version_id=attached.id if attached else None))  # fmt: skip
    emit(db, "intake", {"id": str(thread.id)}, thread.client_id)
    return True


@job("sync.gmail", "ingestion")
def sync_gmail(db: Session, row: m.Job) -> dict[str, Any]:
    account = _account(db, row)
    if account is None:
        return {"skipped": "not connected"}

    def work() -> dict[str, Any]:
        require(account, "mail_read", "read mail")
        api, position = api_for(db, account), cursor_row(db, account, "gmail")
        labels = account.config.get("labels", [])
        recovered = False
        if position.cursor:
            try:
                ids, latest = google.changes(api, position.cursor, labels)
            except CursorExpired:
                ids, latest = google.message_ids(api, RESYNC_DAYS, labels, LIMIT)
                recovered = True
        else:
            ids, latest = google.message_ids(api, FIRST_DAYS, labels, LIMIT)
        added = 0
        for n, mid in enumerate(reversed(ids)):
            if db.scalar(select(m.EmailMessage.id).join(m.Email).where(m.Email.account_id == account.id, m.EmailMessage.external_id == mid)):
                continue
            try:
                added += store_message(db, account, google.raw_message(api, mid))
            except NotFound:
                continue  # Deleted between listing and reading.
            db.commit()
            if n % 10 == 0:
                heartbeat(db, row)
        position.cursor = latest  # Moves only after every message is stored.
        return {"seen": len(ids), "added": added, "recovered_cursor": recovered, "limited": len(ids) >= LIMIT}

    return run_stream(db, row, account, "gmail", work)


# --- Calendar ---------------------------------------------------------------------------------------------------
PAST, AHEAD, CHECKS = timedelta(days=30), timedelta(days=180), 200


def _main_calendar(db: Session, account: m.IntegrationAccount) -> None:
    """A Google account that may not list calendars still has its main one, which Stratum has always read."""
    C = m.Calendar
    if account.provider == "google" and not db.scalar(select(C.id).where(C.account_id == account.id, C.is_primary).limit(1)):
        db.add(C(account_id=account.id, external_id=account.external_account, name=account.external_account, access="owner", is_primary=True, is_read=True))
        db.commit()


@job("sync.calendar", "ingestion")
def sync_calendar(db: Session, row: m.Job) -> dict[str, Any]:
    account = _account(db, row)
    if account is None:
        return {"skipped": "not connected"}

    def work() -> dict[str, Any]:
        require(account, "calendar_read", "read calendar")
        _main_calendar(db, account)
        C = m.Calendar
        total, problem = {"changed": 0, "cancelled": 0}, None
        for id_ in db.scalars(select(C.id).where(C.account_id == account.id, C.is_read, C.missing_since.is_(None)).order_by(C.is_primary.desc(), C.name)).all():
            try:
                for key, n in read_calendar(db, account, db.get(C, id_)).items():  # type: ignore[arg-type]
                    total[key] += n
                db.commit()
            except Busy:
                db.rollback()  # It is being read, which is all that was asked.
            except Forbidden as exc:  # One calendar. The others are still read, and the fault is reported at the end.
                db.rollback()
                problem = exc
            heartbeat(db, row)
        if problem:
            raise problem
        emit(db, "calendar", {"changed": total["changed"] + total["cancelled"]})
        return total

    return run_stream(db, row, account, "calendar", work)


class Busy(Exception):
    """Another job reads this calendar at the moment."""


def read_calendar(db: Session, account: m.IntegrationAccount, calendar: m.Calendar) -> dict[str, int]:
    """Read one calendar, one job at a time. The caller commits."""
    C, now, id_ = m.Calendar, m.now(), calendar.id
    mark = lambda until, *where: db.execute(update(C).where(C.id == id_, *where).values(reading_until=until).returning(C.id).execution_options(synchronize_session=False)).first()  # noqa: E731
    free = mark(now + timedelta(minutes=10), or_(C.reading_until.is_(None), C.reading_until < now))
    db.commit()
    if not free:
        raise Busy(f"Another job is reading {calendar.name}")
    try:
        out = _read_calendar(db, account, calendar)
        db.flush()
        mark(None)
        return out
    except BaseException:
        db.rollback()
        mark(None)
        db.commit()
        raise


def _read_calendar(db: Session, account: m.IntegrationAccount, calendar: m.Calendar) -> dict[str, int]:
    """The changes since last time or, once a day, the whole window, which moves forward with the date.

    Everything is asked for before anything is written. An event that a full list leaves out is asked for by itself,
    and only a clear "not found" or "cancelled" counts as a deletion. Any other fault ends the run without a change."""
    E = m.CalendarEvent
    provider: Any = {"google": google, "microsoft": microsoft}[account.provider]
    api, now = api_for(db, account), m.now()
    start, end = now - PAST, now + AHEAD
    stream = f"calendar:{calendar.id}"
    cursor = db.scalar(select(m.SyncCursor.cursor).where(m.SyncCursor.account_id == account.id, m.SyncCursor.stream == stream))
    if calendar.full_read_at is None or today(calendar.full_read_at) < today(now):
        cursor = None
    try:
        try:
            items, latest = provider.events(api, calendar, cursor, start, end)
        except CursorExpired:
            cursor = None
            items, latest = provider.events(api, calendar, None, start, end)
    except NotFound:  # The calendar itself, which says nothing about its events.
        calendar.missing_since = now
        return {}
    complete = True
    if cursor is None:
        listed = {i["external_id"] for i in items}
        stored = select(E.external_id).where(E.calendar_id == calendar.id, E.status != "cancelled", E.ends_at > start, E.starts_at < end).order_by(E.starts_at)
        absent = [i for i in db.scalars(stored) if i not in listed]
        complete = len(absent) <= CHECKS
        for external_id in absent[:CHECKS]:
            try:
                items.append(provider.event(api, calendar, external_id))
            except (NotFound, CursorExpired):  # Google may answer 410 for an event that was deleted.
                items.append({"external_id": external_id, "status": "cancelled"})
    out = {"changed": 0, "cancelled": 0}
    for item in items:
        if result := _store_event(db, account, calendar, item):
            out[result] += 1
    if latest:
        cursor_row(db, account, stream).cursor = latest
    if cursor is None and complete:
        calendar.full_read_at = now
    return out


def _store_event(db: Session, account: m.IntegrationAccount, calendar: m.Calendar, item: dict[str, Any]) -> str | None:
    E = m.CalendarEvent
    here = E.calendar_id == calendar.id
    if calendar.is_primary:  # Stored by a version of Stratum that knew only the main calendar.
        here = here | (E.calendar_id.is_(None) & (E.account_id == account.id))
    event = db.scalar(select(E).where(here, E.external_id == item["external_id"]).order_by(E.calendar_id.nulls_last()).limit(1))
    if event is None:
        if "starts_at" not in item or item["status"] == "cancelled" or erase.event_erased(db, account.id, item):
            return None
        event = E(account_id=account.id, calendar_id=calendar.id, **item)
        status, client_id = matching.decide(matching.candidates(db, [*item["attendees"], item["organiser"] or ""]))
        event.client_id = client_id if status == "confirmed" else None
        db.add(event)
    else:
        event.calendar_id = calendar.id
        if event.status == item["status"] and (event.status == "cancelled" or item["change_version"] and event.change_version == item["change_version"]):
            return None
        for key, value in item.items():
            setattr(event, key, value)
    db.flush()
    meeting = db.scalar(select(m.Meeting).where(m.Meeting.calendar_event_id == event.id))
    if meeting and meeting.status in ("planned", "prepared"):
        meeting.starts_at, meeting.ends_at, meeting.title, meeting.join_url = event.starts_at, event.ends_at, event.title, event.join_url
        if event.status == "cancelled":
            meeting.status = "cancelled"
    return "cancelled" if event.status == "cancelled" else "changed"


@job("sync.calendar_lists", "ingestion")
def sync_calendar_lists(db: Session, row: m.Job) -> dict[str, Any]:
    account = _account(db, row)
    if account is None:
        return {"skipped": "not connected"}

    def work() -> dict[str, Any]:
        require(account, "calendar_list", "list calendars")
        found = {"google": google, "microsoft": microsoft}[account.provider].calendars(api_for(db, account))  # type: ignore[attr-defined]
        known = {c.external_id: c for c in db.scalars(select(m.Calendar).where(m.Calendar.account_id == account.id))}
        for item in found:
            # The main one may have been recorded before the provider was asked for the list.
            key = item["external_id"] if item["external_id"] in known else next((k for k, c in known.items() if item["is_primary"] and c.is_primary and c.external_id == account.external_account), None)
            calendar = known.pop(key) if key else None
            if calendar is None:
                db.add(m.Calendar(account_id=account.id, is_read=account.provider == "google" and item["is_primary"], **item))
                continue
            for name, value in item.items():
                setattr(calendar, name, value)
            calendar.missing_since = None
        # Only reached with the complete list. The record stays, because events and later choices refer to it.
        for calendar in known.values():
            calendar.missing_since = calendar.missing_since or m.now()
        emit(db, "calendar", {"calendars": len(found)})
        return {"calendars": len(found), "missing": len(known)}

    return run_stream(db, row, account, "calendars", work)


# --- Dropbox ----------------------------------------------------------------------------------------------------
def inside(path: str, root: str) -> bool:
    return path.lower().startswith(root.lower().rstrip("/") + "/")


@job("sync.dropbox", "ingestion")
def sync_dropbox(db: Session, row: m.Job) -> dict[str, Any]:
    account = _account(db, row)
    if account is None:
        return {"skipped": "not connected"}
    totals: dict[str, Any] = {}
    for root in db.scalars(select(m.ClientFolderRoot).where(m.ClientFolderRoot.archived_at.is_(None))).all():
        totals[str(root.id)] = run_stream(db, row, account, f"dropbox:{root.id}", lambda r=root: _sync_root(db, row, account, r))
    return totals


OWN = m.Source.external_id.not_like("folder:%")  # Files of a case folder belong to that link, which follows them itself.


def _sync_root(db: Session, row: m.Job, account: m.IntegrationAccount, root: m.ClientFolderRoot) -> dict[str, Any]:
    require(account, "files_read", "read files")
    api, position = api_for(db, account), cursor_row(db, account, f"dropbox:{root.id}")
    fresh = position.cursor is None
    try:
        entries, latest = dropbox.changes(api, root.path, position.cursor)
    except CursorExpired:
        entries, latest = dropbox.changes(api, root.path, None)
        fresh = True
    stats = {"added": 0, "updated": 0, "moved": 0, "deleted": 0, "skipped": 0}
    seen: set[str] = set()
    # A folder that was given to a case or a library is not also filed under the whole client, not even after it was unlinked.
    apart = list(db.scalars(select(m.FolderLink.path).where(m.FolderLink.client_id == root.client_id, m.FolderLink.namespace.is_(None))))
    # Deletions come first, so a move (delete plus add with the same file ID) ends as active.
    for e in sorted(entries, key=lambda x: x[".tag"] != "deleted"):
        path = e["path_display"]
        if not inside(path, root.path):
            stats["skipped"] += 1
            continue
        if e[".tag"] == "deleted":
            for gone in db.scalars(select(m.Source).where(m.Source.provider == "dropbox", m.Source.client_id == root.client_id, m.Source.state == "active", OWN, (m.Source.path.ilike(path.replace("%", "\\%").replace("_", "\\_"))) | (m.Source.path.ilike(path.replace("%", "\\%").replace("_", "\\_") + "/%")))):
                gone.state = "deleted_at_origin"  # The preserved copy stays, subject to retention.
                stats["deleted"] += 1
            continue
        if e[".tag"] != "file":
            continue
        source: m.Source | None
        external = f"dropbox:{e['id']}"
        seen.add(external)
        if any(inside(path, x) for x in apart):
            stats["skipped"] += 1
            continue
        source = db.scalar(select(m.Source).where(m.Source.provider == "dropbox", m.Source.external_id == external))
        if source and source.client_id != root.client_id:
            stats["skipped"] += 1  # Moved between client folders at Dropbox: evidence never changes client by itself.
            continue
        if source and source.state == "purged":
            stats["skipped"] += 1  # Permanently removed here. It does not come back because Dropbox still has it.
            continue
        if source and source.path != path:
            source.path, source.title = path, e["name"]
            stats["moved"] += 1
        if source and source.state != "active":
            source.state = "active"
        if source and db.scalar(select(m.SourceVersion.id).where(m.SourceVersion.source_id == source.id, m.SourceVersion.revision == e["rev"])):
            continue
        if not e.get("is_downloadable", True) or e["size"] > ingestion.get_settings().max_upload_bytes or e["size"] == 0:
            stats["skipped"] += 1
            continue
        data = dropbox.download(api, e["rev"])
        try:
            if source is None:
                ingestion.add_source(db, ingestion.bytes_io(data), e["name"], provider="dropbox", external_id=external, client_id=root.client_id, path=path, revision=e["rev"])
                stats["added"] += 1
            else:
                _, created = ingestion.add_version(db, source, ingestion.bytes_io(data), e["name"], revision=e["rev"])
                stats["updated"] += created
        except ApiError as exc:
            if exc.status != 422:
                raise
            db.rollback()
            stats["skipped"] += 1
            position = cursor_row(db, account, f"dropbox:{root.id}")
            continue
        db.commit()
        heartbeat(db, row)
    if fresh:  # A full listing also shows what is missing.
        for source in db.scalars(select(m.Source).where(m.Source.provider == "dropbox", m.Source.client_id == root.client_id, m.Source.state == "active", OWN)):
            if source.path and inside(source.path, root.path) and source.external_id not in seen:
                source.state = "missing"
                stats["deleted"] += 1
    position.cursor = latest
    return stats


# --- Teams transcripts ------------------------------------------------------------------------------------------
@job("sync.teams", "ingestion")
def sync_teams(db: Session, row: m.Job) -> dict[str, Any]:
    """Ask for transcripts of finished Teams meetings. Refusal is normal for guests and is shown on the meeting."""
    from ..services import meetings

    account = _account(db, row)
    if account is None:
        return {"skipped": "not connected"}

    def work() -> dict[str, Any]:
        require(account, "transcripts_read", "read transcripts")
        api, stats = api_for(db, account), {"imported": 0, "denied": 0, "missing": 0}
        due = db.scalars(select(m.Meeting).where(
            m.Meeting.join_url.like("https://teams.%"), m.Meeting.ends_at < m.now(), m.Meeting.status != "cancelled",
            m.Meeting.transcript_state.in_(("none", "awaiting_provider")), m.Meeting.archived_at.is_(None),
        )).all()  # fmt: skip
        for meeting in due:
            try:
                external = microsoft.find_meeting(api, meeting.join_url or "")
                found = microsoft.transcripts(api, external) if external else []
                if external is None:
                    meeting.transcript_state = "provider_denied"
                    stats["denied"] += 1
                elif not found:
                    late = meeting.ends_at and (m.now() - meeting.ends_at).total_seconds() > 48 * 3600
                    meeting.transcript_state = "provider_missing" if late else "awaiting_provider"
                    stats["missing"] += 1
                for t in found:
                    data = microsoft.transcript_vtt(api, external or "", t["id"])
                    if meetings.import_transcript(db, meeting, f"teams-{t['id'][:40]}.vtt", data, origin="microsoft", external_id=f"teams:{t['id']}"):
                        stats["imported"] += 1
            except (Forbidden, NotFound):
                meeting.transcript_state = "provider_denied"
                stats["denied"] += 1
            emit(db, "meeting", {"id": str(meeting.id), "transcript": meeting.transcript_state}, meeting.client_id, meeting.matter_id)
            db.commit()
        return stats

    return run_stream(db, row, account, "teams", work)


CONNECTIONS = ("google", "dropbox", "microsoft", PERSONAL_CALENDAR)  # In the order that Settings shows them.
STREAMS = {"google": ["sync.gmail", "sync.calendar", "sync.calendar_lists"], "dropbox": ["sync.dropbox"], "microsoft": ["sync.teams", "sync.calendar", "sync.calendar_lists"]}
CAPABILITY = {"sync.gmail": "mail_read", "sync.calendar": "calendar_read", "sync.calendar_lists": "calendar_list", "sync.dropbox": "files_read", "sync.teams": "transcripts_read"}


def start(db: Session, account: m.IntegrationAccount, only: str | None = None, priority: str = "routine") -> list[m.Job]:
    out = []
    for kind in STREAMS[account.provider]:
        if (only and kind != only) or not account.capabilities.get(CAPABILITY[kind]):
            continue
        waiting = db.scalar(select(m.Job).where(m.Job.kind == kind, m.Job.status.in_(("queued", "running")), m.Job.payload["account_id"].astext == str(account.id)).limit(1))
        out.append(waiting or enqueue(db, kind, {"account_id": str(account.id)}, priority=priority))
    return out
