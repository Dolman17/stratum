"""Celery entry point. Redis only wakes workers; the job rows in PostgreSQL are the source of truth."""

from __future__ import annotations

from celery.signals import celeryd_init, worker_process_init, worker_ready
from stratum import health, logs
from stratum.config import get_settings
from stratum.db import identify, new_session
from stratum.jobs import claim, execute, load_handlers
from stratum.queue import app

get_settings().require_ready()
logs.configure(get_settings().log_level)
load_handlers()


@app.task(name="stratum.drain")
def drain(queue: str) -> int:
    """Run due jobs, most urgent first. Stops after a batch so that other queues get a turn."""
    done = 0
    while done < 25:
        with new_session() as db:
            row = claim(db, queue)
            if row is None:
                break
            execute(db, row)
        done += 1
    if done == 25:
        drain.apply_async((queue,), queue=queue)
    return done


@celeryd_init.connect
def name_worker(sender: str | None = None, **_: object) -> None:
    identify("worker-gpu" if str(sender).startswith("gpu") else "worker")


@worker_process_init.connect
def report_health(**_: object) -> None:
    """In each child process, because each has a pool of its own."""
    health.start()


@worker_ready.connect
def catch_up(sender: object = None, **_: object) -> None:
    """Anything queued while no worker was running."""
    from stratum.models.output import QUEUES

    for queue in QUEUES:
        drain.apply_async((queue,), queue=queue)


__all__ = ["app"]
