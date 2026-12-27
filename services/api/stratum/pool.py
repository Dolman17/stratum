"""A connection pool that knows how it is used. Reading these numbers never needs a connection."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any

from sqlalchemy import event
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.pool import QueuePool

from .logs import sometimes

log = logging.getLogger("stratum.pool")


class PoolMonitor:
    """Counts for this process alone. Everything is bounded and holds no content."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.pool: MonitoredPool | None = None
        self.size = self.overflow = 0
        self._out: dict[int, tuple[float, Any]] = {}
        self._full_since: float | None = None
        self.checkouts = self.checkins = self.timeouts = self.invalidated = self.connect_failures = self.connected = self.nested = 0
        self.waiting = 0
        self.peak = self.peak_window = 0
        self.longest_hold = self.longest_wait = 0.0
        self.recent_timeouts: deque[float] = deque(maxlen=500)

    def capacity(self, size: int, overflow: int) -> None:
        self.size, self.overflow = size, overflow

    # --- events ---
    def taken(self, record: Any) -> None:
        from .db import WORK

        work = WORK.get()
        with self._lock:
            self.checkouts += 1
            self._out[id(record)] = (time.monotonic(), work)
            self.peak = max(self.peak, len(self._out))
            if self.size and len(self._out) >= self.size + self.overflow and self._full_since is None:
                self._full_since = time.monotonic()
            self.peak_window = max(self.peak_window, len(self._out))
            if work is not None:
                work.held += 1
                self.nested += work.held > 1

    def returned(self, record: Any) -> None:
        from .config import get_settings

        with self._lock:
            started, work = self._out.pop(id(record), (None, None))
            if started is None:
                return
            self.checkins += 1
            if len(self._out) < self.size + self.overflow:
                self._full_since = None
            held = time.monotonic() - started
            self.longest_hold = max(self.longest_hold, held)
            if work is not None:
                work.held -= 1
        if held > get_settings().database_slow_hold_seconds and sometimes("slow-hold", 30):
            log.warning("a connection was held for a long time", extra={"held_ms": int(held * 1000), **_who(work)})

    def failed(self) -> None:
        with self._lock:
            self.connect_failures += 1
        if sometimes("connect-failed", 30):
            log.error("no connection to the database")

    def timed_out(self, waited: float) -> None:
        from .db import WORK

        with self._lock:
            self.timeouts += 1
            self.recent_timeouts.append(time.time())
            out = len(self._out)
        if sometimes("pool-full", 10):
            log.error("every database connection was in use", extra={"wait_ms": int(waited * 1000), "pool_in_use": out, "pool_capacity": self.size + self.overflow, **_who(WORK.get())})

    # --- reading ---
    def available(self) -> bool:
        """False when every connection has been out for a while, or someone has just given up waiting. Full for an instant is only busy."""
        now = time.monotonic()
        with self._lock:
            stuck = self._full_since is not None and now - self._full_since > 2
            gave_up = bool(self.recent_timeouts) and time.time() - self.recent_timeouts[-1] < 5 and self._full_since is not None
            return not (stuck or gave_up)

    def snapshot(self) -> dict[str, Any]:
        now, wall = time.monotonic(), time.time()
        with self._lock:
            out = len(self._out)
            total = self.size + self.overflow
            idle = self.pool.checkedin() if self.pool else 0
            last = self.recent_timeouts[-1] if self.recent_timeouts else None
            return {
                "size": self.size, "max_overflow": self.overflow, "capacity": total, "in_use": out, "idle": idle, "remaining": max(0, total - out), "overflow": max(0, out + idle - self.size),
                "waiting": self.waiting, "peak": self.peak, "checkouts": self.checkouts, "checkins": self.checkins, "timeouts": self.timeouts, "last_timeout_at": last,
                "timed_out_recently": last is not None and wall - last < 60, "invalidated": self.invalidated, "connect_failures": self.connect_failures, "opened": self.connected, "nested": self.nested,
                "longest_active_ms": int(max((now - at for at, _ in self._out.values()), default=0) * 1000), "longest_hold_ms": int(self.longest_hold * 1000), "longest_wait_ms": int(self.longest_wait * 1000),
            }  # fmt: skip

    def window(self) -> int:
        """The most in use since the last call."""
        with self._lock:
            peak, self.peak_window = self.peak_window, len(self._out)
            return peak


def _who(work: Any) -> dict[str, Any]:
    return {"route": work.route, "request_id": work.request_id} if work is not None and work.request_id else {}


monitor = PoolMonitor()
# SQLAlchemy names a pool's log after its class. As part of "stratum" it would report every connection that it opens.
logging.getLogger(f"{__name__}.MonitoredPool").setLevel(logging.WARNING)


class MonitoredPool(QueuePool):
    def __init__(self, *args: Any, **kw: Any) -> None:
        super().__init__(*args, **kw)
        monitor.pool = self
        if "_dispatch" in kw:  # A new pool after dispose(), which already has these listeners.
            return
        event.listen(self, "checkout", lambda _c, record, _p: monitor.taken(record))
        event.listen(self, "checkin", lambda _c, record: monitor.returned(record))
        event.listen(self, "connect", lambda *_: _add("connected"))
        event.listen(self, "invalidate", lambda *_: _add("invalidated"))

    def connect(self) -> Any:
        started = time.monotonic()
        with monitor._lock:
            monitor.waiting += 1
        try:
            return super().connect()
        except PoolTimeout:
            monitor.timed_out(time.monotonic() - started)
            raise
        except Exception:
            monitor.failed()
            raise
        finally:
            waited = time.monotonic() - started
            with monitor._lock:
                monitor.waiting -= 1
                monitor.longest_wait = max(monitor.longest_wait, waited)
            if waited > 1 and sometimes("slow-wait", 30):
                log.warning("waited for a database connection", extra={"wait_ms": int(waited * 1000)})


def _add(name: str) -> None:
    with monitor._lock:
        setattr(monitor, name, getattr(monitor, name) + 1)
