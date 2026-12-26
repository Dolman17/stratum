import io
import json
import logging

import pytest
from stratum import crypto, storage
from stratum.config import get_settings


def test_security_headers_and_hidden_errors(owner, http, monkeypatch):
    r = http.get("/api/v1/health/live")
    for h in ("x-content-type-options", "referrer-policy", "x-frame-options", "content-security-policy", "x-request-id"):
        assert h in r.headers, h
    from stratum.routers import work

    monkeypatch.setattr(work.reports, "my_day", lambda *a: 1 / 0)
    body = owner.get("/my-day", expect=500)
    assert set(body) >= {"code", "message", "request_id"} and "division" not in str(body)


def test_cross_origin_browser_requests_are_not_allowed(http):
    r = http.options("/api/v1/clients", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert r.headers.get("access-control-allow-origin") != "https://evil.example"


def test_logs_hold_no_content(owner, world, capfd):
    from stratum.logs import JsonFormatter

    out = io.StringIO()
    handler = logging.StreamHandler(out)
    handler.setFormatter(JsonFormatter())
    logging.getLogger().addHandler(handler)
    try:
        owner.get(f"/sources/search?client_id={world.a['id']}&q=Priya+secret")
        owner.post("/notes", {"client_id": world.a["id"], "title": "Private title", "body": "Private body"})
    finally:
        logging.getLogger().removeHandler(handler)
    text = out.getvalue()
    assert text and "Priya" not in text and "Private" not in text and owner.token not in text and owner.csrf not in text
    assert all(json.loads(line) for line in text.splitlines())


def test_ciphertext_tampering_and_truncation_are_detected():
    data = b"x" * 3_000_000
    out = io.BytesIO()
    crypto.encrypt_stream(io.BytesIO(data), out)
    sealed = out.getvalue()
    assert b"".join(crypto.decrypt_stream(io.BytesIO(sealed), len(data))) == data
    flipped = bytearray(sealed)
    flipped[len(sealed) // 2] ^= 1
    for bad in (bytes(flipped), sealed[:-100], sealed[: len(sealed) // 2]):
        with pytest.raises(crypto.CryptoError):
            b"".join(crypto.decrypt_stream(io.BytesIO(bad), len(data)))


def test_blob_pointers_cannot_leave_the_store():
    for p in ("../../etc/passwd", "/etc/passwd", "ab/../../x"):
        with pytest.raises(Exception, match=".+"):
            storage.blob_path(p)


def test_production_needs_https_key_and_secret(monkeypatch):
    from stratum.config import Settings

    good = {"environment": "production", "public_url": "https://stratum.lan", "master_key": "x"}
    Settings(**good).require_ready()
    for bad in ({"public_url": "http://stratum.lan"}, {"master_key": ""}, {"require_mfa": False}):
        with pytest.raises(RuntimeError):
            Settings(**{**good, **bad}).require_ready()


def test_api_docs_are_hidden_in_production(monkeypatch):
    from fastapi.testclient import TestClient
    from stratum.main import create_app

    monkeypatch.setattr(get_settings(), "environment", "production")
    with_docs = TestClient(create_app())
    for path in ("/docs", "/openapi.json", "/redoc", "/api/v1/openapi.json"):
        assert with_docs.get(path).status_code == 404


def test_sql_wildcards_and_odd_input_are_safe(owner, world):
    owner.get("/search?q=%25%25")
    owner.get(f"/sources/search?client_id={world.a['id']}&q=' OR 1=1 --")
    owner.get("/clients?q='; DROP TABLE clients;--")
    owner.post("/notes", {"client_id": world.a["id"], "title": "x\x00y", "body": "b"}, expect=422)


def test_idempotency_key_replays_the_first_result(owner, world):
    h = {"Idempotency-Key": "k-1234567890"}
    a = owner.post("/tasks", {"client_id": world.a["id"], "title": "Once"}, headers=h)
    b = owner.post("/tasks", {"client_id": world.a["id"], "title": "Once"}, headers=h)
    assert a["id"] == b["id"] and len(owner.get("/tasks")["items"]) == 1
    owner.post("/tasks", {"client_id": world.a["id"], "title": "Other"}, headers=h, expect=409)
    bad = {"Idempotency-Key": "k-failed-0001"}
    owner.post("/tasks", {"client_id": world.a["id"], "title": ""}, headers=bad, expect=422)
    owner.post("/tasks", {"client_id": world.a["id"], "title": "Now valid"}, headers=bad)


def test_simultaneous_copies_run_once(owner, world):
    from concurrent.futures import ThreadPoolExecutor

    call = lambda _: owner.http.post("/api/v1/tasks", json={"client_id": world.a["id"], "title": "Once"}, headers={"X-CSRF-Token": owner.csrf, "Cookie": f"stratum_session={owner.token}", "Idempotency-Key": "k-race-0001"}).status_code  # noqa: E731
    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(call, range(8)))
    assert set(codes) <= {201, 409} and 201 in codes and len(owner.get("/tasks")["items"]) == 1


def test_values_outside_a_choice_list_are_refused(owner, world):
    body = {"matter_id": world.case_a["id"], "occurred_at": "2026-05-01T09:00:00Z", "text": "x"}
    assert "event_type" in owner.post("/chronology", {**body, "event_type": "evidence"}, expect=422)["field_errors"]
    owner.post("/meetings", {"matter_id": world.case_a["id"], "title": "t", "starts_at": "2026-05-01T09:00:00Z", "meeting_type": "party"}, expect=422)
    owner.post("/ai/jobs", {"client_id": world.a["id"], "task": "launch", "instruction": "x"}, expect=422)


def test_demo_loader_builds_a_complete_synthetic_case(owner, db):
    from stratum.services import demo

    demo.load(db, owner.user.email)
    clients = owner.get("/clients")["items"]
    assert len(clients) >= 2 and all(c["synthetic"] for c in clients)
    owner.get("/my-day")
