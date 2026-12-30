"""Operator commands. Passwords are read from the terminal, never from arguments."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path


def _session():
    from .db import new_session

    return new_session()


def migrate(_: argparse.Namespace) -> None:
    from alembic import command
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", os.environ.get("STRATUM_MIGRATIONS", str(Path(__file__).parents[1] / "migrations")))
    command.upgrade(config, "head")
    seed(_)


def seed(_: argparse.Namespace) -> None:
    from .ai import registry

    with _session() as db:
        registry.seed(db)
        db.commit()


def generate_key(_: argparse.Namespace) -> None:
    from .crypto import generate_key as make

    print(make())


def create_owner(a: argparse.Namespace) -> None:
    from sqlalchemy import select

    from . import audit
    from . import models as m
    from .routers.auth import MIN_PASSWORD, hasher

    password = sys.stdin.readline().rstrip("\n") if a.password_stdin else getpass.getpass("Password: ")
    if not a.password_stdin and password != getpass.getpass("Repeat password: "):
        sys.exit("The passwords are different")
    if len(password) < MIN_PASSWORD:
        sys.exit(f"Use at least {MIN_PASSWORD} characters")
    with _session() as db:
        if db.scalar(select(m.User.id).where(m.User.role == "owner", m.User.is_active).limit(1)):
            sys.exit("An owner already exists. Use reset-owner to recover access")
        user = m.User(email=a.email.lower(), display_name=a.name, password_hash=hasher.hash(password), role="owner")
        db.add(user)
        db.flush()
        audit.record(db, "auth.owner_created", target=user)
        db.commit()
    print("Owner created. Sign in and set up two-step verification.")


def reset_owner(a: argparse.Namespace) -> None:
    """Recovery for someone who controls the server: new password, two-step verification cleared, sessions ended."""
    from sqlalchemy import select, update

    from . import audit
    from . import models as m
    from .routers.auth import MIN_PASSWORD, hasher

    password = sys.stdin.readline().rstrip("\n") if a.password_stdin else getpass.getpass("New password: ")
    if len(password) < MIN_PASSWORD:
        sys.exit(f"Use at least {MIN_PASSWORD} characters")
    with _session() as db:
        user = db.scalar(select(m.User).where(m.User.email == a.email.lower(), m.User.role == "owner"))
        if user is None:
            sys.exit("No owner has that email address")
        user.password_hash, user.mfa_enabled, user.mfa_secret, user.recovery_codes = hasher.hash(password), False, None, []
        user.failed_logins, user.locked_until, user.is_active = 0, None, True
        db.execute(update(m.UserSession).where(m.UserSession.user_id == user.id, m.UserSession.revoked_at.is_(None)).values(revoked_at=m.now()))
        audit.record(db, "auth.owner_reset", target=user)
        db.commit()
    print("Password changed, two-step verification cleared and all sessions ended.")


def openapi(a: argparse.Namespace) -> None:
    from .main import create_app

    Path(a.output).write_text(json.dumps(create_app().openapi(), indent=1, sort_keys=True) + "\n")


def backup(_: argparse.Namespace) -> None:
    from . import models as m
    from .services import ops

    with _session() as db:
        done = ops.create_backup(db)
        db.add(m.BackupRun(kind="backup", status="succeeded", finished_at=m.now(), verification={"blobs": done["blobs"]}, **{k: done[k] for k in ("filename", "sha256", "size", "offhost")}))
        db.commit()
    print(json.dumps(done))


def restore(a: argparse.Namespace) -> None:
    """Restore into an EMPTY database and data folder. Refuses to overwrite anything."""
    from sqlalchemy import create_engine, inspect

    from .config import get_settings
    from .services import ops

    s = get_settings()
    engine = create_engine(s.sqlalchemy_url)
    if inspect(engine).get_table_names():
        sys.exit("The configured database is not empty. Point STRATUM_DATABASE_URL at a new, empty database")
    engine.dispose()
    blobs = s.data_dir / "blobs"
    if blobs.exists() and any(blobs.iterdir()):
        sys.exit("The configured data folder already holds evidence. Use a new, empty folder")
    from sqlalchemy.engine import make_url

    result = ops.verify_backup(Path(a.file), str(make_url(s.sqlalchemy_url).database), blobs)
    print(json.dumps(result, indent=1))
    if not result["passed"]:
        sys.exit("The restored data did not pass verification. Do not use it")
    ops.stop_calendar_writing(s.sqlalchemy_url)


def verify(_: argparse.Namespace) -> None:
    from sqlalchemy import select

    from . import audit, storage
    from . import models as m

    bad = 0
    with _session() as db:
        chain = audit.verify_chain(db)
        total = 0
        for v in db.scalars(select(m.SourceVersion)):
            total += 1
            if not storage.verify(v.pointer, v.size, v.sha256):
                bad += 1
                print(f"does not match its recorded hash: {v.id}")
    print(json.dumps({"files": total, "bad": bad, "audit_chain": chain}))
    if bad or not chain["valid"]:
        sys.exit(1)


def demo(a: argparse.Namespace) -> None:
    from .services import demo as data

    with _session() as db:
        print(json.dumps(data.load(db, a.email)))


def benchmark(a: argparse.Namespace) -> None:
    from . import jobs
    from . import models as m

    with _session() as db:
        row = jobs.enqueue(db, "ai.benchmark", {"provider": a.provider, "model": a.model, "audio": a.audio}, max_attempts=1)
        db.commit()
        key = row.id
        claimed = jobs.claim(db, job_id=key)
        if claimed is None:
            sys.exit("A worker has already started this benchmark. See Settings")
        jobs.execute(db, claimed)
        row = db.get(m.Job, key, populate_existing=True)  # type: ignore[assignment]
        print(json.dumps({"status": row.status, "error": row.error}))
        for b in db.query(m.AiBenchmark).order_by(m.AiBenchmark.created_at.desc()).limit(3):
            print(json.dumps({"model": b.model, "task": b.task, "passed": b.passed, "metrics": b.metrics, "hardware": b.hardware}))
        if row.status != "succeeded":
            sys.exit(1)


def show_health(_: argparse.Namespace | None) -> None:
    """Works while PostgreSQL is down, because it reads Redis alone."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    import redis

    from . import health

    when = lambda t: datetime.fromtimestamp(t, ZoneInfo("Europe/London")).strftime("%d %b %H:%M:%S") if t else "never"  # noqa: E731
    page = health.page()
    try:
        health.client().ping()
    except redis.RedisError:
        sys.exit("Redis cannot be reached, so there is no record to show. Look at the logs: infra/stratum.sh logs api")
    for p in page["pools"]:
        print(f"{p['service']} ({p['process']}): {p['state']}, {p['in_use']} of {p['capacity']} connections in use, most {p['peak']}, gave up waiting {p['timeouts']} times, reported {when(p['at'])}")
    for name in page["missing"]:
        print(f"{name}: no report")
    for c in page["services"]:
        print(f"{c['name']}: {c['state']}, last answered {when(c['last_ok_at'])}, last failed {when(c['last_failure_at'])}")
    for x in page["incidents"][:20]:
        print(f"{when(x['started_at'])} {x['component']}: {x['observed']}. " + (f"Ended after {x['duration_s']} seconds" if x["ended_at"] else "Not over yet") + f". Reference {x['ref']}")


