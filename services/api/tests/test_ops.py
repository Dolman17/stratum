"""Audit, retention, backup and governance (gate A18), and migrations."""

import subprocess
import uuid

import pytest
from sqlalchemy import text
from stratum import audit, storage
from stratum import models as m
from stratum.config import get_settings


def aged(db, **kw):
    """Move created dates back; the guard triggers are lifted only for this set-up."""
    db.execute(text("SET LOCAL session_replication_role = 'replica'"))
    db.execute(text("UPDATE sources SET created_at = now() - interval '800 days'"))
    db.execute(text("UPDATE matters SET closed_at = now() - interval '800 days' WHERE status = 'closed'"))
    db.commit()


@pytest.fixture
def old(owner, world, db, work):
    mid = world.case_a["id"]
    v = owner.upload("old.txt", b"An old turnstone note", client_id=world.a["id"], matter_id=mid)["version"]
    work()
    owner.post(f"/matters/{mid}/close", {"reason": "Complete", "acknowledge_open": True}, version=owner.get(f"/matters/{mid}")["version"])
    owner.post("/retention-rules", {"category": "closed_matter", "days": 365, "basis": "Agreed policy", "enabled": True})
    aged(db)
    return v["id"]


def test_purge_previews_needs_approval_and_removes_file_and_text(owner, world, old, db):
    plan = owner.get("/ops/retention/preview")
    assert [x["title"] for x in plan["remove"] if x["kind"] == "source"] == ["old.txt"]
    pointer = db.get(m.SourceVersion, uuid.UUID(old)).pointer
    db.commit()
    a = owner.post("/ops/retention/request")
    owner.post(f"/approvals/{a['id']}/execute", expect=409)
    owner.approve(a)
    owner.post(f"/approvals/{a['id']}/execute")
    assert not storage.blob_path(pointer).exists()
    assert owner.get(f"/sources/search?client_id={world.a['id']}&q=turnstone")["items"] == []
    assert owner.get("/ops/purges")[0]["manifest"]["removed"] and owner.get("/ops/audit/verify")["valid"]


def test_hold_added_after_approval_stops_the_purge(owner, world, old, db):
    a = owner.post("/ops/retention/request")
    owner.approve(a)
    hold = owner.post("/legal-holds", {"client_id": world.a["id"], "matter_id": world.case_a["id"], "reason": "Tribunal claim"})
    owner.post(f"/approvals/{a['id']}/execute", expect=409)
    plan = owner.get("/ops/retention/preview")
    assert plan["remove"] == [] and plan["keep"][0]["reason"] == "Legal hold"
    owner.call("GET", f"/source-versions/{old}/content")
    owner.post(f"/legal-holds/{hold['id']}/release", {"reason": "Claim withdrawn"})
    assert owner.get("/ops/retention/preview")["remove"]


def test_audit_chain_detects_tampering(owner, world, db):
    assert audit.verify_chain(db)["valid"]
    db.commit()
    db.execute(text("SET LOCAL session_replication_role = 'replica'"))
    db.execute(text("UPDATE audit_events SET event = 'forged' WHERE seq = (SELECT min(seq) FROM audit_events)"))
    db.commit()
    assert owner.get("/ops/audit/verify")["valid"] is False


def test_encrypted_backup_restores_and_matches_hashes(owner, world, work, db):
    owner.upload("s.txt", b"Backed up lapwing evidence", client_id=world.a["id"])
    owner.post("/ops/backups")
    work()
    run = owner.get("/ops/backups")[0]
    assert run["status"] == "succeeded", run
    path = get_settings().backup_dir / run["filename"]
    raw = path.read_bytes()
    assert b"lapwing" not in raw and b"Alder Mill" not in raw
    owner.call("PUT", "/ops/governance/restore_drill", json={"confirmed": True, "note": "done"}, expect=409)
    owner.post("/ops/backups?drill=true")
    work()
    drill = owner.get("/ops/backups")[0]
    assert drill["kind"] == "restore_drill" and drill["status"] == "succeeded", drill
    v = drill["verification"]
    assert v["passed"] and v["blobs_bad"] == 0 and v["blobs_checked"] >= 1 and v["counts"]["clients"] == 2
    assert db.scalar(text("SELECT count(*) FROM pg_database WHERE datname LIKE 'stratum_drill_%'")) == 0
    raw = bytearray(raw)
    raw[len(raw) // 2] ^= 1
    path.write_bytes(raw)
    owner.post("/ops/backups?drill=true")
    work()
    assert owner.get("/ops/backups")[0]["status"] == "failed"


def test_real_clients_wait_for_governance(owner):
    owner.post("/clients", {"name": "Real Co", "synthetic": False}, expect=422)
    state = owner.get("/ops/governance")
    assert state["gates"] and not any(g["confirmed_at"] for g in state["gates"])


def test_subject_access_masks_other_people(owner, world, work):
    for n in ("Mara Quill", "Priya Nandakumar"):
        owner.post("/participants", {"matter_id": world.case_a["id"], "name": n, "role": "witness"})
    owner.upload("s.txt", b"Mara Quill met Priya Nandakumar on Monday.", client_id=world.a["id"])
    work()
    out = owner.post("/ops/subject-access", {"client_id": world.a["id"], "names": ["Mara Quill"]})
    assert "Mara Quill" in str(out) and "Priya" not in str(out)


def test_settings_and_status(owner):
    s = owner.get("/ops/status")
    assert s
    rows = owner.call("PUT", "/ops/schedules/morning", json={"enabled": False})
    assert next(x for x in rows if x["name"] == "morning")["enabled"] is False
    owner.call("PUT", "/ops/schedules/morning", json={"at": "25:00"}, expect=422)


def test_migrations_from_the_first_release_and_models_match(db):
    from alembic import command
    from alembic.config import Config
    from conftest import ROOT

    config = Config()
    config.set_main_option("script_location", str(ROOT / "services/api/migrations"))
    db.commit()
    command.downgrade(config, "0002")
    command.upgrade(config, "head")
    command.downgrade(config, "0001")
    command.upgrade(config, "head")
    command.check(config)


def test_backup_client_matches_server(db):
    out = subprocess.run(["pg_dump", "--version"], capture_output=True, text=True, check=True).stdout
    assert out.split()[2].split(".")[0] >= str(db.scalar(text("SHOW server_version_num")))[:2]
