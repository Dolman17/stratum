"""Email and calendar synchronisation with replayed Google replies (gate A02)."""

import base64
import json
import uuid
from email.message import EmailMessage
from urllib.parse import parse_qs

import httpx
import pytest
from stratum import models as m
from stratum.jobs import enqueue


def eml(mid, sender, subject, body, to="rowan@consultant.example", attach=None):
    e = EmailMessage()
    e["From"], e["To"], e["Subject"], e["Message-ID"] = sender, to, subject, f"<{mid}@mail.example>"
    e.set_content(body)
    if attach:
        e.add_attachment(attach, maintype="text", subtype="plain", filename="notes.txt")
    return base64.urlsafe_b64encode(e.as_bytes()).decode().rstrip("=")


class Gmail:
    def __init__(self):
        self.messages, self.history, self.sent, self.log = {}, [], [], []
        self.expired, self.send_reply, self.position = False, None, 100
        self.events, self.token_expired = [], False

    def add(self, mid, *a, thread=None, **kw):
        self.messages[mid] = {"id": mid, "threadId": thread or f"t-{mid}", "labelIds": ["INBOX"], "internalDate": "1767225600000", "raw": eml(mid, *a, **kw)}
        self.position += 1
        self.history.append(mid)

    def __call__(self, r: httpx.Request) -> httpx.Response:
        path, q = r.url.path, r.url.params
        self.log.append((r.method, path))
        ok = lambda body, code=200: httpx.Response(code, json=body)  # noqa: E731
        if "oauth2" in r.url.host:
            return ok({"access_token": "AT2", "expires_in": 3600})
        if path.endswith("/profile"):
            return ok({"emailAddress": "rowan@consultant.example", "historyId": str(self.position)})
        if path.endswith("/messages/send"):
            raw = json.loads(r.content)["raw"]
            result = self.send_reply(self, raw) if self.send_reply else None
            if result is not None:
                return result
            self.sent.append(base64.urlsafe_b64decode(raw + "=="))
            return ok({"id": f"sent-{len(self.sent)}", "threadId": "t"})
        if path.endswith("/history"):
            if self.expired:
                return ok({"error": {"code": 404}}, 404)
            return ok({"history": [{"messagesAdded": [{"message": {"id": i, "labelIds": ["INBOX"]}}]} for i in self.history], "historyId": str(self.position)})
        if path.endswith("/messages"):
            if "rfc822msgid" in q.get("q", ""):
                want = q["q"].split("rfc822msgid:")[1].split()[0]
                return ok({"messages": [{"id": "found"}] if any(want.encode() in s for s in self.sent) else []})
            return ok({"messages": [{"id": i} for i in self.messages]})
        if "/calendar/" in path:
            if q.get("syncToken") and self.token_expired:
                return ok({}, 410)
            return ok({"items": self.events, "nextSyncToken": "next", "timeZone": "Europe/London"})
        return ok(self.messages[path.rsplit("/", 1)[-1]])


@pytest.fixture
def gmail(replay):
    g = Gmail()
    replay(g)
    return g


@pytest.fixture
def sync(db, account, work):
    row = account()

    def run(kind="sync.gmail"):
        enqueue(db, kind, {"account_id": str(row.id)})
        db.commit()
        work("ingestion")
        db.expire_all()

    run.account = row
    return run


def test_import_is_idempotent_and_files_only_exact_contacts(gmail, sync, owner, world, db):
    owner.post("/contacts", {"client_id": world.a["id"], "name": "Mara", "email": "Mara@aldermill.example"})
    gmail.add("m1", "Mara <mara@aldermill.example>", "Lateness", "Can you help?", attach=b"attached notes")
    gmail.add("m2", "someone@birchlane.example", "Rota", "Hello")
    gmail.add("m3", "stranger@gmail.com", "Hi", "Hello")
    sync()
    sync()
    assert db.query(m.EmailMessage).count() == 3
    rows = {e["subject"]: e for e in owner.get("/intake")["items"]}
    assert rows["Lateness"]["client_id"] == world.a["id"] and rows["Lateness"]["match_status"] == "confirmed"
    assert rows["Rota"]["client_id"] is None and rows["Rota"]["match_status"] == "suggested"
    assert rows["Hi"]["match_status"] == "unmatched"
    thread = owner.get(f"/intake/{rows['Lateness']['id']}/thread")
    assert thread["attachments"][0]["filename"] == "notes.txt" and "Can you help?" in thread["messages"][0]["body_text"]
    original = owner.call("GET", f"/source-versions/{thread['messages'][0]['source_version_id']}/content").content
    assert b"Message-ID: <m1@mail.example>" in original


