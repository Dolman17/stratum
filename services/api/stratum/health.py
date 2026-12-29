"""What System health shows: the pools of every process, checks of each part, incidents and history.

Kept in Redis, which every process already uses, with a limit on age and number. PostgreSQL is not needed to write or read it. The
scheduler copies the hourly history and the incidents into the settings table once an hour, because Redis keeps nothing on disk.
Only fixed words and numbers are stored: never an error's own text, an address, a name or a value.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import redis
from sqlalchemy.orm import Session

from . import db as database
from . import models as m
from .config import get_settings
from .pool import monitor
from .ratelimit import client

log = logging.getLogger("stratum.health")
KEY = "stratum:health:"
SAMPLES_KEPT, HOURS_KEPT, INCIDENTS_KEPT = 86_400, 30 * 86_400, 90 * 86_400
MOST_INCIDENTS = 500
EXPECTED = ("api", "worker", "worker-gpu", "scheduler")
RANGES = {"15m": (900, 0), "1h": (3600, 60), "24h": (86_400, 300), "7d": (7 * 86_400, 3600)}
CHECK_EVERY = 30
SERIOUS = ("database", "api_live", "api_ready", "storage", "pool:api", "redis")
clock = time.time


class Memory:
    """What this process knows. It carries on while Redis is away."""

    def __init__(self) -> None:
        self.components: dict[str, dict[str, Any]] = {}
        self.unsent: dict[str, dict[str, Any]] = {}
        self.timeouts = monitor.timeouts


_memory = Memory()
_lock = threading.RLock()


def _load(value: Any) -> dict[str, Any]:
    return json.loads(value) if value else {}


# --- Components and incidents -----------------------------------------------------------------------------------
def observe(name: str, ok: bool | None, observed: str, *, ms: int | None = None, failures: int = 2, clean: int = 1) -> None:
    """Record one check. An incident starts after this many failures in a row, and ends after this many good checks. None: not known."""
    if ok is None:
        return
    now = clock()
    with _lock:
        c = _memory.components.get(name)
        if c is None:
            try:
                c = _load(client().hget(KEY + "components", name))
            except redis.RedisError:
                c = {}
            c = {"fails": 0, "clean": 0, "incident": None, "recovered_at": None, "last_outage_s": None, "last_ok_at": None, "last_failure_at": None, **c}
        c |= {"ok": ok, "checked_at": now, "ms": ms, "observed": "" if ok else observed}
        if ok:
            c["fails"], c["clean"], c["last_ok_at"] = 0, c["clean"] + 1, now
            if c["incident"] and c["clean"] >= clean:
                done = {**c["incident"], "ended_at": now, "duration_s": int(now - c["incident"]["started_at"])}
                c |= {"incident": None, "recovered_at": now, "last_outage_s": done["duration_s"]}
                _keep(done)
        else:
            if not c["fails"] and not c["incident"]:
                c["first_failure_at"] = now
            c["fails"], c["clean"], c["last_failure_at"] = c["fails"] + 1, 0, now
            if c["fails"] >= failures and not c["incident"]:
                severity = "serious" if name in SERIOUS or name.startswith("pool:") else "warning"
                c["incident"] = {"id": uuid.uuid4().hex, "ref": uuid.uuid4().hex[:12], "component": name, "severity": severity, "observed": observed, "started_at": c["first_failure_at"], "ended_at": None, "duration_s": None}
                _keep(c["incident"])
        _memory.components[name] = c
        try:
            client().hset(KEY + "components", name, json.dumps(c))
            _send()
        except redis.RedisError:
            pass


def _keep(incident: dict[str, Any]) -> None:
    ended = incident["ended_at"] is not None
    log.log(logging.INFO if ended else logging.ERROR, "recovered" if ended else "incident", extra={"service": database.SERVICE, "component": incident["component"], "state": incident["observed"], "duration_s": incident["duration_s"], "ref": incident["ref"]})
    _memory.unsent[incident["id"]] = incident
    while len(_memory.unsent) > 100:
        _memory.unsent.pop(next(iter(_memory.unsent)))


def _send() -> None:
    if _memory.unsent:
        client().hset(KEY + "incidents", mapping={k: json.dumps(v) for k, v in _memory.unsent.items()})
        _memory.unsent.clear()


def incidents(limit: int = 50) -> list[dict[str, Any]]:
    found = {k.decode(): _load(v) for k, v in client().hgetall(KEY + "incidents").items()}  # type: ignore[union-attr]
    return sorted({**found, **_memory.unsent}.values(), key=lambda x: -x["started_at"])[:limit]


def components() -> dict[str, dict[str, Any]]:
    return {k.decode(): _load(v) for k, v in client().hgetall(KEY + "components").items()}  # type: ignore[union-attr]


# --- Pools ------------------------------------------------------------------------------------------------------
def pool_state(used: int, capacity: int, timed_out: int) -> str:
    s = get_settings()
    percent = 100 * used / capacity if capacity else 0
    if timed_out or percent >= 100:
        return "exhausted"
    return "high" if percent >= s.pool_high_percent else "elevated" if percent >= s.pool_elevated_percent else "healthy"


def _own(peak: int, timed_out: int) -> dict[str, Any]:
    numbers = monitor.snapshot()
    used = max(peak, numbers["in_use"])
    return {**numbers, "service": database.SERVICE, "process": os.getpid(), "at": clock(), "recent_peak": used, "state": pool_state(used, numbers["capacity"], timed_out)}


def report() -> None:
    """This process's own numbers. Asks nothing of the pool."""
    from .ai import gpu

    with _lock:
        database.engine()  # Fixes the size. It opens no connection.
        peak = monitor.window()
        timed_out, _memory.timeouts = monitor.timeouts - _memory.timeouts, monitor.timeouts
        own, now = _own(peak, timed_out), clock()
        if own["state"] == "exhausted" or _memory.components.get(f"pool:{database.SERVICE}"):
            observe(f"pool:{database.SERVICE}", own["state"] != "exhausted", "Every database connection was in use", failures=1 if timed_out else 2, clean=2)  # A full pool that nobody had to give up on is only worth noting if it lasts.
        sample = {"t": now, "p": own["process"], "u": own["recent_peak"], "c": own["capacity"], "x": timed_out}
        name = KEY + "pool:" + database.SERVICE
        try:
            with client().pipeline(transaction=False) as p:
                p.hset(KEY + "processes", f"{database.SERVICE}:{socket.gethostname()}:{os.getpid()}", json.dumps(own))
                p.zadd(name, {json.dumps(sample): now})
                p.zremrangebyscore(name, "-inf", now - SAMPLES_KEPT)
                p.sadd(KEY + "services", database.SERVICE)
                if get_settings().gpu_enabled:
                    p.set(KEY + "gpu", json.dumps(gpu.status()), ex=3 * get_settings().monitor_interval_seconds)
                p.execute()
            _send()
        except redis.RedisError:
            pass


