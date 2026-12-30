"""Tests run against real PostgreSQL and Redis. Provider replies are replayed fixtures and are labelled as such."""

from __future__ import annotations

import base64
import json
import os
import tempfile
import threading
import uuid
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.engine import make_url

BASE = os.environ.get("STRATUM_TEST_DATABASE_URL", "postgresql+psycopg://stratum:devonly@localhost/stratum_test")
_WORKER = os.environ.get("PYTEST_XDIST_WORKER", "")
if _WORKER:  # Each parallel worker has its own database and Redis index.
    BASE = make_url(BASE).set(database=f"{make_url(BASE).database}_{_WORKER}").render_as_string(hide_password=False)
_REDIS = os.environ.get("STRATUM_TEST_REDIS_URL", "redis://localhost:6379") + f"/{9 if not _WORKER else 10 + int(_WORKER[2:]) % 6}"
DATA = Path(tempfile.mkdtemp(prefix="stratum-test-"))
os.environ.update(
    STRATUM_ENVIRONMENT="test", STRATUM_DATABASE_URL=BASE, STRATUM_REDIS_URL=_REDIS, STRATUM_PUBLIC_URL="https://stratum.test",
    STRATUM_DATA_DIR=str(DATA / "data"), STRATUM_BACKUP_DIR=str(DATA / "backups"), STRATUM_MASTER_KEY=base64.b64encode(bytes(range(32))).decode(), STRATUM_MALWARE_SCAN="optional",
    STRATUM_MIN_FREE_DISK_BYTES="1000000", STRATUM_OLLAMA_URL="http://127.0.0.1:9", STRATUM_GOOGLE_CLIENT_ID="gid", STRATUM_GOOGLE_CLIENT_SECRET="gsecret", STRATUM_DROPBOX_CLIENT_ID="did",
    STRATUM_DROPBOX_CLIENT_SECRET="dsecret", STRATUM_MICROSOFT_CLIENT_ID="mid", STRATUM_MICROSOFT_CLIENT_SECRET="msecret",
)  # fmt: skip
ROOT = Path(__file__).parents[3]
KEEP = {"alembic_version"}


def pytest_sessionstart(session: Any) -> None:
    if hasattr(session.config, "workerinput") is False and session.config.getoption("numprocesses", None):
        return  # The controller only hands out tests.
    import psycopg
    from alembic import command
    from alembic.config import Config

    url = make_url(BASE)
    with psycopg.connect(host=url.host, user=url.username, password=url.password, dbname="postgres", autocommit=True) as c:
        if not c.execute("SELECT 1 FROM pg_database WHERE datname=%s", (url.database,)).fetchone():
            c.execute(f'CREATE DATABASE "{url.database}"')
    with psycopg.connect(host=url.host, user=url.username, password=url.password, dbname=url.database, autocommit=True) as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    config = Config()
    config.set_main_option("script_location", str(ROOT / "services/api/migrations"))
    command.upgrade(config, "head")


@pytest.fixture(autouse=True)
def clean():
    from sqlalchemy import text
    from stratum import models as m
    from stratum.db import engine
    from stratum.ratelimit import client

    yield
    tables = ", ".join(f'"{t}"' for t in m.Base.metadata.tables if t not in KEEP)
    with engine().begin() as c:
        c.execute(text("SET LOCAL lock_timeout = '10s'"))
        c.execute(text("SET LOCAL session_replication_role = 'replica'"))  # The audit trail refuses TRUNCATE otherwise.
        c.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    client().flushdb()


@pytest.fixture
def db():
    from stratum.db import new_session

    with new_session() as s:
        yield s


class Api:
    """A signed-in browser session."""

    def __init__(self, http: Any, token: str, csrf: str, user: Any):
        self.http, self.csrf, self.user, self.token = http, csrf, user, token

    def call(self, method: str, path: str, version: int | None = None, expect: int | None = None, **kw: Any) -> Any:
        headers = {"X-CSRF-Token": self.csrf, "Cookie": f"stratum_session={self.token}", **kw.pop("headers", {})}
        if version is not None:
            headers["If-Match"] = str(version)
        reply = self.http.request(method, f"/api/v1{path}", headers=headers, **kw)
        if expect is None:
            assert reply.is_success, f"{method} {path}: {reply.status_code} {reply.text[:600]}"
        else:
            assert reply.status_code == expect, f"{method} {path}: {reply.status_code} {reply.text[:600]}"
        return reply.json() if reply.content and "json" in reply.headers.get("content-type", "") else reply

    def get(self, path: str, **kw: Any) -> Any:
        return self.call("GET", path, **kw)

    def post(self, path: str, json: Any = None, **kw: Any) -> Any:
        return self.call("POST", path, json=json if json is not None or "files" in kw or "data" in kw else {}, **kw)

    def patch(self, path: str, json: Any, version: int, **kw: Any) -> Any:
        return self.call("PATCH", path, version=version, json=json, **kw)

    def upload(self, name: str, data: bytes, **form: Any) -> Any:
        return self.call("POST", "/sources", files={"file": (name, data)}, data={k: str(v) for k, v in form.items()})

    def approve(self, approval: dict[str, Any]) -> Any:
        return self.post(f"/approvals/{approval['id']}/decide", {"approve": True, "payload_hash": approval["payload_hash"]})


@pytest.fixture
def http():
    from fastapi.testclient import TestClient
    from stratum.main import create_app

    return TestClient(create_app(), base_url="https://stratum.test", raise_server_exceptions=False)


