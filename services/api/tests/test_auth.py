import re
from datetime import timedelta

import pyotp
import pytest
from stratum import models as m
from stratum.routers.auth import hasher

PASSWORD = "a long synthetic passphrase"


@pytest.fixture
def person(db):
    user = m.User(email="rowan@consultant.example", display_name="Rowan", password_hash=hasher.hash(PASSWORD), role="owner")
    db.add(user)
    db.commit()
    return user


def login(http, **kw):
    return http.post("/api/v1/auth/login", json={"email": "rowan@consultant.example", "password": PASSWORD, **kw})


def enrol(http):
    first = login(http)
    assert first.status_code == 200 and first.json()["mfa_required"]
    headers = {"X-CSRF-Token": first.json()["csrf_token"]}
    secret = http.post("/api/v1/auth/mfa/enrol", headers=headers).json()["secret"]
    done = http.post("/api/v1/auth/mfa/verify", headers=headers, json={"code": pyotp.TOTP(secret).now()})
    assert done.status_code == 200, done.text
    return secret, done.json()["recovery_codes"], headers


def test_password_only_session_cannot_reach_data_until_mfa(http, person):
    first = login(http)
    cookie = first.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and re.search("samesite=strict", cookie, re.I)
    assert http.get("/api/v1/clients").json()["code"] == "mfa_enrolment_required"


def test_mfa_login_recovery_code_and_replay(http, person, db):
    secret, codes, _ = enrol(http)
    assert http.get("/api/v1/clients").status_code == 200
    http.cookies.clear()
    assert login(http).json()["code"] == "mfa_required"
    db.refresh(person)
    used = pyotp.TOTP(secret).at(person.mfa_last_step * 30)  # Not now(): a new code may have started since.
    assert login(http, code=used).status_code == 401  # The code used to enrol cannot be used again.
    assert login(http, code=codes[0]).status_code == 200
    http.cookies.clear()
    assert login(http, code=codes[0]).status_code == 401  # Recovery codes work once.


def test_lockout_and_no_account_disclosure(http, person):
    wrong = http.post("/api/v1/auth/login", json={"email": "rowan@consultant.example", "password": "nope"})
    unknown = http.post("/api/v1/auth/login", json={"email": "nobody@consultant.example", "password": "nope"})
    assert (wrong.status_code, wrong.json()["code"], wrong.json()["message"]) == (unknown.status_code, unknown.json()["code"], unknown.json()["message"])
    for _ in range(5):
        http.post("/api/v1/auth/login", json={"email": "rowan@consultant.example", "password": "nope"})
    assert login(http).status_code == 429


def test_logout_revokes_and_csrf_is_enforced(http, person):
    _, _, headers = enrol(http)
    assert http.post("/api/v1/clients", json={"name": "X", "synthetic": True}).json()["code"] == "csrf"
    assert http.post("/api/v1/auth/logout", headers=headers).status_code == 204
    http.cookies.clear()
    assert http.get("/api/v1/clients").status_code == 401


def test_idle_timeout(owner, db):
    db.query(m.UserSession).update({"last_seen_at": m.now() - timedelta(hours=2)})
    db.commit()
    owner.get("/clients", expect=401)


def test_revoked_session_stops_working(owner, db):
    sid = owner.get("/auth/sessions")[0]["id"]
    owner.call("DELETE", f"/auth/sessions/{sid}")
    owner.get("/clients", expect=401)


def test_every_route_needs_sign_in(http):
    """Walks the published contract, so a new route cannot forget authentication."""
    public = {"/api/v1/health/live", "/api/v1/health/ready", "/api/v1/auth/login", "/api/v1/auth/device/start", "/api/v1/auth/device/token", "/api/v1/auth/refresh", "/api/v1/integrations/callback"}
    checked = 0
    for path, item in http.app.openapi()["paths"].items():
        if path in public:
            continue
        for method in item:
            url = re.sub(r"\{(\w+)\}", lambda x: "1" if x.group(1) == "sequence" else "00000000-0000-0000-0000-000000000000", path)
            reply = http.request(method, url, json={} if method != "get" else None)
            assert reply.status_code == 401, f"{method} {path} gave {reply.status_code}"
            checked += 1
    assert checked > 350


def test_desktop_device_flow_rotates_and_detects_reuse(http, owner):
    begun = http.post("/api/v1/auth/device/start", json={"device_name": "Office PC"}).json()
    pending = http.post("/api/v1/auth/device/token", json={"device_code": begun["device_code"]})
    assert pending.status_code != 200
    owner.post("/auth/device/decide", {"user_code": begun["user_code"], "approve": True})
    tokens = http.post("/api/v1/auth/device/token", json={"device_code": begun["device_code"]}).json()
    bearer = lambda t: {"Authorization": f"Bearer {t}"}  # noqa: E731
    http.cookies.clear()
    assert http.get("/api/v1/clients", headers=bearer(tokens["access_token"])).status_code == 200
    assert http.post("/api/v1/auth/device/token", json={"device_code": begun["device_code"]}).status_code != 200
    fresh = http.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).json()
    assert http.get("/api/v1/clients", headers=bearer(tokens["access_token"])).status_code == 401
    assert http.get("/api/v1/clients", headers=bearer(fresh["access_token"])).status_code == 200


def test_readonly_and_member_limits(http, owner, db, world):
    from conftest import sign_in

    reader = sign_in(db, http, "readonly")
    owner.post(f"/auth/users/{reader.user.id}/access", {"client_id": world.a["id"]})
    assert len(reader.get("/clients")["items"]) == 1
    reader.post("/tasks", {"client_id": world.a["id"], "title": "x"}, expect=403)
    member = sign_in(db, http, "member")
    member.get("/ops/status", expect=403)
    member.post("/clients", {"name": "New", "synthetic": True}, expect=403)