def card() -> tuple[bool, dict[str, Any] | None]:
    """Whether the graphics card is switched on, and its figures. Only the worker that uses the card can see it."""
    from .ai import gpu

    try:
        value = client().get(KEY + "gpu")
    except redis.RedisError:
        value = None
    if value is None:
        return get_settings().gpu_enabled, gpu.status()
    return True, json.loads(value)  # type: ignore[arg-type]


def pools() -> list[dict[str, Any]]:
    now, old = clock(), 3 * get_settings().monitor_interval_seconds
    found: list[dict[str, Any]] = []
    for key, value in client().hgetall(KEY + "processes").items():  # type: ignore[union-attr]
        p = _load(value)
        if now - p["at"] > 3600:
            client().hdel(KEY + "processes", key)
            continue
        p["stale"] = now - p["at"] > old
        found.append({**p, "state": "stale"} if p["stale"] else p)
    fresh = {p["service"] for p in found if not p["stale"]}
    # A worker replaces its processes now and then. The old one's last report matters only when nothing has taken its place.
    return sorted((p for p in found if not p["stale"] or p["service"] not in fresh), key=lambda p: (p["service"], p["process"]))


# --- History ----------------------------------------------------------------------------------------------------
def _services() -> list[str]:
    return sorted(x.decode() for x in client().smembers(KEY + "services"))  # type: ignore[union-attr]


