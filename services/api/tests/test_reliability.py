"""Connection lifecycle, controlled failure and recovery, against real PostgreSQL. A small pool makes starvation repeatable."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import httpx
import pytest
from conftest import sign_in
from sqlalchemy import event, select, text
from stratum import db as database
from stratum import models as m
from stratum.config import get_settings
from stratum.events import emit
from stratum.pool import monitor


@pytest.fixture
def small_pool(monkeypatch, db):
    """Rebuild the engine with two connections and a short wait."""

    def build(size=2, overflow=0, wait=0.5):
        s = get_settings()
        for k, v in (("database_pool_size", size), ("database_max_overflow", overflow), ("database_pool_timeout_seconds", wait)):
            monkeypatch.setattr(s, k, v, raising=False)
        forget()
        return database.engine()

    def forget():
        monitor.recent_timeouts.clear()  # Left by an earlier test.
        database.engine().dispose()
        database.engine.cache_clear()
        database._factory.cache_clear()

    yield build
    monkeypatch.undo()
    forget()


@pytest.fixture
def checkouts():
    """Counts how many connections are out at once, and the most at any moment."""
    seen = {"now": 0, "peak": 0, "taken": 0, "returned": 0}
    lock = threading.Lock()

    def out(*_):
        with lock:
            seen["now"] += 1
            seen["taken"] += 1
            seen["peak"] = max(seen["peak"], seen["now"])

    def back(*_):
        with lock:
            seen["now"] -= 1
            seen["returned"] += 1

    pool = database.engine().pool
    event.listen(pool, "checkout", out)
    event.listen(pool, "checkin", back)
    yield seen
    event.remove(pool, "checkout", out)
    event.remove(pool, "checkin", back)


def events(db, *topics, **owner):
    for t in topics:
        emit(db, t, {"id": t}, **owner)
    db.commit()


# --- Polling -----------------------------------------------------------------------------------------------------
def test_a_poll_uses_one_connection(owner, db, checkouts):
    events(db, "job")
    owner.get("/events/poll?cursor=0")
    assert checkouts["peak"] == 1 and checkouts["now"] == 0


def test_more_polls_than_connections_all_succeed(owner, db, small_pool):
    events(db, "job")
    small_pool(size=2, wait=5)
    with ThreadPoolExecutor(12) as pool:
        assert all(r["cursor"] == 1 for r in pool.map(lambda _: owner.get("/events/poll?cursor=0"), range(24)))
    assert database.engine().pool.checkedout() == 0


def test_poll_keeps_its_contract_order_limit_and_cursor(owner, db):
    assert owner.get("/events/poll") == {"events": [], "cursor": 0}
    events(db, *(f"t{n}" for n in range(205)))
    first = owner.get("/events/poll?cursor=0")
    assert set(first) == {"events", "cursor"} and set(first["events"][0]) == {"id", "topic", "data"}
    assert [e["id"] for e in first["events"]] == list(range(1, 201)) and first["cursor"] == 200
    rest = owner.get("/events/poll?cursor=200")
    assert [e["topic"] for e in rest["events"]] == [f"t{n}" for n in range(200, 205)] and rest["cursor"] == 205
    assert owner.get("/events/poll?cursor=205") == {"events": [], "cursor": 205}


def test_poll_keeps_clients_and_matters_apart(owner, world, db, http):
    member = sign_in(db, http, "member")
    owner.post(f"/auth/users/{member.user.id}/access", {"client_id": world.a["id"], "matter_id": world.case_a["id"]})
    db.query(m.LiveEvent).delete()
    events(db, "general")
    events(db, "a", client_id=world.a["id"], matter_id=world.case_a["id"])
    events(db, "b", client_id=world.b["id"], matter_id=world.case_b["id"])
    assert [e["topic"] for e in member.get("/events/poll?cursor=0")["events"]] == ["a"]
    assert [e["topic"] for e in owner.get("/events/poll?cursor=0")["events"]] == ["general", "a", "b"]


@pytest.mark.parametrize("change", [{"revoked_at": 0}, {"expires_at": -1}, {"disabled": True}, {"mfa_verified_at": None}])
def test_poll_and_stream_refuse_an_ended_session(owner, db, change):
    s = db.query(m.UserSession).filter_by(user_id=owner.user.id).one()
    if "disabled" in change:
        db.query(m.User).filter_by(id=owner.user.id).update({"is_active": False})
    else:
        for k, v in change.items():
            setattr(s, k, m.now() + timedelta(minutes=v) if v is not None else None)
    db.commit()
    code = 403 if "mfa_verified_at" in change else 401
    owner.get("/events/poll?cursor=0", expect=code)
    if "disabled" not in change:
        owner.get("/events?once=true", expect=code)
    else:  # The stream checks the person each time it looks, and ends.
        assert "event: ended" in owner.get("/events?once=true").text


def test_a_stream_survives_a_moment_without_the_database(owner, db, monkeypatch):
    from sqlalchemy.exc import TimeoutError as PoolTimeout
    from stratum.routers import operations

    events(db, "job")
    real, tries = operations._poll, []

    def flaky(*a):
        tries.append(1)
        if len(tries) == 1:
            raise PoolTimeout("full")
        return real(*a)

    async def soon(_):
        return None

    monkeypatch.setattr(operations, "_poll", flaky)
    monkeypatch.setattr(operations.asyncio, "sleep", soon)
    text_ = owner.get("/events?once=true&cursor=0").text
    assert "waiting for the database" in text_ and "event: job" in text_


# --- Lifecycle ---------------------------------------------------------------------------------------------------
def test_saved_connection_details_do_not_need_a_second_connection(owner, checkouts):
    for path in ("/ai/providers", "/integrations", "/ops/status"):
        owner.get(path)
        assert checkouts["peak"] == 1, path
    assert checkouts["now"] == 0


def test_no_connection_is_held_while_waiting_for_ollama(owner, world, ollama, checkouts, monkeypatch):
    waiting = []
    real = httpx.Client.send

    def send(self, request, **kw):
        if request.url.port and request.url.host == "127.0.0.1":
            waiting.append((request.url.path, checkouts["now"]))
        return real(self, request, **kw)

    monkeypatch.setattr(httpx.Client, "send", send)
    owner.get("/ai/providers")
    owner.get("/ai/models/installed")
    owner.get("/ops/status")
    owner.get(f"/sources/search?client_id={world.a['id']}&q=unsigned")
    assert len(waiting) > 4 and {n for _, n in waiting} == {0}, waiting


def test_waiting_outside_never_commits_unfinished_work(owner, db):
    with database.new_session() as s, database.bound(s):
        s.add(m.Setting(key="half", value={}))
        s.flush()
        database.outside()
        assert s.in_transaction()
        s.rollback()
    assert db.get(m.Setting, "half") is None
    with database.new_session() as s, database.bound(s):
        s.scalar(text("SELECT pg_advisory_xact_lock(1)"))  # A lock is unfinished work too.
        database.outside()
        assert s.in_transaction()
        s.rollback()
        s.scalar(select(m.User.id).limit(1).with_for_update())
        database.outside()
        assert s.in_transaction()
        s.rollback()
        s.scalar(select(m.User.id).limit(1))
        database.outside()
        assert not s.in_transaction()


def test_every_way_of_locking_a_record_keeps_it_locked(owner):
    """A lock that ended early would let two people change the same record at once."""
    ways = {
        "get": lambda s: s.get(m.User, owner.user.id, with_for_update=True),
        "refresh": lambda s: (s.commit(), s.refresh(s.get(m.User, owner.user.id), with_for_update=True)),
        "query": lambda s: s.query(m.User).filter_by(id=owner.user.id).with_for_update().one(),
        "update": lambda s: s.execute(m.User.__table__.update().values(display_name="Rowan")),
        "text": lambda s: s.execute(text("SELECT 1 FROM users FOR UPDATE")),
        "connection": lambda s: s.connection().execute(text("SELECT 1 FROM users FOR UPDATE")),
    }
    for name, lock in ways.items():
        with database.new_session() as s, database.bound(s):
            lock(s)
            database.outside()
            assert s.in_transaction(), name
            s.rollback()


def test_connections_return_after_errors(owner, checkouts, monkeypatch):
    from stratum.routers import work

    owner.get("/matters/00000000-0000-0000-0000-000000000000", expect=404)
    monkeypatch.setattr(work.reports, "my_day", lambda ctx, *a: ctx.db.execute(text("SELECT 1/0")))
    owner.get("/my-day", expect=422)
    monkeypatch.setattr(work.reports, "my_day", lambda *a: 1 / 0)
    owner.get("/my-day", expect=500)
    assert checkouts["now"] == 0 and checkouts["taken"] == checkouts["returned"] > 0
    monkeypatch.undo()
    owner.get("/my-day")


def test_failed_change_is_rolled_back(owner, db, monkeypatch):
    from stratum.routers import work

    def half(ctx, *a):
        ctx.db.add(m.Setting(key="half", value={}))
        ctx.db.flush()
        raise RuntimeError

    monkeypatch.setattr(work.reports, "my_day", half)
    owner.get("/my-day", expect=500)
    assert db.get(m.Setting, "half") is None


# --- Controlled failure ------------------------------------------------------------------------------------------
def test_a_full_pool_gives_a_clear_temporary_error(owner, small_pool):
    e = small_pool(size=1, wait=0.2)
    with e.connect():
        reply = owner.get("/matters", expect=503)
        assert reply["code"] == "busy" and reply["request_id"] and "QueuePool" not in str(reply)
        raw = owner.http.get("/api/v1/matters", headers={"Cookie": f"stratum_session={owner.token}"})
        assert 1 <= int(raw.headers["retry-after"]) <= 30
    owner.get("/matters")


def test_a_pool_that_is_full_for_an_instant_is_still_ready(http, small_pool):
    e = small_pool(size=1, wait=0.1)
    with e.connect():
        assert http.get("/api/v1/health/ready").status_code == 200
        with pytest.raises(Exception, match="QueuePool"):
            e.connect()
        assert http.get("/api/v1/health/ready").status_code == 503  # Somebody gave up waiting.


def test_health_answers_while_the_pool_is_full(http, small_pool):
    e = small_pool(size=1, wait=30)
    with e.connect() as c:
        c.execute(text("SELECT 1"))
        time.sleep(2.1)
        with ThreadPoolExecutor(50) as pool:
            stuck = [pool.submit(http.get, "/api/v1/health/ready") for _ in range(45)]
            at = time.monotonic()
            assert http.get("/api/v1/health/live").status_code == 200
            body = http.get("/api/v1/health/ready")
            assert time.monotonic() - at < 4
            assert body.status_code == 503 and body.json()["checks"]["database"] is True and body.json()["checks"]["connections"] is False
            assert all(x.result().status_code == 503 for x in stuck)
    assert http.get("/api/v1/health/ready").json()["status"] == "ok"


def test_database_down_is_a_temporary_error_and_recovers(owner, small_pool, monkeypatch):
    owner.get("/matters")
    s = get_settings()
    real = s.database_url
    monkeypatch.setattr(s, "database_url", "postgresql+psycopg://stratum:devonly@127.0.0.1:9/none")
    small_pool()
    reply = owner.get("/matters", expect=503)
    assert reply["code"] == "unavailable" and "127.0.0.1" not in str(reply)
    assert owner.http.get("/api/v1/health/live").status_code == 200
    assert owner.http.get("/api/v1/health/ready").json()["checks"]["database"] is False
    monkeypatch.setattr(s, "database_url", real)
    small_pool()
    owner.get("/matters")


def test_connections_cut_by_the_server_are_replaced(owner, db):
    """What a restart of PostgreSQL does to connections that the pool still holds."""
    owner.get("/matters")
    db.rollback()
    db.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()"))
    db.commit()
    for _ in range(5):
        owner.get("/matters")


def test_a_write_is_not_repeated_after_the_pool_was_full(owner, world, small_pool, db):
    body, key = {"client_id": world.a["id"], "title": "Once"}, {"headers": {"Idempotency-Key": "abcdefgh-1"}}
    e = small_pool(size=1, wait=0.2)
    with e.connect():
        owner.post("/tasks", body, expect=503, **key)
    first = owner.post("/tasks", body, **key)
    assert owner.post("/tasks", body, **key)["id"] == first["id"]
    assert db.query(m.Task).filter_by(title="Once").count() == 1


def test_saved_reply_failure_does_not_hide_a_finished_change(owner, world, monkeypatch, db):
    """The change is stored before its reply is kept for repeats. Losing the second must not report the first as failed."""
    from sqlalchemy.exc import TimeoutError as PoolTimeout
    from stratum import main

    def full(*_):
        raise PoolTimeout("full")

    monkeypatch.setattr(main, "finish_idempotent", full)
    key = {"headers": {"Idempotency-Key": "abcdefgh-2"}}
    owner.post("/tasks", {"client_id": world.a["id"], "title": "Kept"}, **key)
    monkeypatch.undo()
    owner.post("/tasks", {"client_id": world.a["id"], "title": "Kept"}, expect=409, **key)
    assert db.query(m.Task).filter_by(title="Kept").count() == 1


def test_sql_values_never_reach_an_error_text(db):
    with pytest.raises(Exception) as failed:
        db.execute(text("SELECT * FROM no_such_table WHERE name = :n"), {"n": "Priya Nandakumar"})
    assert "Priya" not in str(failed.value)
