"""Database connections: who holds one, for how long, and what happens when there is none.

A request or a job owns one session. Code that waits for something outside calls ``outside()`` first, so the connection goes back
to the pool while it waits. Code without a session of its own uses ``read_session()``, which never takes a second connection.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import ORMExecuteState, Session, sessionmaker
from sqlalchemy.pool import NullPool

from .config import get_settings
from .pool import MonitoredPool, monitor

SERVICE = "stratum"


def identify(service: str) -> None:
    """Name this process, for pg_stat_activity and for System health. Call it before the first connection."""
    global SERVICE
    SERVICE = service


def _connect_args(**extra: Any) -> dict[str, Any]:
    s = get_settings()
    options = "-c timezone=UTC"
    if SERVICE == "api":  # Jobs may rightly run for hours. A request may not hold a connection that long.
        options += f" -c statement_timeout={s.database_statement_timeout_seconds * 1000} -c idle_in_transaction_session_timeout={s.database_idle_transaction_seconds * 1000}"
    return {
        "options": options, "application_name": f"stratum-{SERVICE}"[:63], "connect_timeout": s.database_connect_timeout_seconds,
        "keepalives_idle": 30, "keepalives_interval": 10, "keepalives_count": 3, **extra,
    }  # fmt: skip


@lru_cache
def engine() -> Engine:
    s = get_settings()
    monitor.capacity(s.database_pool_size, s.database_max_overflow)
    return create_engine(
        s.sqlalchemy_url,
        poolclass=MonitoredPool,
        pool_pre_ping=True,
        pool_size=s.database_pool_size,
        max_overflow=s.database_max_overflow,
        pool_timeout=s.database_pool_timeout_seconds,
        connect_args=_connect_args(),
        hide_parameters=True,  # Error texts would otherwise carry client content into logs.
    )


def single(**connect_args: Any) -> Engine:
    """Connections outside the pool: for the scheduler's lock, and for health checks, which must work when the pool is full."""
    return create_engine(get_settings().sqlalchemy_url, poolclass=NullPool, connect_args=_connect_args(**connect_args), hide_parameters=True)


class StratumSession(Session):
    def connection(self, *args: Any, **kw: Any) -> Any:
        """What is done with the bare connection cannot be seen, so it counts as unfinished work. See outside()."""
        self.info["unfinished"] = True
        return super().connection(*args, **kw)


@lru_cache
def _factory() -> sessionmaker[Session]:
    return sessionmaker(engine(), class_=StratumSession, expire_on_commit=False)


def new_session() -> Session:
    return _factory()()


# --- The session that this request or job already has -----------------------------------------------------------
class Work:
    """One request or job. Shared by every thread that serves it."""

    __slots__ = ("held", "request_id", "scope", "session")

    def __init__(self, scope: Any = None, request_id: str | None = None):
        self.session: Session | None = None
        self.scope, self.request_id, self.held = scope, request_id, 0

    @property
    def route(self) -> str:
        """The template of the address, such as /matters/{id}. Never the address itself."""
        return getattr((self.scope or {}).get("route"), "path", "") if self.scope is not None else ""


WORK: ContextVar[Work | None] = ContextVar("stratum_work", default=None)


@contextmanager
def bound(db: Session) -> Iterator[Session]:
    work = Work()
    work.session = db
    token = WORK.set(work)
    try:
        yield db
    finally:
        WORK.reset(token)


@contextmanager
def read_session() -> Iterator[Session]:
    """The session in use here if it already holds a connection. Otherwise a short one of its own."""
    work = WORK.get()
    held = work.session if work else None
    if held is not None and held.in_transaction() and held.is_active:
        yield held
    else:
        with new_session() as db:
            yield db


def outside() -> None:
    """About to wait for a network, a file scan or a program: give the connection back, unless that would commit unfinished work."""
    work = WORK.get()
    db = work.session if work else None
    if db is None or not db.in_transaction() or not db.is_active or db.in_nested_transaction():
        return
    if db.info.get("unfinished") or db.new or db.dirty or db.deleted:
        return
    db.commit()  # Only reads happened, so this ends the transaction and nothing else.


@event.listens_for(Session, "do_orm_execute")
def _note(state: ORMExecuteState) -> None:
    """Remember writes and locks. Anything that is not plainly a read counts as one."""
    if not state.is_select or getattr(state.statement, "_for_update_arg", None) is not None:
        state.session.info["unfinished"] = True


@event.listens_for(Session, "after_flush")
def _note_flush(db: Session, *_: object) -> None:
    db.info["unfinished"] = True


@event.listens_for(Session, "after_commit")
@event.listens_for(Session, "after_rollback")
def _finished(db: Session) -> None:
    db.info.pop("unfinished", None)


def get_db() -> Iterator[Session]:
    with new_session() as db:
        if work := WORK.get():
            work.session = db
        try:
            yield db
        except BaseException:
            db.rollback()
            raise
