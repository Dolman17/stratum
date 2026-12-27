"""Breaks each dependency of a running API in turn and measures how it answers meanwhile and how soon it is back, without a restart.

Uses only the throwaway database and a Redis server of its own. By default PostgreSQL is not restarted: connections are cut and
refused for this one database. On a computer whose PostgreSQL serves nothing else, --restart "service postgresql restart" does that too.
"""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter

import harness
import httpx
import psycopg

REDIS_PORT = 6399


def admin(*commands: str) -> None:
    with psycopg.connect(host=harness.HOST, user=harness.USER, password=harness.PASSWORD, dbname="postgres", autocommit=True) as c:
        for x in commands:
            c.execute(x)  # type: ignore[arg-type]


CUT = f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{harness.DATABASE}'"  # noqa: S608


class Traffic:
    """Six people reading and three apps asking, all the while. Reads only."""

    def __init__(self, url: str, token: str):
        self.url, self.token, self.stop = url, token, threading.Event()
        self.seen: list[tuple[float, str, int]] = []
        self.threads = [threading.Thread(target=self.run, args=(p,), daemon=True) for p in ["/my-day", "/matters", "/clients"] * 2 + ["/events/poll?cursor=0"] * 3 + ["/health/live"]]

    def run(self, path: str) -> None:
        with httpx.Client(timeout=15, headers=harness.headers(self.token)) as c:
            while not self.stop.wait(0.1):
                try:
                    code = c.get(self.url + path).status_code
                except httpx.HTTPError:
                    code = 0
                self.seen.append((time.monotonic(), path, code))

    def during(self, start: float, end: float) -> dict:
        rows = [(p, c) for t, p, c in self.seen if start <= t < end]
        return {"requests": dict(Counter(str(c) for p, c in rows if "live" not in p)), "liveness": dict(Counter(str(c) for p, c in rows if "live" in p))}

    def back_after(self, end: float) -> float | None:
        """Seconds until the last refused request after the fault ended."""
        late = [t - end for t, p, c in self.seen if t >= end and c != 200]
        return round(max(late, default=0), 2)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--restart", help="Command that restarts PostgreSQL. Never use it on a server that holds real data")
    a = p.parse_args()
    folder = tempfile.mkdtemp()

    def start_redis() -> subprocess.Popen:
        return subprocess.Popen(["redis-server", "--port", str(REDIS_PORT), "--save", "", "--dir", folder], stdout=subprocess.DEVNULL)  # noqa: S603, S607

    server = [start_redis()]
    harness.prepare(STRATUM_REDIS_URL=f"redis://127.0.0.1:{REDIS_PORT}/0", STRATUM_DATABASE_STATEMENT_TIMEOUT_SECONDS="2", STRATUM_DATABASE_POOL_TIMEOUT_SECONDS="2", STRATUM_OLLAMA_URL="http://127.0.0.1:9")
    token = harness.sign_in()
    out: dict[str, object] = {}
    try:
        with harness.serve() as url:
            ready = lambda: httpx.get(f"{url}/health/ready", timeout=4).json()["checks"]  # noqa: E731
            traffic = Traffic(url, token)
            for t in traffic.threads:
                t.start()

            def fault(name: str, begin, end, seconds: float) -> None:
                time.sleep(2)
                at = time.monotonic()
                begin()
                time.sleep(seconds / 2)
                checks = ready()
                time.sleep(seconds / 2)
                end()
                b = time.monotonic()
                time.sleep(4)
                out[name] = {**traffic.during(at, b), "readiness_during": checks, "last_refusal_after_it_ended_s": traffic.back_after(b), "ready_again": all(ready().values())}

            fault("connections cut once", lambda: admin(CUT), lambda: None, 1)
            fault("PostgreSQL refuses everyone, then returns", lambda: admin(f"ALTER DATABASE {harness.DATABASE} ALLOW_CONNECTIONS false", CUT), lambda: admin(f"ALTER DATABASE {harness.DATABASE} ALLOW_CONNECTIONS true"), 6)
            lock = psycopg.connect(host=harness.HOST, user=harness.USER, password=harness.PASSWORD, dbname=harness.DATABASE)
            fault("PostgreSQL too slow: a table is locked", lambda: lock.execute("LOCK TABLE matters IN ACCESS EXCLUSIVE MODE"), lock.rollback, 6)
            lock.close()

            def redis_down() -> None:
                server[0].terminate()
                server[0].wait(5)

            fault("Redis stopped, then started", redis_down, lambda: server.__setitem__(0, start_redis()), 6)
            if a.restart:
                fault("PostgreSQL restarted", lambda: subprocess.run(shlex.split(a.restart), check=True, capture_output=True), lambda: None, 3)  # noqa: S603
            traffic.stop.set()
            for t in traffic.threads:
                t.join(20)
            time.sleep(1)
            out["connections_left_in_use"] = harness.in_use()
            out["postgres"] = harness.activity()
    finally:
        admin(f"ALTER DATABASE {harness.DATABASE} ALLOW_CONNECTIONS true")
        server[0].terminate()
        shutil.rmtree(folder, ignore_errors=True)
    json.dump(out, sys.stdout, indent=1)
    print()
    if out["connections_left_in_use"] or not all(v["ready_again"] and not v["liveness"].keys() - {"200"} for v in out.values() if isinstance(v, dict) and "ready_again" in v):
        sys.exit("FAILED: see above")


if __name__ == "__main__":
    main()
