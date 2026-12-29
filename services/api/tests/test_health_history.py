"""What System health shows: real counts from the pool, component checks, incidents and history, all bounded."""

import json
import time

import pytest
import redis
from conftest import sign_in
from sqlalchemy.exc import TimeoutError as PoolTimeout
from stratum import db as database
from stratum import health
from stratum import models as m
from stratum.pool import monitor
from stratum.ratelimit import client


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    client().flushdb()
    monkeypatch.setattr(health, "_memory", health.Memory())


def at(monkeypatch, seconds):
    monkeypatch.setattr(health, "clock", lambda: seconds)


# --- Counts ------------------------------------------------------------------------------------------------------
def test_counts_follow_real_checkouts(db):
    db.rollback()
    before = monitor.snapshot()
    with database.engine().connect(), database.engine().connect():
        now = monitor.snapshot()
        assert now["in_use"] == before["in_use"] + 2 and now["checkouts"] == before["checkouts"] + 2
        assert now["remaining"] == now["capacity"] - now["in_use"] and now["longest_active_ms"] >= 0
        assert monitor.window() >= 2
    after = monitor.snapshot()
    assert after["in_use"] == before["in_use"] and after["checkins"] == before["checkins"] + 2 and after["peak"] >= 2


def test_counts_do_not_need_a_connection(db, monkeypatch):
    monkeypatch.setattr(database.engine().pool, "_do_get", lambda: (_ for _ in ()).throw(AssertionError("asked for a connection")))
    assert monitor.snapshot()["capacity"] == 16


def test_a_connection_that_breaks_is_not_counted_twice(db):
    db.rollback()
    before = monitor.snapshot()
    with database.engine().connect() as c:
        c.invalidate()
    after = monitor.snapshot()
    assert after["in_use"] == before["in_use"] and after["invalidated"] == before["invalidated"] + 1


# --- States and incidents ----------------------------------------------------------------------------------------
@pytest.mark.parametrize(("used", "timed_out", "state"), [(0, 0, "healthy"), (9, 0, "healthy"), (10, 0, "elevated"), (14, 0, "high"), (16, 0, "exhausted"), (3, 2, "exhausted")])
def test_pool_states_follow_the_thresholds(used, timed_out, state):
    assert health.pool_state(used, 16, timed_out) == state


def test_one_failed_check_is_not_an_incident_but_two_are(monkeypatch):
    at(monkeypatch, 1000)
    health.observe("ollama", True, "")
    at(monkeypatch, 1030)
    health.observe("ollama", False, "No answer")
    assert health.incidents() == []
    at(monkeypatch, 1060)
    health.observe("ollama", False, "No answer")
    (one,) = health.incidents()
    assert one["component"] == "ollama" and one["started_at"] == 1030 and one["ended_at"] is None and one["observed"] == "No answer" and one["ref"]
    at(monkeypatch, 1150)
    health.observe("ollama", True, "")
    (one,) = health.incidents()
    assert one["ended_at"] == 1150 and one["duration_s"] == 120
    state = health.components()["ollama"]
    assert state["ok"] and state["last_failure_at"] == 1060 and state["recovered_at"] == 1150 and state["last_outage_s"] == 120


def test_an_open_incident_survives_a_restart_of_the_process(monkeypatch):
    for t in (1000, 1030):
        at(monkeypatch, t)
        health.observe("redis", False, "x")
    monkeypatch.setattr(health, "_memory", health.Memory())
    at(monkeypatch, 1060)
    health.observe("redis", True, "")
    (one,) = health.incidents()
    assert one["started_at"] == 1000 and one["ended_at"] == 1060


def test_incidents_wait_in_memory_while_redis_is_down(monkeypatch):
    working = health.client
    monkeypatch.setattr(health, "client", lambda: redis.Redis(host="127.0.0.1", port=9, socket_connect_timeout=0.2))
    for t in (1000, 1030, 1060):
        at(monkeypatch, t)
        health.observe("redis", False, "No answer")
        health.report()
    monkeypatch.setattr(health, "client", working)
    at(monkeypatch, 1090)
    health.observe("redis", True, "")
    (one,) = health.incidents()
    assert one["started_at"] == 1000 and one["ended_at"] == 1090


def test_exhaustion_is_recorded_once_with_its_recovery(monkeypatch, db):
    t0 = time.time()
    at(monkeypatch, t0)
    monitor.window()
    monitor.timed_out(5)
    health.report()
    at(monkeypatch, t0 + 15)
    monitor.timed_out(5)
    health.report()
    (one,) = health.incidents()
    assert one["component"].startswith("pool:") and one["severity"] == "serious" and one["ended_at"] is None
    for n in (30, 45):
        at(monkeypatch, t0 + n)
        monitor.window()
        health.report()
    (one,) = health.incidents()
    assert one["ended_at"]


def test_a_brief_burst_that_everyone_got_through_is_not_an_incident(monkeypatch, db):
    db.rollback()
    held = [database.engine().connect() for _ in range(16)]
    for c in held:
        c.close()
    health.report()
    assert health.incidents() == [] and health.pools()[0]["state"] == "exhausted"
    health.report()
    assert health.incidents() == [] and health.pools()[0]["state"] == "healthy"


def test_old_and_excess_records_are_dropped(monkeypatch):
    now = 200 * 86400.0
    at(monkeypatch, now - 91 * 86400)
    for _ in range(2):
        health.observe("clamav", False, "x")
    health.observe("clamav", True, "")
    at(monkeypatch, now - 86400 - 60)
    health.report()
    at(monkeypatch, now)
    health.report()
    health.tidy()
    assert health.incidents() == []
    assert client().zcard(f"stratum:health:pool:{database.SERVICE}") == 1
    for n in range(health.MOST_INCIDENTS + 20):
        at(monkeypatch, now + n * 10)
        for ok in (False, False, True):
            health.observe("clamav", ok, "x")
    health.tidy()
    assert len(health.incidents(limit=10_000)) == health.MOST_INCIDENTS