def test_ambiguous_match_waits_for_a_person(gmail, sync, owner, world):
    for c in (world.a, world.b):
        owner.post("/contacts", {"client_id": c["id"], "name": "Shared", "email": "shared@adviser.example"})
    gmail.add("m1", "shared@adviser.example", "Which client?", "Hello")
    sync()
    row = owner.get("/intake")["items"][0]
    assert row["match_status"] == "ambiguous" and row["client_id"] is None and len(row["match_candidates"]) == 2
    done = owner.post(f"/intake/{row['id']}/client", {"client_id": world.b["id"]}, version=row["version"])
    assert done["client_id"] == world.b["id"]
    assert owner.get(f"/sources?client_id={world.b['id']}")["items"] and not owner.get(f"/sources?client_id={world.a['id']}")["items"]


def test_expired_history_recovers_without_duplicates(gmail, sync, owner, db):
    gmail.add("m1", "x@y.example", "One", "1")
    sync()
    gmail.add("m2", "x@y.example", "Two", "2")
    gmail.expired = True
    sync()
    assert db.query(m.EmailMessage).count() == 2
    run = db.query(m.SyncRun).order_by(m.SyncRun.created_at.desc()).first()
    assert run.status == "succeeded" and run.stats["recovered_cursor"] is True


def test_intake_converts_to_matter_with_its_sources(gmail, sync, owner, world):
    owner.post("/contacts", {"client_id": world.a["id"], "name": "Mara", "email": "mara@aldermill.example"})
    gmail.add("m1", "mara@aldermill.example", "Lateness", "Help", attach=b"notes")
    sync()
    row = owner.get("/intake")["items"][0]
    out = owner.post(f"/intake/{row['id']}/convert", {"type": "advisory", "title": "Lateness", "question": "What can we do?"})
    mid = out["matter"]["id"]
    assert out["advice"]["question"] == "What can we do?"
    assert {s["kind"] for s in owner.get(f"/sources?matter_id={mid}")["items"]} == {"email", "attachment"}
    owner.post(f"/intake/{row['id']}/client", {"client_id": world.b["id"]}, version=owner.get(f"/intake/{row['id']}")["version"], expect=409)


def draft(owner, world):
    row = owner.post("/drafts", {"client_id": world.a["id"], "recipients": ["Mara@aldermill.example"], "subject": "Re: Lateness", "body": "Please check the policy."})
    approval = owner.post(f"/drafts/{row['id']}/request-approval", version=row["version"])
    return row["id"], approval


def test_send_needs_exact_approval_and_sends_once(gmail, account, owner, world, work, db):
    account()
    did, approval = draft(owner, world)
    assert approval["summary"]["to"] == ["mara@aldermill.example"] and approval["summary"]["from"] == "rowan@consultant.example"
    owner.post(f"/approvals/{approval['id']}/execute", expect=409)
    owner.post(f"/approvals/{approval['id']}/decide", {"approve": True, "payload_hash": "0" * 64}, expect=409)
    owner.approve(approval)
    owner.post(f"/approvals/{approval['id']}/execute")
    owner.post(f"/approvals/{approval['id']}/execute", expect=409)
    work()
    work(due=True)
    assert len(gmail.sent) == 1 and b"Please check the policy." in gmail.sent[0]
    assert owner.get(f"/drafts/{did}")["status"] == "sent"


