"""One scheduler at a time, enforced by a PostgreSQL advisory lock."""

from __future__ import annotations

import logging
import signal
import threading

from sqlalchemy import text
from stratum import logs
from stratum.ai import gpu
from stratum.config import get_settings
from stratum.db import engine, new_session
from stratum.jobs import load_handlers, recover_stale, relay_outbox
from stratum.services.schedule import tick

LOCK = 720_501
log = logging.getLogger("stratum.scheduler")


def run(stop: threading.Event, interval: float = 15) -> None:
    load_handlers()
    with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as lock:
        while not lock.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK}):
            log.info("another scheduler is active; waiting")
            if stop.wait(interval):
                return
        while not stop.is_set():
            lock.execute(text("SELECT 1"))  # Losing this connection loses the lock, so stop rather than run unprotected.
            try:
                with new_session() as db:
                    recover_stale(db)
                    gpu.clear_stale(db)
                    db.commit()
                    tick(db)
                    relay_outbox(db)
            except Exception as exc:
                log.error("scheduler pass failed", extra={"error_type": type(exc).__name__})
            stop.wait(interval)


def main() -> None:
    get_settings().require_ready()
    logs.configure(get_settings().log_level)
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    run(stop)


if __name__ == "__main__":
    main()