# --- History -----------------------------------------------------------------------------------------------------
def test_history_shows_gaps_rather_than_zero(monkeypatch):
    now = 1_000_000 * 60.0
    for back in (840, 825, 30, 15):
        at(monkeypatch, now - back)
        health.report()
    at(monkeypatch, now)
    h = health.history("15m")
    values = [p["percent"] for p in h["services"][database.SERVICE]]
    assert None in values and len([v for v in values if v is not None]) in (2, 3, 4) and h["step"] == 30


def test_hourly_totals_outlive_the_samples_and_a_restart_of_redis(monkeypatch, db):
    now = 500_000 * 3600.0
    for back in (7000, 3600 * 3):
        at(monkeypatch, now - back)
        health.report()
        health.aggregate()
    at(monkeypatch, now)
    health.save(db)
    db.commit()
    client().flushdb()
    assert all(p["percent"] is None for p in health.history("7d")["services"].get(database.SERVICE, []))
    health.restore(db)
    assert sum(p["percent"] is not None for p in health.history("7d")["services"][database.SERVICE]) == 2
    assert "Priya" not in json.dumps(db.get(m.Setting, "health_history").value)


# --- The graphics card -------------------------------------------------------------------------------------------
def test_the_card_that_the_worker_sees_is_shown(owner, monkeypatch):
    """Only the worker has the card. The API cannot see it."""
    from stratum.ai import gpu
    from stratum.config import get_settings

    client().flushdb()
    monkeypatch.setattr(gpu, "status", lambda: None)
    assert (owner.get("/ops/status")["gpu_enabled"], owner.get("/ops/status")["gpu"]) == (False, None)
    card = {"name": "NVIDIA GeForce GTX 1650", "memory_total_mib": 4096, "memory_used_mib": 1, "utilisation_percent": 0, "temperature_c": 34, "driver": "580.196.07", "compute_capability": 7.5}
    with monkeypatch.context() as worker:
        worker.setattr(get_settings(), "gpu_enabled", True)
        worker.setattr(gpu, "status", lambda: card)
        health.report()
    seen = owner.get("/ops/status")
    assert seen["gpu"] == card and seen["gpu_enabled"] is True
    with monkeypatch.context() as worker:
        worker.setattr(get_settings(), "gpu_enabled", True)
        health.report()  # Switched on, but the worker finds no card.
    assert (owner.get("/ops/status")["gpu_enabled"], owner.get("/ops/status")["gpu"]) == (True, None)


# --- The page ----------------------------------------------------------------------------------------------------
def test_status_keeps_its_fields_and_adds_health(owner):
    health.report()
    body = owner.get("/ops/status")
    assert {"database", "redis", "ollama", "scanner", "queues", "disk", "gpu", "scheduler_seen_at", "load"} <= set(body)
    h = body["health"]
    assert {"pools", "missing", "services", "incidents", "history", "thresholds", "interval", "available"} <= set(h)
    (pool,) = [p for p in h["pools"] if p["service"] == database.SERVICE]
    assert pool["capacity"] == 16 and pool["state"] == "healthy" and not pool["stale"]
    assert owner.get("/ops/status?range=7d")["health"]["history"]["range"] == "7d"
    owner.get("/ops/status?range=year", expect=422)


def test_only_the_owner_sees_it(db, http):
    for role in ("member", "readonly"):
        sign_in(db, http, role).get("/ops/status", expect=403)
    assert http.get("/api/v1/ops/status").status_code == 401


def test_an_old_report_is_marked_stale(monkeypatch):
    now = time.time()
    at(monkeypatch, now - 300)
    health.report()
    at(monkeypatch, now)
    (p,) = health.pools()
    assert p["stale"] and p["state"] == "stale"


def test_status_still_answers_when_redis_is_down(owner, monkeypatch):
    monkeypatch.setattr(health, "client", lambda: redis.Redis(host="127.0.0.1", port=9, socket_connect_timeout=0.2))
    h = owner.get("/ops/status")["health"]
    assert h["available"] is False and h["pools"][0]["capacity"] == 16


def test_health_text_never_carries_private_detail(owner, monkeypatch, db):
    """Only fixed words reach the store: never an error's own text, an address or a value."""
    monkeypatch.setattr(health.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(health.httpx.ConnectError("http://user:secret@host/Priya")))
    for _ in range(2):
        health.check_dependencies()
    with pytest.raises(PoolTimeout):
        raise PoolTimeout("x")
    everything = json.dumps(health.incidents()) + json.dumps(health.components())
    assert "secret" not in everything and "Priya" not in everything and "http" not in everything


def test_the_command_line_shows_health_without_the_database(monkeypatch, capsys):
    from stratum import cli

    health.report()
    monkeypatch.setattr(database, "new_session", lambda: (_ for _ in ()).throw(AssertionError("used the database")))
    cli.show_health(None)
    out = capsys.readouterr().out
    assert "0 of 16" in out or "1 of 16" in out


def test_reporting_failure_never_stops_the_reporter(monkeypatch):
    calls = []
    monkeypatch.setattr(health, "report", lambda: calls.append(1) or 1 / 0)
    stop = health.start(interval=0.02)
    time.sleep(0.2)
    stop()
    assert len(calls) > 2
