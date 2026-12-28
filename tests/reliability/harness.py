"""Runs the real API under uvicorn against its own throwaway database, so connection use can be watched. Synthetic data only.

    PYTHONPATH=tests/reliability .venv/bin/python tests/reliability/reproduce.py
"""

from __future__ import annotations

import base64
import contextlib
import os
import socket
import tempfile
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parents[2]
DATABASE = os.environ.get("STRATUM_RELIABILITY_DATABASE", "stratum_reliability")
HOST, USER, PASSWORD = os.environ.get("PGHOST", "localhost"), os.environ.get("PGUSER", "stratum"), os.environ.get("PGPASSWORD", "devonly")


def prepare(port: int = 5432, **env: str) -> None:
    """Make an empty, migrated database. Call it before anything imports ``stratum``."""
    import psycopg
    from alembic import command
    from alembic.config import Config

    data = Path(tempfile.mkdtemp(prefix="stratum-reliability-"))
    os.environ.update({
        "STRATUM_ENVIRONMENT": "test", "STRATUM_DATABASE_URL": f"postgresql+psycopg://{USER}:{PASSWORD}@{HOST}:{port}/{DATABASE}", "STRATUM_REDIS_URL": os.environ.get("STRATUM_RELIABILITY_REDIS_URL", "redis://localhost:6379/7"),
        "STRATUM_PUBLIC_URL": "https://stratum.test", "STRATUM_DATA_DIR": str(data / "data"), "STRATUM_BACKUP_DIR": str(data / "backups"), "STRATUM_MASTER_KEY": base64.b64encode(bytes(range(32))).decode(),
        "STRATUM_MALWARE_SCAN": "optional", "STRATUM_MIN_FREE_DISK_BYTES": "1000000", "STRATUM_OLLAMA_URL": "http://127.0.0.1:9", **env,
    })  # fmt: skip
    with psycopg.connect(host=HOST, port=port, user=USER, password=PASSWORD, dbname="postgres", autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{DATABASE}" WITH (FORCE)')
        c.execute(f'CREATE DATABASE "{DATABASE}"')
    from stratum.db import identify

    identify("api")  # The limits on requests apply to the API alone.
    config = Config()
    config.set_main_option("script_location", str(ROOT / "services/api/migrations"))
    command.upgrade(config, "head")


def sign_in(role: str = "owner") -> str:
    """A signed-in Windows app. Returns its token."""
    from stratum import models as m
    from stratum.context import token_hash
    from stratum.db import new_session

    token = uuid.uuid4().hex
    with new_session() as db:
        user = m.User(email=f"{uuid.uuid4().hex[:8]}@consultant.example", display_name="Rowan Ashdown", password_hash="x", role=role, mfa_enabled=True)
        db.add(user)
        db.flush()
        db.add(m.UserSession(user_id=user.id, token_hash=token_hash(token), csrf_token=uuid.uuid4().hex, kind="desktop", mfa_verified_at=m.now(), expires_at=m.now() + timedelta(hours=24)))
        db.commit()
    return token


def emit(count: int = 1, topic: str = "job") -> None:
    from stratum.db import new_session
    from stratum.events import emit as send

    with new_session() as db:
        for _ in range(count):
            send(db, topic, {"id": str(uuid.uuid4()), "status": "running"})
        db.commit()


@contextlib.contextmanager
def serve() -> Iterator[str]:
    """The app under uvicorn in a thread of this process. Gives its address."""
    import uvicorn
    from stratum.main import create_app

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="error", timeout_graceful_shutdown=2))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}/api/v1"
    finally:
        server.should_exit = True
        thread.join(10)


def in_use() -> int:
    from stratum.db import engine

    return engine().pool.checkedout()  # type: ignore[attr-defined]


def headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * p))] if ordered else 0.0


def activity() -> dict[str, Any]:
    """What PostgreSQL itself says about this database's connections. No query text is read."""
    import psycopg

    with psycopg.connect(host=HOST, user=USER, password=PASSWORD, dbname="postgres", autocommit=True) as c:
        rows = c.execute("SELECT coalesce(state, 'unknown'), count(*), coalesce(max(extract(epoch FROM now() - xact_start)), 0)::float, count(*) FILTER (WHERE wait_event_type = 'Lock') FROM pg_stat_activity WHERE datname = %s GROUP BY 1", (DATABASE,)).fetchall()
    return {state: {"connections": n, "longest_transaction_s": round(age, 2), "waiting_for_locks": locks} for state, n, age, locks in rows}
