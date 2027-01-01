"""Durable jobs (ADR-0005). Postgres is the truth; Celery messages only wake a queue."""

from __future__ import annotations

import logging
import random
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

from sqlalchemy import event, or_, select, text
from sqlalchemy.orm import Session

from . import models as m
from .db import bound
from .events import emit

log = logging.getLogger("stratum.jobs")
PRIORITY = {"interactive": 10, "live": 20, "post_meeting": 30, "routine": 50, "overnight": 80}
STALE_AFTER = timedelta(minutes=5)


class Retry(Exception):
    """Temporary failure. ``after`` overrides the backoff, for example from Retry-After."""

    def __init__(self, message: str, after: float | None = None):
        super().__init__(message)
        self.after = after


class Defer(Exception):
    """The job cannot run yet (for example, the GPU is busy). Does not use up an attempt."""

    def __init__(self, message: str, after: float = 15):
        super().__init__(message)
        self.after = after


class Permanent(Exception):
    """Retrying will not help."""


Handler = Callable[[Session, m.Job], dict[str, Any] | None]
HANDLERS: dict[str, tuple[Handler, str]] = {}


def job(kind: str, queue: str) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        HANDLERS[kind] = (fn, queue)
        return fn

    return register


def load_handlers() -> None:
    import importlib

    for name in (
        "services.ingestion", "services.meetings", "services.bundles", "services.documents", "services.legal", "services.reports",
        "services.ops", "services.sending", "services.captures", "services.folders", "services.analysis", "services.policies", "services.hearings", "services.hearing_claude", "services.hearing_records", "integrations.sync", "integrations.calendar_write", "integrations.calendar_sync", "ai.runner", "ai.benchmark", "ai.install",
    ):  # fmt: skip
        importlib.import_module(f"stratum.{name}")


def enqueue(
    db: Session,
    kind: str,
    payload: dict[str, Any] | None = None,
    *,
    priority: str = "routine",
    client_id: uuid.UUID | None = None,
    matter_id: uuid.UUID | None = None,
    idempotency_key: str | None = None,
    max_attempts: int = 5,
    delay: float = 0,
) -> m.Job:
    if kind not in HANDLERS:
        load_handlers()
    queue = HANDLERS[kind][1]
    if idempotency_key:
        existing = db.scalar(select(m.Job).where(m.Job.idempotency_key == idempotency_key))
        if existing:
            return existing
    row = m.Job(
        kind=kind, queue=queue, payload=payload or {}, priority=PRIORITY[priority], client_id=client_id, matter_id=matter_id,
        idempotency_key=idempotency_key, max_attempts=max_attempts, run_after=m.now() + timedelta(seconds=delay),
    )  # fmt: skip
    db.add(row)
    db.flush()
    db.add(m.Outbox(topic="job.wake", idempotency_key=f"job:{row.id}:0", payload={"queue": queue}))
    emit(db, "job", {"id": str(row.id), "kind": kind, "status": "queued"}, client_id, matter_id)
    db.info.setdefault("wake", set()).add(queue)
    return row


@event.listens_for(Session, "after_commit")
def _wake_after_commit(db: Session) -> None:
    queues = db.info.pop("wake", None)
    if queues:
        for queue in queues:
            wake(queue)


@event.listens_for(Session, "after_rollback")
def _forget(db: Session) -> None:
    db.info.pop("wake", None)


def wake(queue: str) -> bool:
    from .config import get_settings
    from .queue import app

    if get_settings().environment == "test":
        return False
    try:
        app.send_task("stratum.drain", args=[queue], queue=queue, retry=False)
        return True
    except Exception as exc:  # The outbox relay sends it again.
        log.warning("queue unavailable", extra={"queue": queue, "error_type": type(exc).__name__})
        return False


def relay_outbox(db: Session, limit: int = 200) -> int:
    rows = db.scalars(
        select(m.Outbox).where(m.Outbox.topic == "job.wake", m.Outbox.state == "pending").limit(limit).with_for_update(skip_locked=True)
    ).all()
    queues = {r.payload["queue"] for r in rows}
    due = db.scalars(select(m.Job.queue).where(m.Job.status == "queued", m.Job.run_after <= m.now()).distinct()).all()
    sent = {q: wake(q) for q in queues | set(due)}
    for row in rows:
        row.attempts += 1
        if sent[row.payload["queue"]]:
            row.state, row.delivered_at = "delivered", m.now()
    db.commit()
    return len(rows)


def recover_stale(db: Session) -> int:
    """A worker that died leaves a running job without a heartbeat; put it back."""
    rows = db.scalars(
        select(m.Job)
        .where(m.Job.status == "running", or_(m.Job.heartbeat_at.is_(None), m.Job.heartbeat_at < m.now() - STALE_AFTER))
        .with_for_update(skip_locked=True)
    ).all()
    for row in rows:
        _reschedule(db, row, "The worker stopped before finishing", None)
    db.commit()
    return len(rows)


def claim(db: Session, queue: str | None = None, job_id: uuid.UUID | None = None) -> m.Job | None:
    stmt = select(m.Job).where(m.Job.status == "queued", m.Job.run_after <= m.now())
    if queue:
        stmt = stmt.where(m.Job.queue == queue)
    if job_id:
        stmt = stmt.where(m.Job.id == job_id)
    row = db.scalar(stmt.order_by(m.Job.priority, m.Job.run_after).limit(1).with_for_update(skip_locked=True))
    if row is None:
        db.rollback()
        return None
    row.status, row.started_at, row.heartbeat_at = "running", m.now(), m.now()
    row.attempts += 1
    emit(db, "job", {"id": str(row.id), "kind": row.kind, "status": "running"}, row.client_id, row.matter_id)
    db.commit()
    return row