def _samples(service: str, since: float) -> list[dict[str, Any]]:
    return [_load(x) for x in client().zrangebyscore(KEY + "pool:" + service, since, "+inf")]  # type: ignore[union-attr]


def _worst(samples: list[dict[str, Any]], step: int) -> dict[int, list[int]]:
    """For each step of time: the highest use of any process, and how many requests gave up waiting."""
    out: dict[int, list[int]] = {}
    for s in samples:
        percent = round(100 * s["u"] / s["c"]) if s["c"] else 0
        had = out.setdefault(int(s["t"] // step) * step, [0, 0])
        had[0], had[1] = max(had[0], percent), had[1] + s["x"]
    return out


def aggregate() -> None:
    since = (clock() // 3600 - 1) * 3600
    for service in _services():
        hours = _worst(_samples(service, since), 3600)
        if hours:
            client().hset(KEY + "hours:" + service, mapping={str(k): json.dumps(v) for k, v in hours.items()})


def _hours(service: str) -> dict[int, list[int]]:
    return {int(k): json.loads(v) for k, v in client().hgetall(KEY + "hours:" + service).items()}  # type: ignore[union-attr]


def history(range_: str) -> dict[str, Any]:
    """Missing time stays missing: no value is made up for it."""
    span, step = RANGES[range_]
    step = max(step, 2 * get_settings().monitor_interval_seconds)
    now = clock()
    first = int((now - span) // step + 1) * step
    out = {}
    for service in _services():
        values = _worst(_samples(service, first), step)
        if range_ == "7d":
            values = {**_hours(service), **values}
        out[service] = [{"at": t, "percent": values[t][0] if t in values else None, "timeouts": values[t][1] if t in values else 0} for t in range(first, int(now) + 1, step)]
    return {"range": range_, "step": step, "from": first, "to": now, "services": out}


def tidy() -> None:
    now = clock()
    for service in _services():
        old = [str(h) for h in _hours(service) if h < now - HOURS_KEPT]
        if old:
            client().hdel(KEY + "hours:" + service, *old)
    everything = incidents(limit=1_000_000)
    drop = [x["id"] for n, x in enumerate(everything) if n >= MOST_INCIDENTS or (x["ended_at"] or now) < now - INCIDENTS_KEPT]
    if drop:
        client().hdel(KEY + "incidents", *drop)


def save(db: Session) -> None:
    """A copy that outlives Redis. The caller commits."""
    from .services.ops import put_setting

    aggregate()
    restore(db)
    tidy()
    hours = {s: {str(k): v for k, v in _hours(s).items()} for s in _services()}
    put_setting(db, "health_history", {"hours": hours, "incidents": incidents(MOST_INCIDENTS), "saved_at": clock()})


def restore(db: Session) -> None:
    """Put back what Redis has lost, and leave what it has."""
    row = db.get(m.Setting, "health_history")
    if row is None:
        return
    with client().pipeline(transaction=False) as p:
        for service, hours in row.value.get("hours", {}).items():
            p.sadd(KEY + "services", service)
            for hour, value in hours.items():
                p.hsetnx(KEY + "hours:" + service, hour, json.dumps(value))
        for x in row.value.get("incidents", []):
            p.hsetnx(KEY + "incidents", x["id"], json.dumps(x))
        p.execute()


# --- Checks -----------------------------------------------------------------------------------------------------
def _clamav() -> bool | None:
    s = get_settings()
    if not s.clamav_host:
        return None
    try:
        with socket.create_connection((s.clamav_host, s.clamav_port), timeout=5) as sock:
            sock.sendall(b"zPING\0")
            return sock.recv(16).startswith(b"PONG")
    except OSError:
        return False


def _http(url: str) -> bool:
    try:
        return httpx.get(url, timeout=5, trust_env=False).is_success
    except httpx.HTTPError:
        return False


def _converter() -> bool | None:
    url = get_settings().converter_url
    return _http(f"{url}/health") if url else None


def _ollama() -> bool | None:
    from .ai import ollama

    try:
        return ollama.available()
    except Exception:  # Its address is kept in the database. Without that, nothing is known about Ollama.
        return None


def _storage() -> bool:
    s = get_settings()
    try:
        return os.access(s.data_dir, os.W_OK) and shutil.disk_usage(s.data_dir).free >= s.min_free_disk_bytes
    except OSError:
        return False


def _running(service: str) -> bool | None:
    try:
        return any(p["service"] == service and not p["stale"] for p in pools())
    except redis.RedisError:
        return None


def _look(name: str, check: Callable[[], bool | None], observed: str) -> None:
    started = time.monotonic()
    ok = check()
    observe(name, ok, observed, ms=int((time.monotonic() - started) * 1000))


def check_dependencies() -> None:
    """Run by the API, which is on every network that these parts are on."""
    from . import readiness

    _look("database", readiness.database, "PostgreSQL did not answer")
    _look("redis", readiness.queue, "Redis did not answer")
    _look("ollama", _ollama, "Ollama did not answer")
    _look("converter", _converter, "The file converter did not answer")
    _look("clamav", _clamav, "The malware scanner did not answer")
    _look("storage", _storage, "Evidence storage is full or cannot be written to")
    for service in ("worker", "worker-gpu", "scheduler"):
        _look(service.replace("-", "_"), lambda s=service: _running(s), "It stopped reporting")  # type: ignore[misc]


def check_api() -> None:
    """Run by the scheduler, so that an API that hangs is still noticed."""
    base = get_settings().api_health_url
    if base:
        _look("api_live", lambda: _http(f"{base}/live"), "The API did not answer")
        _look("api_ready", lambda: _http(f"{base}/ready"), "The API could not serve requests")


# --- Running ----------------------------------------------------------------------------------------------------
def every(seconds: float, work: Callable[[], None]) -> Callable[[], None]:
    due = time.monotonic() + min(seconds, CHECK_EVERY) / 2

    def maybe() -> None:
        nonlocal due
        if time.monotonic() >= due:
            due = time.monotonic() + seconds
            work()

    return maybe


def start(*extra: Callable[[], None], interval: float | None = None) -> Callable[[], None]:
    """Report from a thread of its own until the returned function is called."""
    stop = threading.Event()
    pause = interval or get_settings().monitor_interval_seconds

    def run() -> None:
        while True:
            for work in (report, *extra):
                try:
                    work()
                except Exception as exc:
                    log.warning("a health report failed", extra={"service": database.SERVICE, "error_type": type(exc).__name__})
            if stop.wait(pause):
                return

    threading.Thread(target=run, name="health", daemon=True).start()
    return stop.set


def keep_copy() -> None:
    with database.new_session() as db:
        save(db)
        db.commit()


# --- The page ---------------------------------------------------------------------------------------------------
NAMES = ("api_live", "api_ready", "database", "redis", "worker", "worker_gpu", "scheduler", "ollama", "converter", "clamav", "storage")


def page(range_: str = "1h") -> dict[str, Any]:
    s = get_settings()
    out: dict[str, Any] = {
        "available": True, "now": clock(), "interval": s.monitor_interval_seconds, "check_every": CHECK_EVERY, "expected": list(EXPECTED),
        "thresholds": {"elevated": s.pool_elevated_percent, "high": s.pool_high_percent},
    }  # fmt: skip
    own = {**_own(0, 0), "stale": False}
    try:
        found, known = pools(), components()
        fresh = {p["service"] for p in found}
        limit = 3 * max(CHECK_EVERY, s.monitor_interval_seconds)
        services = []
        for name in NAMES:
            c = known.get(name)
            state = "unknown" if c is None else "stale" if clock() - c["checked_at"] > limit else "ready" if c["ok"] else "unavailable"
            services.append({"name": name, "state": state, **{k: (c or {}).get(k) for k in ("checked_at", "last_ok_at", "last_failure_at", "recovered_at", "last_outage_s", "ms", "observed")}, "since": ((c or {}).get("incident") or {}).get("started_at")})
        return {**out, "pools": found, "missing": [x for x in EXPECTED if x not in fresh], "services": services, "incidents": incidents(), "history": history(range_)}
    except redis.RedisError:
        with _lock:
            waiting = sorted(_memory.unsent.values(), key=lambda x: -x["started_at"])
        return {**out, "available": False, "pools": [own], "missing": [], "services": [], "incidents": waiting, "history": {"range": range_, "step": 0, "from": out["now"], "to": out["now"], "services": {}}}