def test_edit_after_approval_voids_it(gmail, account, owner, world, work):
    account()
    did, approval = draft(owner, world)
    owner.approve(approval)
    row = owner.get(f"/drafts/{did}")
    changed = owner.patch(f"/drafts/{did}", {"body": "Different"}, row["version"])
    assert changed["status"] == "draft" and changed["approval_id"] is None
    owner.post(f"/approvals/{approval['id']}/execute", expect=409)
    work()
    assert gmail.sent == []


def test_lost_reply_is_checked_not_resent(gmail, account, owner, world, work):
    account()

    def lost(g, raw):
        g.sent.append(base64.urlsafe_b64decode(raw + "=="))
        g.send_reply = None
        raise httpx.ReadTimeout("lost")

    gmail.send_reply = lost
    did, approval = draft(owner, world)
    owner.approve(approval)
    owner.post(f"/approvals/{approval['id']}/execute")
    work()
    work(due=True)
    assert len(gmail.sent) == 1 and owner.get(f"/drafts/{did}")["status"] == "sent"


def test_unconfirmed_send_stays_uncertain_until_a_person_decides(gmail, account, owner, world, work):
    account()

    def vanish(g, raw):
        g.send_reply = None
        raise httpx.ReadTimeout("lost")

    gmail.send_reply = vanish
    did, approval = draft(owner, world)
    owner.approve(approval)
    owner.post(f"/approvals/{approval['id']}/execute")
    work()
    work(due=True)
    assert gmail.sent == [] and owner.get(f"/drafts/{did}")["status"] == "uncertain"
    owner.post(f"/drafts/{did}/resolve", {"resend": True})
    work()
    assert len(gmail.sent) == 1 and owner.get(f"/drafts/{did}")["status"] == "sent"


def test_calendar_moves_cancellations_and_expired_token(gmail, sync, owner, world, db):
    event = {"id": "e1", "summary": "Review", "start": {"dateTime": "2026-10-23T09:00:00+01:00", "timeZone": "Europe/London"}, "end": {"dateTime": "2026-10-23T10:00:00+01:00"}, "location": "https://teams.microsoft.com/l/meetup-join/abc"}
    gmail.events = [event]
    sync("sync.calendar")
    e = db.query(m.CalendarEvent).one()
    assert e.starts_at.isoformat() == "2026-10-23T08:00:00+00:00" and e.join_url.startswith("https://teams.")
    meeting = owner.post(f"/calendar-events/{e.id}/meeting", {"client_id": world.a["id"]})
    gmail.token_expired = True
    gmail.events = [{**event, "start": {"dateTime": "2026-10-30T09:00:00Z", "timeZone": "Europe/London"}, "end": {"dateTime": "2026-10-30T10:00:00Z"}}]
    sync("sync.calendar")
    assert owner.get(f"/meetings/{meeting['id']}")["starts_at"].startswith("2026-10-30T09:00")
    gmail.events = [{"id": "e1", "status": "cancelled"}]
    gmail.token_expired = False
    sync("sync.calendar")
    assert owner.get(f"/meetings/{meeting['id']}")["status"] == "cancelled"


def test_oauth_connects_once_with_pkce_and_disconnect_forgets_tokens(gmail, owner, http, db):
    url = httpx.URL(owner.post("/integrations/google/connect", {"scope_set": "read"})["url"])
    q = parse_qs(url.query.decode())
    assert q["code_challenge_method"] == ["S256"] and q["redirect_uri"] == ["https://stratum.test/api/v1/integrations/callback"] and "gmail.send" not in q["scope"][0]
    back = http.get(f"/api/v1/integrations/callback?state={q['state'][0]}&code=abc", follow_redirects=False)
    assert back.status_code == 303 and "connected=google" in back.headers["location"], back.headers["location"]
    again = http.get(f"/api/v1/integrations/callback?state={q['state'][0]}&code=abc", follow_redirects=False)
    assert "error" in again.headers["location"]
    row = db.query(m.IntegrationAccount).one()
    assert b"AT2" not in row.token
    shown = owner.get("/integrations")
    assert "AT2" not in str(shown)
    owner.post(f"/integrations/accounts/{row.id}/disconnect")
    db.expire_all()
    assert db.get(m.IntegrationAccount, row.id).token is None


