"""Every connection is set up in the app: nothing here needs a file or a terminal on the server."""

import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from stratum import models as m
from stratum.config import get_settings

SECRET = "synthetic-secret-value"  # noqa: S105
KEY = "sk-synthetic-key-0001"


def provider(owner, name="google"):
    return next(p for p in owner.get("/integrations") if p["provider"] == name)


def setup(owner, name="google", **kw):
    return owner.call("PUT", f"/integrations/{name}/setup", json={"client_id": "app-1", "client_secret": SECRET, **kw})


def state_of(url):
    return parse_qs(urlsplit(url).query)["state"][0]


def test_a_provider_is_set_up_in_the_app_and_its_secret_is_never_shown_or_stored_readably(owner, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "google_client_id", None)
    assert provider(owner)["configured"] is False
    setup(owner)
    p = provider(owner)
    assert (p["configured"], p["client_id"], p["source"]) == (True, "app-1", "app") and p["saved_at"]
    assert "client_id=app-1" in owner.post("/integrations/google/connect")["url"]
    everything = json.dumps(owner.get("/integrations")) + json.dumps([s.value for s in db.query(m.Setting)]) + json.dumps([a.details for a in db.query(m.AuditEvent)])
    assert SECRET not in everything
    assert db.query(m.AuditEvent).filter_by(event="integration.setup_saved").count() == 1


def test_the_secret_may_be_left_out_later_but_not_for_a_new_application(owner):
    assert "client_secret" in owner.call("PUT", "/integrations/google/setup", expect=422, json={"client_id": "app-1"})["field_errors"]
    setup(owner)
    owner.call("PUT", "/integrations/google/setup", json={"client_id": "app-1"})
    assert "client_secret" in owner.call("PUT", "/integrations/google/setup", expect=422, json={"client_id": "app-2"})["field_errors"]


def test_only_the_owner_can_set_up_or_remove_a_connection(db, http, owner):
    from conftest import sign_in

    other = sign_in(db, http, role="member")
    for method, path, body in (
        ("PUT", "/integrations/google/setup", {"client_id": "x", "client_secret": "y"}), ("DELETE", "/integrations/google/setup", None),
        ("PUT", "/ai/providers/openai/key", {"key": KEY}), ("DELETE", "/ai/providers/openai/key", None), ("PUT", "/ai/providers/local", {"url": "http://127.0.0.1:1"}),
    ):  # fmt: skip
        other.call(method, path, expect=403, **({"json": body} if body else {}))


def test_the_app_wins_over_the_server_file_and_removing_it_goes_back(owner, monkeypatch):
    from pydantic import SecretStr

    monkeypatch.setattr(get_settings(), "google_client_id", "from-file")
    monkeypatch.setattr(get_settings(), "google_client_secret", SecretStr("file-secret"))
    assert (provider(owner)["client_id"], provider(owner)["source"]) == ("from-file", "server")
    setup(owner)
    assert provider(owner)["client_id"] == "app-1"
    owner.call("DELETE", "/integrations/google/setup")
    assert (provider(owner)["client_id"], provider(owner)["source"]) == ("from-file", "server")


def test_a_different_application_needs_a_new_sign_in(owner, account, db):
    setup(owner)
    row = account()
    setup(owner, client_secret="rotated")
    db.refresh(row)
    assert row.status == "connected"
    setup(owner, client_id="app-2")
    db.refresh(row)
    assert row.status == "expired" and "Connect again" in row.last_error


def test_microsoft_uses_the_tenant_from_the_app(owner):
    setup(owner, "microsoft", tenant="consultant.example")
    assert "/consultant.example/oauth2/" in owner.post("/integrations/microsoft/connect")["url"]
    for bad in ("a/b", "x?y", "../common"):
        owner.call("PUT", "/integrations/microsoft/setup", expect=422, json={"client_id": "a", "client_secret": "b", "tenant": bad})


def test_a_rejected_secret_says_so_instead_of_asking_to_connect_again(owner, http, replay):
    setup(owner)
    replay(lambda r: httpx.Response(401, json={"error": "invalid_client"}))
    reply = http.get("/api/v1/integrations/callback", params={"state": state_of(owner.post("/integrations/google/connect")["url"]), "code": "c"}, follow_redirects=False)
    assert "did+not+accept+the+client+ID+and+secret" in reply.headers["location"]