def heartbeat(db: Session, row: m.Job, **checkpoint: Any) -> None:
    """Save progress. Raises if the job was cancelled, so long work stops at the next checkpoint."""
    status = db.scalar(select(m.Job.status).where(m.Job.id == row.id))
    if status == "cancelled":
        raise Permanent("Cancelled")
    row.heartbeat_at = m.now()
    if checkpoint:
        row.checkpoint = {**row.checkpoint, **checkpoint}
    db.commit()


def _reschedule(db: Session, row: m.Job, message: str, after: float | None) -> None:
    row.error = message[:500]
    if row.attempts >= row.max_attempts:
        row.status, row.finished_at = "dead", m.now()
        for user_id in db.scalars(select(m.User.id).where(m.User.role == "owner", m.User.is_active)):
            notify(db, user_id, "job_failed", f"Background job failed: {row.kind}", "/settings/jobs", f"job-dead:{row.id}:{row.attempts}")
    else:
        backoff = after if after is not None else min(3600, 5 * 2**row.attempts) * random.uniform(0.5, 1.5)  # noqa: S311
        row.status, row.run_after = "queued", m.now() + timedelta(seconds=backoff)
    emit(db, "job", {"id": str(row.id), "kind": row.kind, "status": row.status}, row.client_id, row.matter_id)


def notify(db: Session, user_id: uuid.UUID, kind: str, title: str, link: str | None, key: str, client_id: uuid.UUID | None = None) -> bool:
    from sqlalchemy.dialects.postgresql import insert

    done = db.execute(
        insert(m.Notification)
        .values(id=uuid.uuid4(), created_at=m.now(), user_id=user_id, kind=kind, title=title[:300], link=link, dedupe_key=key, client_id=client_id)
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
    )
    added = bool(done.rowcount)  # type: ignore[attr-defined]
    if added:
        emit(db, "notification", {"kind": kind}, client_id)
    return added


@contextmanager
def _alive(job_id: uuid.UUID) -> Iterator[None]:
    """Show that this process still lives while a handler is busy, for example in pg_dump or FFmpeg."""
    from .db import engine

    done = threading.Event()

    def beat() -> None:
        while not done.wait(60):
            try:
                with engine().begin() as c:
                    c.execute(text("SET LOCAL lock_timeout = '2s'"))
                    c.execute(text("UPDATE jobs SET heartbeat_at = now() WHERE id = :id AND status = 'running'"), {"id": job_id})
            except Exception:  # The next beat tries again.
                log.warning("heartbeat missed", extra={"job_id": str(job_id)})

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()


def execute(db: Session, row: m.Job) -> m.Job:
    if not HANDLERS:
        load_handlers()
    handler = HANDLERS[row.kind][0]
    job_id = row.id
    try:
        with _alive(job_id), bound(db):
            result = handler(db, row)
        row.status, row.result, row.error, row.finished_at = "succeeded", result or {}, None, m.now()
        emit(db, "job", {"id": str(row.id), "kind": row.kind, "status": "succeeded"}, row.client_id, row.matter_id)
        db.commit()
        return row
    except Exception as exc:
        db.rollback()
        fresh = db.get(m.Job, job_id, populate_existing=True)
        if fresh is None or fresh.status == "cancelled":
            db.commit()
            return fresh or row
        log.log(logging.INFO if isinstance(exc, Defer) else logging.WARNING, "job stopped: %s", type(exc).__name__, extra={"job_id": str(job_id), "job_kind": fresh.kind})
        # Known failures carry a message written for people. Anything else may contain content, so only its type is kept.
        message = str(exc) if isinstance(exc, (Retry, Defer, Permanent)) or hasattr(exc, "status") else type(exc).__name__
        if isinstance(exc, Defer):
            fresh.attempts -= 1
            fresh.status, fresh.run_after, fresh.error = "queued", m.now() + timedelta(seconds=exc.after), message[:500]
        elif isinstance(exc, Permanent) or getattr(exc, "status", 500) < 500:
            fresh.attempts = fresh.max_attempts
            _reschedule(db, fresh, message, None)
        else:
            _reschedule(db, fresh, message, getattr(exc, "after", None))
        db.commit()
        return fresh


def drain(db: Session, queue: str | None = None, limit: int = 50) -> int:
    """Run due jobs until the queue is empty. Always takes the most urgent one next."""
    done = 0
    while done < limit:
        row = claim(db, queue)
        if row is None:
            break
        execute(db, row)
        done += 1
    return done


def replay(db: Session, row: m.Job) -> None:
    row.status, row.attempts, row.run_after, row.error, row.finished_at = "queued", 0, m.now(), None, None
    db.add(m.Outbox(topic="job.wake", idempotency_key=f"job:{row.id}:{uuid.uuid4().hex}", payload={"queue": row.queue}))
    db.info.setdefault("wake", set()).add(row.queue)


def set_purge_mode(db: Session) -> None:
    db.execute(text("SET LOCAL stratum.purge = 'on'"))