def test_expired_connection_is_visible(replay, sync, owner, db):
    replay(lambda r: httpx.Response(401, json={}))
    sync()
    row = next(p for p in owner.get("/integrations") if p["provider"] == "google")["accounts"][0]
    assert row["status"] == "expired" and row["last_error"]
    assert uuid.UUID(row["id"])


def test_an_erased_thread_stays_empty_but_a_new_reply_is_shown(gmail, sync, owner, world, db):
    owner.post("/contacts", {"client_id": world.a["id"], "name": "Mara", "email": "mara@aldermill.example"})
    gmail.add("m1", "Mara <mara@aldermill.example>", "Lateness", "Can you help with turnstone?", thread="t-1", attach=b"attached turnstone notes")
    sync()
    row = owner.get("/intake")["items"][0]
    owner.post(f"/intake/{row['id']}/archive", version=row["version"])
    a = owner.post("/ops/erase/request", {"kind": "intake", "id": row["id"]})
    assert a["summary"]["removed"]["Email threads"] == 1 and "Lateness" in a["summary"]["files"]
    owner.approve(a)
    owner.post(f"/approvals/{a['id']}/execute")
    gmail.expired = True  # Google lists every message again.
    sync()
    assert owner.get("/intake")["items"] == []
    assert owner.post("/ops/subject-access", {"client_id": world.a["id"], "names": ["Lateness", "turnstone", "aldermill"]}) == [x for x in owner.post("/ops/subject-access", {"client_id": world.a["id"], "names": ["aldermill"]}) if x["kind"] in ("clients", "contacts")]
    gmail.add("m2", "Mara <mara@aldermill.example>", "Re: Lateness", "One more question", thread="t-1")
    sync()
    back = owner.get("/intake")["items"]
    assert [x["subject"] for x in back] == ["Re: Lateness"] and back[0]["status"] == "new"
    assert "turnstone" not in str(owner.get(f"/intake/{row['id']}/thread"))


def test_a_thread_waits_to_be_assessed_until_somebody_decides(gmail, sync, owner, world):
    def waiting():
        rows = owner.get("/intake?status=new,triaged")["items"]
        assert owner.get("/my-day")["new_intake"] == len(rows)
        return [r["subject"] for r in rows]

    now = lambda: owner.get(f"/intake/{eid}")  # noqa: E731
    gmail.add("m1", "x@y.example", "Lateness", "Help", thread="t")
    sync()
    eid = owner.get("/intake")["items"][0]["id"]
    owner.post(f"/intake/{eid}/client", {"client_id": world.a["id"]}, version=now()["version"])
    assert waiting() == ["Lateness"]  # Its client is known, and nothing is decided.
    matter = owner.post(f"/intake/{eid}/convert", {"type": "advisory", "title": "Lateness"})["matter"]
    assert waiting() == []
    gmail.add("m2", "x@y.example", "Re: Lateness", "It is urgent", thread="t")
    sync()
    assert waiting() == ["Lateness"]  # A new message in a filed thread is not hidden.
    owner.call("PATCH", f"/intake/{eid}", json={"status": "linked"}, version=now()["version"])
    assert waiting() == []
    owner.call("DELETE", f"/intake/{eid}/matters/{matter['id']}")
    assert waiting() == ["Lateness"]
    draft = owner.post("/drafts", {"client_id": world.a["id"], "email_id": eid, "recipients": ["x@y.example"], "subject": "Re: Lateness", "body": "Yes"})
    assert waiting() == []
    owner.post(f"/drafts/{draft['id']}/archive", version=draft["version"])
    assert waiting() == ["Lateness"]
    owner.call("PATCH", f"/intake/{eid}", json={"status": "closed"}, version=now()["version"])
    assert waiting() == []