def test_a_connection_started_in_the_windows_app_ends_on_a_page_that_needs_no_sign_in(owner, http, replay):
    setup(owner)
    replay(lambda r: httpx.Response(200, json={"access_token": "AT", "refresh_token": "RT", "scope": "", "emailAddress": "rowan@consultant.example"}))
    url = owner.post("/integrations/google/connect", {"scope_set": "read", "desktop": True})["url"]
    reply = http.get("/api/v1/integrations/callback", params={"state": state_of(url), "code": "c"}, follow_redirects=False)
    assert reply.status_code == 200 and "Return to the Stratum app" in reply.text and "AT" not in reply.text
    assert provider(owner)["accounts"][0]["status"] == "connected"
    again = http.get("/api/v1/integrations/callback", params={"state": state_of(url), "code": "c"}, follow_redirects=False)
    assert "expired" in again.text


def test_an_ai_key_is_checked_before_it_is_saved(owner, replay, db):
    seen = []

    def api(r):
        seen.append((r.method, str(r.url), r.headers.get("x-api-key") or r.headers.get("authorization"), r.content))
        return httpx.Response(200 if KEY in seen[-1][2] else 401, json={"data": []})

    replay(api)
    assert "key" in owner.call("PUT", "/ai/providers/anthropic/key", expect=422, json={"key": "wrong-key-000"})["field_errors"]
    assert not db.query(m.Setting).filter(m.Setting.key.like("connection:%")).count()
    for name in ("anthropic", "openai"):
        owner.call("PUT", f"/ai/providers/{name}/key", json={"key": f" {KEY}\n"})
    rows = {p["id"]: p for p in owner.get("/ai/providers")}
    assert rows["anthropic"]["configured"] and rows["openai"]["source"] == "app" and not rows["openai"]["ready"]
    assert {(s[0], s[1]) for s in seen} == {("GET", "https://api.anthropic.com/v1/models"), ("GET", "https://api.openai.com/v1/models")} and not any(s[3] for s in seen)
    assert KEY not in json.dumps(owner.get("/ai/providers")) + json.dumps([a.details for a in db.query(m.AuditEvent)])
    owner.call("DELETE", "/ai/providers/openai/key")
    assert not next(p for p in owner.get("/ai/providers") if p["id"] == "openai")["configured"]


def test_the_saved_ai_key_is_the_one_used(owner, replay):
    from stratum.ai import providers

    replay(lambda r: httpx.Response(200, json={}))
    owner.call("PUT", "/ai/providers/anthropic/key", json={"key": KEY})
    used = []
    with httpx.Client(transport=httpx.MockTransport(lambda r: used.append(r.headers["x-api-key"]) or httpx.Response(200, json={"content": [], "usage": {}}))) as c:
        providers.call("anthropic", "x", "s", "u", 5, c)
    assert used == [KEY]


def test_an_ai_key_is_not_saved_when_the_provider_cannot_be_reached(owner, replay):
    def down(r):
        raise httpx.ConnectError("no route")

    replay(down)
    assert "not saved" in owner.call("PUT", "/ai/providers/openai/key", expect=503, json={"key": KEY})["message"]


def test_ollama_can_be_moved_in_the_app_but_never_off_your_own_network(owner, ollama, monkeypatch):
    from stratum.ai import ollama as client

    monkeypatch.setattr(get_settings(), "ollama_url", "http://127.0.0.1:9")
    assert not client.available()
    owner.call("PUT", "/ai/providers/local", json={"url": ollama.url + "/"})
    assert client.available() and next(p for p in owner.get("/ai/providers") if p["id"] == "local")["url"] == ollama.url
    for bad in ("https://1.1.1.1", "http://169.254.169.254", "ftp://127.0.0.1", "http://user:pass@127.0.0.1:1", "http://127.0.0.1:9"):
        assert "url" in owner.call("PUT", "/ai/providers/local", expect=422, json={"url": bad})["field_errors"], bad
    owner.call("PUT", "/ai/providers/local", json={"url": None})
    assert not client.available()


def test_an_address_that_later_leads_outside_is_not_used(owner, ollama, monkeypatch):
    from stratum import connections
    from stratum.ai import ollama as client

    owner.call("PUT", "/ai/providers/local", json={"url": ollama.url})
    monkeypatch.setattr(connections, "own_network", lambda host: False)
    assert not client.available()


