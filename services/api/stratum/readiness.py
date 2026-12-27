"""Whether this process can serve. It uses its own two threads and its own connection, so a full pool cannot make it hang."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from functools import lru_cache

import redis
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .config import get_settings
from .db import engine, single
from .pool import monitor
from .ratelimit import client

LIMIT = 3.0  # Docker gives up after four seconds.
_threads = ThreadPoolExecutor(2, thread_name_prefix="readiness")
_guard = threading.Lock()
_running: Future[dict[str, bool]] | None = None


@lru_cache(maxsize=2)
def _direct(url: str) -> Engine:
    return single(connect_timeout=2, options="-c timezone=UTC -c statement_timeout=2000")


def database() -> bool:
    """Reachable, and with the tables of this version."""
    try:
        with _direct(get_settings().sqlalchemy_url).connect() as c:
            return c.scalar(text("SELECT count(*) FROM alembic_version")) == 1
    except Exception:
        return False


def queue() -> bool:
    try:
        return bool(client().ping())
    except redis.RedisError:
        return False


def _check() -> dict[str, bool]:
    return {"database": database(), "redis": queue()}


async def readiness() -> dict[str, bool]:
    """One check at a time. Everyone who asks meanwhile gets the same answer."""
    global _running
    with _guard:
        if _running is None or _running.done():
            _running = _threads.submit(_check)
        running = _running
    engine()  # Sets the size of the pool. It opens no connection.
    try:
        checks = dict(await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(running)), LIMIT))
    except TimeoutError:
        checks = {"database": False, "redis": False}
    return {**checks, "connections": monitor.available()}
