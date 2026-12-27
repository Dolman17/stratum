"""Reproduces the ways that the API could run out of database connections, one at a time, and prints what happened."""

from __future__ import annotations

import json
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import harness
import httpx


def polls(url: str, token: str, clients: int) -> dict:
    """Many fallback polls at the same moment, as when several overlap."""
    peak = [0]
    done = threading.Event()

    def watch() -> None:
        while not done.wait(0.005):
            peak[0] = max(peak[0], harness.in_use())

    threading.Thread(target=watch, daemon=True).start()
    gate = threading.Barrier(clients)

    def one(_: int) -> tuple[int, float]:
        with httpx.Client(timeout=90, headers=harness.headers(token)) as c:
            gate.wait()
            at = time.monotonic()
            return c.get(f"{url}/events/poll", params={"cursor": 0}).status_code, time.monotonic() - at

    with ThreadPoolExecutor(clients) as pool:
        got = list(pool.map(one, range(clients)))
    done.set()
    return {"clients": clients, "statuses": dict(Counter(s for s, _ in got)), "slowest_s": round(max(t for _, t in got), 2), "peak_connections": peak[0], "left_in_use": harness.in_use()}


def health(url: str, held: int) -> dict:
    """Health checks while every connection is taken."""
    from sqlalchemy import text
    from stratum.db import new_session

    sessions = [new_session() for _ in range(held)]
    for s in sessions:
        s.execute(text("SELECT 1"))
    out = {}
    with ThreadPoolExecutor(60) as pool:
        waiting = [pool.submit(lambda: httpx.get(f"{url}/health/ready", timeout=4)) for _ in range(45)]
        time.sleep(1)
        for name in ("live", "ready"):
            at = time.monotonic()
            try:
                out[name] = httpx.get(f"{url}/health/{name}", timeout=4).status_code
            except httpx.TimeoutException:
                out[name] = "no answer in 4 s"
            out[f"{name}_s"] = round(time.monotonic() - at, 2)
        for s in sessions:
            s.close()
        for w in waiting:
            w.exception()
    return out


def streams(url: str, token: str, count: int) -> dict:
    """Open live-update streams, close them, and see whether the server goes on asking the database for them."""
    from sqlalchemy import event
    from stratum.db import engine

    seen = [0]
    listener = lambda *_: seen.__setitem__(0, seen[0] + 1)  # noqa: E731
    event.listen(engine().pool, "checkout", listener)
    opened = []
    for _ in range(count):
        c = httpx.Client(timeout=10, headers=harness.headers(token))
        r = c.send(c.build_request("GET", f"{url}/events"), stream=True)
        parts = r.iter_raw()  # Kept, because dropping it closes the stream.
        next(parts)
        opened.append((c, r, parts))
    time.sleep(3)
    held = harness.in_use()
    seen[0] = 0
    time.sleep(4)
    during = seen[0] / 4
    for c, r, _ in opened:
        r.close()
        c.close()
    time.sleep(3)
    seen[0] = 0
    time.sleep(4)
    after = seen[0] / 4
    event.remove(engine().pool, "checkout", listener)
    return {"streams": count, "connections_held": held, "checkouts_per_second_open": during, "checkouts_per_second_after_closing": after}


def download(url: str, token: str) -> dict:
    """Slow downloads, from the start and from part of the way. The connection should go back before the bytes are sent."""
    from stratum.db import new_session
    from stratum.jobs import drain, load_handlers

    load_handlers()
    out = {}
    with httpx.Client(timeout=30, headers=harness.headers(token)) as c:
        client = c.post(f"{url}/clients", json={"name": "Alder Mill Ltd", "status": "active", "synthetic": True}).json()
        made = c.post(f"{url}/sources", files={"file": ("big.txt", b"synthetic text\n" * 1_500_000)}, data={"client_id": client["id"]})
        with new_session() as db:
            drain(db)
        for name, start in (("from the start", 0), ("from part of the way", 10)):
            with c.stream("GET", f"{url}/source-versions/{made.json()['version']['id']}/content", headers={"Range": f"bytes={start}-"}) as r:
                parts = r.iter_raw()
                next(parts)
                time.sleep(1)
                out[name] = {"status": r.status_code, "connections_while_downloading": harness.in_use()}
            time.sleep(0.5)
    return {**out, "after": harness.in_use()}


def main() -> None:
    harness.prepare()
    token = harness.sign_in()
    harness.emit(20)
    with harness.serve() as url:
        out = {
            "8 polls at once": polls(url, token, 8), "40 polls at once": polls(url, token, 40), "health with a full pool": health(url, 16),
            "closed live streams": streams(url, token, 5), "slow download": download(url, token), "postgres": harness.activity(),
        }  # fmt: skip
    json.dump(out, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
