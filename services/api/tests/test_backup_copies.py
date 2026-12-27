"""Backups that the Windows app asks for, downloads and checks."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import tarfile
import uuid

import pytest
from conftest import sign_in
from sqlalchemy import select
from stratum import crypto
from stratum import models as m
from stratum.config import get_settings
from stratum.services import ops


@pytest.fixture
def copy(owner, world, work):
    owner.upload("s.txt", b"Backed up lapwing evidence", client_id=world.a["id"])
    asked = owner.post("/ops/backups/copies", {})
    work()
    return owner.get(f"/ops/backups/copies/{asked['job_id']}")


def events(db, name):
    db.expire_all()
    return db.scalars(select(m.AuditEvent).where(m.AuditEvent.event == name).order_by(m.AuditEvent.seq)).all()


def test_a_copy_can_be_followed_from_request_to_a_file_that_matches_its_hash(owner, work, db):
    asked = owner.post("/ops/backups/copies", {})
    waiting = owner.get(f"/ops/backups/copies/{asked['job_id']}")
    assert (waiting["status"], waiting["backup"], asked["joined"]) == ("queued", None, False)
    work()
    done = owner.get(f"/ops/backups/copies/{asked['job_id']}")
    assert done["status"] == "succeeded", done
    b = done["backup"]
    whole = owner.get(f"/ops/backups/{b['id']}/archive")
    assert whole.status_code == 200 and len(whole.content) == b["size"]
    assert hashlib.sha256(whole.content).hexdigest() == b["sha256"]
    assert [e.details["for_computer"] for e in events(db, "backup.requested")] == [True]
    assert len(events(db, "backup.downloaded")) == 1


def test_a_second_request_joins_the_backup_that_is_already_running(owner, work, db):
    first = owner.post("/ops/backups/copies", {})
    second = owner.post("/ops/backups/copies", {})
    assert second == {"job_id": first["job_id"], "joined": True}
    work()
    assert len(owner.get("/ops/backups")) == 1
    assert owner.post("/ops/backups/copies", {})["job_id"] != first["job_id"], "a finished backup is not fresh"


def test_an_interrupted_download_continues_by_byte_range(owner, copy, db):
    b = copy["backup"]
    path = f"/ops/backups/{b['id']}/archive"
    a = owner.get(path, headers={"Range": "bytes=0-999"})
    rest = owner.get(path, headers={"Range": f"bytes=1000-{b['size'] + 5000}"})
    assert (a.status_code, a.headers["content-range"]) == (206, f"bytes 0-999/{b['size']}")
    assert rest.status_code == 206 and hashlib.sha256(a.content + rest.content).hexdigest() == b["sha256"]
    owner.get(path, headers={"Range": f"bytes={b['size']}-"}, expect=416)
    assert len(events(db, "backup.downloaded")) == 1, "one download is one audit entry, however many parts it takes"


def test_only_the_owner_can_make_or_fetch_backups(http, db, copy):
    id_, helper = copy["backup"]["id"], sign_in(db, http, role="member")
    calls = [("POST", "/ops/backups/copies"), ("GET", f"/ops/backups/copies/{uuid.uuid4()}"), ("GET", f"/ops/backups/{id_}/archive"), ("POST", f"/ops/backups/{id_}/receipt")]
    for method, path in calls:
        assert http.request(method, f"/api/v1{path}", json={} if method == "POST" else None).status_code == 401, path
        helper.call(method, path, expect=403, **({"json": {}} if method == "POST" else {}))


def test_the_windows_app_token_works_and_stops_working_once_the_session_ends(http, owner, copy, db):
    begun = http.post("/api/v1/auth/device/start", json={"device_name": "Office PC"}).json()
    owner.post("/auth/device/decide", {"user_code": begun["user_code"], "approve": True})
    token = http.post("/api/v1/auth/device/token", json={"device_code": begun["device_code"]}).json()["access_token"]
    path, headers = f"/api/v1/ops/backups/{copy['backup']['id']}/archive", {"Authorization": f"Bearer {token}"}
    assert http.get(path, headers=headers).status_code == 200
    db.expire_all()
    db.scalar(select(m.UserSession).where(m.UserSession.kind == "desktop")).revoked_at = m.now()
    db.commit()
    assert http.get(path, headers=headers).status_code == 401


def test_nothing_readable_and_no_key_is_inside_the_archive(owner, copy):
    raw = owner.get(f"/ops/backups/{copy['backup']['id']}/archive").content
    key = get_settings().master_key.get_secret_value()
    for secret in (b"lapwing", b"Alder Mill", key.encode(), base64.b64decode(key)):
        assert secret not in raw
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        names = tar.getnames()
        assert {"manifest.json.enc", "db.dump.enc"} < set(names) and all(n.endswith(".enc") or n.startswith("blobs/") for n in names)
        info = tar.getmember("manifest.json.enc")
        manifest = json.loads(b"".join(crypto.decrypt_stream(tar.extractfile(info), int(info.pax_headers["stratum.size"]))))
    assert len(manifest["blobs"]) == 1, "the documented recovery opens it with the master key"


def test_the_outcome_is_recorded_only_when_the_hash_matches(owner, copy, db):
    b = copy["backup"]
    path = f"/ops/backups/{b['id']}/receipt"
    owner.post(path, {"outcome": "verified", "sha256": "0" * 64}, expect=422)
    assert owner.get("/ops/backups")[0]["verification"].get("copies") is None
    owner.post(path, {"outcome": "failed", "reason": "This computer's disk is full"})
    owner.post(path, {"outcome": "verified", "sha256": b["sha256"]})
    owner.post(path, {"outcome": "verified", "sha256": b["sha256"]})
    run = owner.get("/ops/backups")[0]
    assert len(run["verification"]["copies"]) == 1 and run["verification"]["blobs"] == 1
    assert [e.details["reason"] for e in events(db, "backup.copy_failed")] == ["This computer's disk is full"]
    assert len(events(db, "backup.copy_verified")) == 1, "a repeated receipt changes nothing"


def test_a_failed_backup_is_reported_and_audited(owner, work, db, monkeypatch):
    monkeypatch.setattr(ops, "create_backup", lambda *a, **k: (_ for _ in ()).throw(ops.Permanent("There is not enough space for a backup")))
    asked = owner.post("/ops/backups/copies", {})
    work()
    state = owner.get(f"/ops/backups/copies/{asked['job_id']}")
    assert (state["status"], state["error"], state["backup"]) == ("failed", "There is not enough space for a backup", None)
    assert len(events(db, "backup.failed")) == 1


def test_backups_for_a_computer_never_push_out_scheduled_ones(db, owner):
    folder = get_settings().backup_dir
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("stratum-*.tar"):
        old.unlink()
    nightly = [folder / f"stratum-202601{day:02}T020000Z.tar" for day in range(1, 15)]
    computer = [folder / f"stratum-202601{day:02}T090000Z-computer.tar" for day in range(1, 5)]
    for f in nightly + computer:
        f.write_bytes(b"x")
    made = ops.create_backup(db, for_computer=True)
    assert made["filename"].endswith("Z-computer.tar") and (folder / made["filename"]).is_file()
    assert all(f.is_file() for f in nightly)
    assert len(list(folder.glob("*-computer.tar"))) == 3
    ops.create_backup(db)
    assert not nightly[0].exists() and nightly[1].exists() and len(list(folder.glob("*-computer.tar"))) == 3


def test_a_backup_that_left_the_server_says_so(owner, copy):
    (get_settings().backup_dir / copy["backup"]["filename"]).unlink()
    gone = owner.get(f"/ops/backups/{copy['backup']['id']}/archive", expect=410)
    assert gone["code"] == "backup_gone"