def sign_in(db: Any, http: Any, role: str = "owner", email: str | None = None) -> Api:
    from stratum import models as m
    from stratum.context import token_hash

    user = m.User(email=email or f"{uuid.uuid4().hex[:8]}@consultant.example", display_name="Rowan Ashdown" if role == "owner" else "Ivy Castellan", password_hash="x", role=role, mfa_enabled=True)
    db.add(user)
    db.flush()
    token, csrf = uuid.uuid4().hex, uuid.uuid4().hex
    db.add(m.UserSession(user_id=user.id, token_hash=token_hash(token), csrf_token=csrf, mfa_verified_at=m.now(), expires_at=m.now() + timedelta(hours=1)))
    db.commit()
    return Api(http, token, csrf, user)


@pytest.fixture
def owner(db, http) -> Api:
    return sign_in(db, http)


@pytest.fixture
def world(owner):
    """Two synthetic clients, each with one case."""

    class World:
        api = owner

        def __init__(self) -> None:
            self.a = owner.post("/clients", {"name": "Alder Mill Ltd", "status": "active", "synthetic": True, "email_domains": ["aldermill.example"]})
            self.b = owner.post("/clients", {"name": "Birch Lane Care", "status": "active", "synthetic": True, "email_domains": ["birchlane.example"]})
            self.case_a = owner.post("/matters", {"client_id": self.a["id"], "type": "er_case", "subtype": "disciplinary", "title": "Stock handling"})
            self.case_b = owner.post("/matters", {"client_id": self.b["id"], "type": "er_case", "subtype": "grievance", "title": "Rota complaint"})

    return World()


@pytest.fixture
def work(db):
    """Run queued jobs now."""
    from stratum import models as m
    from stratum.jobs import drain, load_handlers

    load_handlers()

    def run(queue: str | None = None, due: bool = False) -> int:
        db.rollback()
        db.expire_all()
        if due:
            db.query(m.Job).filter(m.Job.status == "queued").update({"run_after": m.now() - timedelta(seconds=1)})
            db.commit()
        return drain(db, queue, 200)

    return run


@pytest.fixture
def replay():
    """Replay provider replies: a function from request to response."""
    import httpx
    from stratum.integrations.base import use_fixture_transport

    def use(fn: Any) -> None:
        use_fixture_transport(httpx.MockTransport(fn))

    yield use
    use_fixture_transport(None)


@pytest.fixture
def account(db):
    from stratum import models as m
    from stratum.crypto import encrypt_json

    def make(provider: str = "google", **capabilities: bool) -> Any:
        every = {"google": ("mail_read", "mail_send", "calendar_read"), "dropbox": ("files_read", "files_write"), "microsoft": ("meetings_read", "transcripts_read")}[provider]
        row = m.IntegrationAccount(provider=provider, external_account="rowan@consultant.example", token=encrypt_json({"access_token": "AT", "refresh_token": "RT"}),
                                   token_expires_at=m.now() + timedelta(hours=1), scopes=[], capabilities={k: capabilities.get(k, True) for k in every})  # fmt: skip
        db.add(row)
        db.commit()
        return row

    return make


class FakeOllama:
    """A local HTTP server that speaks enough of Ollama's API to test our side of it. It is not a model."""

    def __init__(self) -> None:
        self.replies: list[Any] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.models = ["qwen2.5:7b", "bge-m3"]
        self.loaded: list[str] = []
        self.pull: list[dict[str, Any]] = []
        self.respond: Any = None  # A function from the request to the answer, for work whose number of questions is not known.
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None: ...

            def _send(self, code: int, body: Any) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                rows = [{"name": n, "model": n, "size": 1} for n in (outer.models if self.path == "/api/tags" else outer.loaded)]
                self._send(200, {"models": rows, "version": "test"})

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.calls.append((self.path, body))
                if self.path == "/api/embed":
                    return self._send(200, {"embeddings": [[float((hash(w) % 7) + 1)] + [0.1] * 1023 for w in body["input"]]})
                if self.path == "/api/chat":
                    reply = outer.replies.pop(0) if outer.replies else outer.respond(body) if outer.respond else answer()
                    if isinstance(reply, tuple):
                        return self._send(*reply)
                    text = reply if isinstance(reply, str) else json.dumps(reply)
                    return self._send(200, {"message": {"content": text}, "prompt_eval_count": 10, "eval_count": 5, "done_reason": "stop"})
                if self.path == "/api/pull":
                    if outer.pull and outer.pull[-1].get("status") == "success":
                        outer.models.append(body["model"])
                    data = b"".join(json.dumps(x).encode() + b"\n" for x in outer.pull)
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return None
                self._send(200, {})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    @property
    def chats(self) -> list[dict[str, Any]]:
        return [b for p, b in self.calls if p == "/api/chat"]


def answer(**kw: Any) -> dict[str, Any]:
    return {"summary": "", "claims": [], "draft": "", "items": [], "conflicts": [], "gaps": [], **kw}


@pytest.fixture
def ollama(db, monkeypatch):
    from stratum import models as m
    from stratum.ai import registry
    from stratum.config import get_settings

    fake = FakeOllama()
    monkeypatch.setattr(get_settings(), "ollama_url", fake.url)
    registry.seed(db)
    db.flush()
    row = db.query(m.AiModel).filter_by(name="qwen2.5:7b").one()
    row.licence_accepted = row.enabled = True
    db.commit()
    yield fake
    fake.server.shutdown()