def main() -> None:
    p = argparse.ArgumentParser(prog="stratum")
    sub = p.add_subparsers(dest="command", required=True)
    for name, call, about in (
        ("migrate", migrate, "Update the database schema and the list of model candidates"), ("seed", seed, "Add missing model candidates"), ("generate-key", generate_key, "Print a new encryption key"),
        ("backup", backup, "Make an encrypted backup now"), ("health", show_health, "Show database connections, services and incidents, without using PostgreSQL"), ("verify", verify, "Check every stored file and the audit chain"),
    ):  # fmt: skip
        sub.add_parser(name, help=about).set_defaults(call=call)
    for name, action in (("create-owner", create_owner), ("reset-owner", reset_owner)):
        q = sub.add_parser(name)
        q.add_argument("--email", required=True)
        if name == "create-owner":
            q.add_argument("--name", required=True)
        q.add_argument("--password-stdin", action="store_true")
        q.set_defaults(call=action)
    q = sub.add_parser("openapi")
    q.add_argument("output")
    q.set_defaults(call=openapi)
    q = sub.add_parser("restore", help="Restore a backup into an empty database and data folder")
    q.add_argument("file")
    q.set_defaults(call=restore)
    q = sub.add_parser("demo", help="Load synthetic clients and cases")
    q.add_argument("--email", required=True, help="The owner's email address")
    q.set_defaults(call=demo)
    q = sub.add_parser("benchmark")
    q.add_argument("--provider", choices=["ollama", "whisper"], required=True)
    q.add_argument("--model", required=True)
    q.add_argument("--audio")
    q.set_defaults(call=benchmark)
    a = p.parse_args()
    a.call(a)


if __name__ == "__main__":
    main()
