"""Steady mixed use for a chosen time: many Windows apps asking, browsers listening, pages read, changes saved, clients that vanish.

    PYTHONPATH=tests/reliability .venv/bin/python tests/reliability/endurance.py --seconds 60

Prints what happened and exits with an error if anything failed, a connection was left in use, or memory kept growing.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import threading
import time
import uuid
from collections import Counter, defaultdict

import harness
import httpx


def memory_mib() -> float:
    with open("/proc/self/statm") as fh:
        return int(fh.read().split()[1]) * 4096 / 1048576


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--seconds", type=int, default=60)
    p.add_argument("--desktops", type=int, default=12)
    p.add_argument("--browsers", type=int, default=6)
    p.add_argument("--pages", type=int, default=6)
    a = p.parse_args()
    harness.prepare()
    token = harness.sign_in()
    from stratum.db import engine
    from stratum.pool import monitor

    stop, lock = threading.Event(), threading.Lock()
    statuses: dict[str, Counter] = defaultdict(Counter)
    times: dict[str, list[float]] = defaultdict(list)
    memory: list[tuple[float, float]] = []
    streams, made = [0], [0]

    with harness.serve() as url:

        def call(c: httpx.Client, name: str, method: str, path: str, **kw) -> httpx.Response | None:
            at = time.monotonic()
            try:
                r = c.request(method, f"{url}{path}", **kw)
                code: object = r.status_code
            except httpx.HTTPError as exc:
                r, code = None, type(exc).__name__
            with lock:
                statuses[name][str(code)] += 1
                if len(times[name]) < 200_000:
                    times[name].append(time.monotonic() - at)
            return r

        def desktop() -> None:
            cursor = None
            with httpx.Client(timeout=20, headers=harness.headers(token)) as c:
                while not stop.wait(random.uniform(0.2, 0.8)):  # Ten times as often as the app, to see more in less time.
                    r = call(c, "poll", "GET", "/events/poll", params={} if cursor is None else {"cursor": cursor})
                    if r is not None and r.status_code == 200:
                        cursor = r.json()["cursor"]

        def browser() -> None:
            while not stop.is_set():
                until = time.monotonic() + random.uniform(3, 15)  # Then the page is closed or reloaded.
                try:
                    with httpx.Client(timeout=20, headers=harness.headers(token)) as c, c.stream("GET", f"{url}/events") as r:
                        streams[0] += 1
                        statuses["stream"][str(r.status_code)] += 1
                        for _ in r.iter_raw():
                            if stop.is_set() or time.monotonic() > until:
                                break
                except httpx.HTTPError as exc:
                    statuses["stream"][type(exc).__name__] += 1

        def page() -> None:
            with httpx.Client(timeout=30, headers=harness.headers(token)) as c:
                while not stop.wait(random.uniform(0.05, 0.4)):
                    path = random.choice(["/my-day", "/clients", "/matters", "/notifications", "/ai/providers", "/integrations", "/ops/status", "/ops/jobs"])
                    call(c, path, "GET", path)
                    if random.random() < 0.1:
                        r = call(c, "save", "POST", "/clients", json={"name": f"Synthetic {uuid.uuid4().hex[:8]}", "status": "active", "synthetic": True}, headers={"Idempotency-Key": uuid.uuid4().hex})
                        made[0] += r is not None and r.status_code == 201
                    if random.random() < 0.05:  # Someone who leaves before the answer arrives.
                        try:
                            httpx.get(f"{url}/my-day", headers=harness.headers(token), timeout=0.01)
                        except httpx.HTTPError:
                            pass

        def health() -> None:
            with httpx.Client(timeout=4) as c:
                while not stop.wait(2):
                    call(c, "live", "GET", "/health/live")
                    call(c, "ready", "GET", "/health/ready")
                    memory.append((time.monotonic(), memory_mib()))

        def producer() -> None:
            while not stop.wait(1):
                harness.emit(3)

        workers = [desktop] * a.desktops + [browser] * a.browsers + [page] * a.pages + [health, producer]
        threads = [threading.Thread(target=w, daemon=True) for w in workers]
        started = time.monotonic()
        for t in threads:
            t.start()
        while time.monotonic() - started < a.seconds:
            time.sleep(min(60, a.seconds))
            print(json.dumps({"after_s": int(time.monotonic() - started), "requests": sum(sum(c.values()) for c in statuses.values()), "memory_mib": round(memory_mib()), "in_use": harness.in_use()}), file=sys.stderr, flush=True)
        ran = time.monotonic() - started
        stop.set()
        for t in threads:
            t.join(40)
        time.sleep(6)
        left = harness.in_use()

    pool = monitor.snapshot()
    third = max(1, len(memory) // 3)
    middle, last = (sum(m for _, m in part) / len(part) for part in (memory[third : 2 * third], memory[-third:]))
    bad = {k: {s: n for s, n in c.items() if not s.startswith("2")} for k, c in statuses.items()}
    bad = {k: v for k, v in bad.items() if v}
    out = {
        "ran_for_s": round(ran, 1), "requests": sum(sum(c.values()) for c in statuses.values()), "failed": bad, "streams_opened": streams[0], "saved": made[0],
        "latency_ms": {k: {"median": round(1000 * harness.percentile(v, 0.5)), "p95": round(1000 * harness.percentile(v, 0.95)), "p99": round(1000 * harness.percentile(v, 0.99)), "max": round(1000 * max(v))} for k, v in sorted(times.items())},
        "pool": {k: pool[k] for k in ("capacity", "peak", "checkouts", "checkins", "timeouts", "nested", "longest_hold_ms", "longest_wait_ms", "connect_failures")}, "connections_left_in_use": left,
        "memory_mib": {"middle_third": round(middle, 1), "last_third": round(last, 1)}, "postgres": harness.activity(),
    }  # fmt: skip
    print(json.dumps(out, indent=1))
    engine().dispose()
    if bad or left or pool["timeouts"] or last > middle * 1.15 + 20:
        sys.exit("FAILED: see above")


if __name__ == "__main__":
    main()