def model(db, name, **kw):
    from stratum.ai import registry

    registry.seed(db)
    db.flush()
    row = db.query(m.AiModel).filter_by(name=name).one()
    for k, v in {"licence_accepted": True, **kw}.items():
        setattr(row, k, v)
    db.commit()
    return row


def install(owner, work, row):
    job = owner.post(f"/ai/models/{row.id}/install")["job_id"]
    work()
    return owner.get(f"/ops/jobs/{job}")


def test_a_local_model_is_downloaded_from_the_app(owner, ollama, db, work):
    row = model(db, "gemma3:4b", licence_accepted=False)
    owner.call("POST", f"/ai/models/{row.id}/install", expect=409)
    row = model(db, "gemma3:4b")
    ollama.pull = [{"status": "pulling manifest"}, {"status": "pulling x", "digest": "a", "total": 100, "completed": 40}, {"status": "pulling x", "digest": "a", "total": 100, "completed": 100}, {"status": "success"}]
    assert install(owner, work, row)["status"] == "succeeded"
    assert ("/api/pull", {"model": "gemma3:4b", "stream": True}) in ollama.calls
    state = owner.get("/ai/models/installed")
    assert "gemma3:4b" in state["ollama"] and state["downloads"][0]["done"] == state["downloads"][0]["total"] == 100


def test_a_failed_model_download_is_reported(owner, ollama, db, work):
    ollama.pull = [{"status": "pulling manifest"}, {"error": "pull model manifest: file does not exist"}]
    job = install(owner, work, model(db, "gemma3:4b"))
    assert job["status"] in ("failed", "dead") and "could not find" in job["error"]


@pytest.mark.parametrize("name", ["gpt-oss:120b-cloud", "glm:cloud", "evil.example/a/b", "../x"])
def test_models_that_run_or_come_from_elsewhere_are_not_downloaded(owner, db, name):
    row = m.AiModel(provider="ollama", name=name, capabilities=["chat"], context_tokens=8192, licence="x", licence_accepted=True)
    db.add(row)
    db.commit()
    owner.call("POST", f"/ai/models/{row.id}/install", expect=409)


@pytest.fixture
def speech(replay, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "whisper_model_dir", tmp_path)
    files = {"config.json": b"{}", "tokenizer.json": b"{}", "vocabulary.txt": b"a", "model.bin": b"weights" * 1000}
    state = {"digest": hashlib.sha256(files["model.bin"]).hexdigest(), "to": "https://us.aws.cdn.hf.co/x", "folder": tmp_path}

    def hub(r):
        name = r.url.path.rsplit("/", 1)[-1]
        if r.url.host == "huggingface.co" and name == "model.bin":
            return httpx.Response(302, headers={"location": state["to"], "x-linked-etag": f'"{state["digest"]}"'})
        return httpx.Response(200, content=files["model.bin" if name == "x" else name])

    replay(hub)
    return state


def test_a_speech_model_is_downloaded_and_checked(owner, db, work, speech):
    assert install(owner, work, model(db, "small"))["status"] == "succeeded"
    assert (speech["folder"] / "small" / "model.bin").stat().st_size == 7000 and not list(speech["folder"].rglob("*.part"))
    assert owner.get("/ai/models/installed")["whisper"] == ["small"]


@pytest.mark.parametrize("change", [{"digest": "0" * 64}, {"to": "https://evil.example/x"}, {"to": "http://us.aws.cdn.hf.co/x"}])
def test_a_damaged_or_diverted_speech_model_is_not_installed(owner, db, work, speech, change):
    speech.update(change)
    assert install(owner, work, model(db, "small"))["status"] in ("failed", "dead", "queued")
    assert owner.get("/ai/models/installed")["whisper"] == []


def test_the_speech_model_marked_use_first_is_used(owner, db):
    from stratum.ai import registry

    assert registry.speech_model(db) == get_settings().whisper_model
    model(db, "medium", enabled=True, preferred=True)
    assert registry.speech_model(db) == "medium"


def test_the_recording_for_the_speech_test_is_added_in_the_app(owner, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    assert owner.get("/ai/models/installed")["recording"] is False
    owner.call("POST", "/ai/benchmarks/recording", expect=422, files={"file": ("a.wav", b"not audio")})
    owner.call("POST", "/ai/benchmarks/recording", files={"file": ("a.wav", b"RIFF\x00\x00\x00\x00WAVEfmt ")})
    assert owner.get("/ai/models/installed")["recording"] is True and (tmp_path / "benchmark" / "speech.wav").is_file()
