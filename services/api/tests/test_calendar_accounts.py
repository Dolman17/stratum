"""Calendar accounts: personal Microsoft and calendar-only Google sign-in, lists of calendars, and no harm to email or Teams.

Provider replies are replayed. No test here reaches Microsoft or Google."""

import json
from datetime import date, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from stratum import models as m
from stratum.jobs import enqueue

GOOGLE = "https://www.googleapis.com/auth/"
LISTS, EVENTS = GOOGLE + "calendar.calendarlist.readonly", GOOGLE + "calendar.events.readonly"
PERSONAL = "microsoft_calendar"


def provider(owner, name):
    return next(p for p in owner.get("/integrations") if p["provider"] == name)


def setup(owner, name=PERSONAL, expect=None, **kw):
    return owner.call("PUT", f"/integrations/{name}/setup", expect=expect, json={"client_id": "personal-app", "client_secret": "synthetic", **kw})


def connect(owner, http, name, scope_set):
    url = owner.post(f"/integrations/{name}/connect", {"scope_set": scope_set})["url"]
    q = parse_qs(urlsplit(url).query)
    reply = http.get("/api/v1/integrations/callback", params={"state": q["state"][0], "code": "c"}, follow_redirects=False)
    return url, q["scope"][0].split(), reply.headers["location"]


class Provider:
    """Answers for one Google or Microsoft account."""

    def __init__(self, scope, email="rowan@home.example"):
        self.scope, self.email, self.log = scope, email, []
        self.google = [{"id": email, "summary": "Rowan", "primary": True, "accessRole": "owner", "timeZone": "Europe/London", "backgroundColor": "#9fe1e7"},
                       {"id": "family@group", "summary": "Family", "summaryOverride": "Home", "accessRole": "writer"}]  # fmt: skip
        self.pages = [[{"id": "c1", "name": "Calendar", "isDefaultCalendar": True, "canEdit": True, "hexColor": "", "owner": {"address": email}}],
                      [{"id": "c2", "name": "UK holidays", "isDefaultCalendar": False, "canEdit": False, "hexColor": "#abcdef", "owner": {"address": "holidays@example"}}]]  # fmt: skip
        self.next_host, self.fail = "https://graph.microsoft.com", None

    def __call__(self, r):
        path, q = r.url.path, r.url.params
        self.log.append((r.url.host, path))
        ok = lambda body: httpx.Response(200, json=body)  # noqa: E731
        if path.endswith("/token"):
            return ok({"access_token": "AT", "refresh_token": "RT", "expires_in": 3600, "scope": self.scope})
        if path.endswith("/profile"):
            return ok({"emailAddress": self.email, "historyId": "1"}) if "gmail.readonly" in self.scope else httpx.Response(403, json={})
        if self.fail:
            return httpx.Response(self.fail, json={})
        if path.endswith("/calendarList/primary"):
            return ok(self.google[0])
        if path.endswith("/calendarList"):
            page = int(q.get("pageToken") or 0)
            return ok({"items": self.google[page : page + 1], **({"nextPageToken": str(page + 1)} if page + 1 < len(self.google) else {})})
        if path.endswith("/me"):
            return ok({"id": "x", "mail": None, "userPrincipalName": self.email})
        if path.endswith("/me/calendars"):
            page = int(q.get("$skip") or 0)
            more = {"@odata.nextLink": f"{self.next_host}/v1.0/me/calendars?$skip={page + 1}"} if page + 1 < len(self.pages) else {}
            return ok({"value": self.pages[page], **more})
        return ok({"items": [], "messages": [], "value": [], "nextSyncToken": "n"})


# --- Sign-in ----------------------------------------------------------------------------------------------------
def test_a_personal_microsoft_calendar_connects_without_touching_teams(owner, http, replay, account, db, work):
    teams = account("microsoft")
    setup(owner)
    replay(Provider("User.Read https://graph.microsoft.com/Calendars.Read"))
    url, scopes, back = connect(owner, http, PERSONAL, "calendar")
    assert "connected=microsoft_calendar" in back, back
    assert "/consumers/oauth2/" in url and "client_id=personal-app" in url
    assert scopes == ["offline_access", "User.Read", "Calendars.Read"]
    shown = provider(owner, PERSONAL)["accounts"]
    assert [a["external_account"] for a in shown] == ["rowan@home.example"]
    assert shown[0]["capabilities"] == {"calendar_read": True, "calendar_list": True, "calendar_write": False}
    assert [a["id"] for a in provider(owner, "microsoft")["accounts"]] == [str(teams.id)]
    db.refresh(teams)
    assert teams.status == "connected" and teams.application is None
    url = owner.post("/integrations/microsoft/connect")["url"]
    assert "/organizations/oauth2/" in url and "client_id=mid" in url and "Calendars" not in url


def test_changing_one_microsoft_application_leaves_the_other_connected(owner, http, replay, account, db):
    teams = account("microsoft")
    setup(owner)
    replay(Provider("Calendars.Read"))
    connect(owner, http, PERSONAL, "calendar")
    home = db.query(m.IntegrationAccount).filter_by(application=PERSONAL).one()
    setup(owner, client_id="another")
    db.refresh(teams)
    db.refresh(home)
    assert (teams.status, home.status) == ("connected", "expired")
    home.status = "connected"
    db.commit()
    setup(owner, "microsoft", tenant="consultant.example")
    db.refresh(teams)
    db.refresh(home)
    assert (teams.status, home.status) == ("expired", "connected")
    owner.call("DELETE", f"/integrations/{PERSONAL}/setup")
    db.refresh(home)
    assert home.status == "expired" and provider(owner, PERSONAL)["configured"] is False


def test_the_personal_token_is_renewed_with_its_own_application(owner, http, replay, db, work):
    setup(owner)
    calls = Provider("Calendars.Read")
    replay(calls)
    connect(owner, http, PERSONAL, "calendar")
    row = db.query(m.IntegrationAccount).one()
    row.token_expires_at = m.now() - timedelta(minutes=1)
    db.commit()
    work()
    tokens = [p for h, p in calls.log if p.endswith("/token")]
    assert len(tokens) == 2 and all(p.startswith("/consumers/") for p in tokens)


def test_an_account_already_used_for_teams_is_not_taken_over(owner, http, replay, account, db):
    teams = account("microsoft")
    setup(owner)
    replay(Provider("Calendars.Read", "rowan@consultant.example"))
    _, _, back = connect(owner, http, PERSONAL, "calendar")
    assert "error=" in back and "in+use+by+another+connection" in back
    db.refresh(teams)
    assert teams.status == "connected" and teams.capabilities["transcripts_read"] and db.query(m.IntegrationAccount).count() == 1


def test_a_calendar_only_google_account_is_never_asked_for_gmail(owner, http, replay, db, work):
    calls = Provider(f"{EVENTS} {LISTS}")
    replay(calls)
    _, scopes, back = connect(owner, http, "google", "calendar")
    assert "connected=google" in back, back
    assert scopes == [EVENTS, LISTS]
    work()
    row = provider(owner, "google")["accounts"][0]
    assert row["external_account"] == "rowan@home.example" and row["status"] == "connected"
    assert row["capabilities"] == {"mail_read": False, "mail_send": False, "calendar_read": True, "calendar_list": True, "calendar_write": False}
    assert not any("gmail" in host for host, _ in calls.log)


def test_the_existing_google_permission_sets_are_unchanged(owner):
    sets = provider(owner, "google")["scope_sets"]
    assert sets["read"] == [GOOGLE + "gmail.readonly", EVENTS] and sets["send"] == [GOOGLE + "gmail.send"]
    assert provider(owner, "microsoft")["scope_sets"] == {"read": ["offline_access", "User.Read", "OnlineMeetings.Read", "OnlineMeetingTranscript.Read.All"]}


# --- Email keeps working ----------------------------------------------------------------------------------------
@pytest.fixture
def letter(owner, world):
    row = owner.post("/drafts", {"client_id": world.a["id"], "subject": "Next steps", "body": "Hello", "recipients": ["mara@aldermill.example"]})
    return lambda **kw: owner.post(f"/drafts/{row['id']}/request-approval", version=row["version"], **kw)


def test_a_failed_calendar_sync_does_not_stop_email(owner, account, replay, db, work, letter):
    row = account()
    replay(lambda r: httpx.Response(400, json={}))
    enqueue(db, "sync.calendar", {"account_id": str(row.id)})
    db.commit()
    work()
    db.refresh(row)
    assert row.status == "error"
    assert letter()["summary"]["from"] == "rowan@consultant.example"


def test_email_is_not_sent_from_a_calendar_only_account(owner, account, db, letter):
    home = account(mail_read=False, mail_send=False)
    home.external_account, home.created_at = "rowan@home.example", m.now() - timedelta(days=9)
    db.commit()
    assert letter(expect=409)["code"] == "permission_missing"
    account()
    assert letter()["summary"]["from"] == "rowan@consultant.example"


# --- Lists of calendars -----------------------------------------------------------------------------------------
def test_google_calendars_are_listed_page_by_page_and_kept_when_they_disappear(owner, http, replay, db, work):
    calls = Provider(f"{EVENTS} {LISTS}")
    replay(calls)
    connect(owner, http, "google", "calendar")
    work()
    rows = owner.get("/calendars")
    assert [(c["name"], c["access"], c["is_primary"], c["missing_since"]) for c in rows] == [("Rowan", "owner", True, None), ("Home", "writer", False, None)]
    first = rows[1]["id"]
    account_id = rows[0]["account_id"]
    gone = calls.google.pop()
    owner.post(f"/integrations/accounts/{account_id}/sync")
    work()
    assert owner.get("/calendars")[1]["missing_since"]
    calls.google.append(gone)
    owner.post(f"/integrations/accounts/{account_id}/sync")
    work()
    again = owner.get("/calendars")[1]
    assert again["id"] == first and again["missing_since"] is None


def test_microsoft_calendars_are_listed_across_pages(owner, http, replay, work):
    setup(owner)
    replay(Provider("Calendars.Read"))
    connect(owner, http, PERSONAL, "calendar")
    work()
    assert [(c["name"], c["access"], c["is_primary"], c["colour"]) for c in owner.get("/calendars")] == [("Calendar", "owner", True, None), ("UK holidays", "reader", False, "#abcdef")]


@pytest.mark.parametrize("fault", ["page", "outage"])
def test_an_incomplete_list_never_marks_a_calendar_as_missing(owner, http, replay, db, work, fault):
    setup(owner)
    calls = Provider("Calendars.Read")
    replay(calls)
    connect(owner, http, PERSONAL, "calendar")
    work()
    if fault == "page":
        calls.next_host = "https://elsewhere.example"
    else:
        calls.fail = 503
    owner.post(f"/integrations/accounts/{owner.get('/calendars')[0]['account_id']}/sync")
    work()
    assert [c["missing_since"] for c in owner.get("/calendars")] == [None, None]
    assert all(host != "elsewhere.example" for host, _ in calls.log)
    assert db.query(m.SyncRun).filter_by(stream="calendars", status="failed").count() == 1


def test_only_the_owner_sees_the_calendars(db, http, owner):
    from conftest import sign_in

    sign_in(db, http, "member").get("/calendars", expect=403)


# --- Teams ------------------------------------------------------------------------------------------------------
def test_teams_transcripts_beyond_the_first_page_are_read_once(replay, account, db):
    from stratum.integrations import microsoft, sync

    asked = []

    def graph(r):
        asked.append(str(r.url))
        assert len(asked) < 5, "The first page was requested again and again"
        if "skiptoken" in str(r.url):
            return httpx.Response(200, json={"value": [{"id": "T2"}]})
        return httpx.Response(200, json={"value": [{"id": "T1"}], "@odata.nextLink": "https://graph.microsoft.com/v1.0/next?$skiptoken=2"})

    replay(graph)
    assert [t["id"] for t in microsoft.transcripts(sync.api_for(db, account("microsoft")), "M1")] == ["T1", "T2"]


# --- Secrets that end -------------------------------------------------------------------------------------------
def test_a_client_secret_that_is_about_to_end_is_mentioned_once_in_each_phase(owner, db, work):
    from stratum.services.clock import today

    def remind():
        enqueue(db, "notify.reminders")
        db.commit()
        work()
        return db.query(m.Notification).filter_by(kind="connection").count()

    setup(owner, secret_expires_on=str(today() + timedelta(days=90)))
    assert remind() == 0
    setup(owner, client_secret=None, secret_expires_on=str(today() + timedelta(days=20)))
    assert (remind(), remind()) == (1, 1)
    owner.call("PUT", f"/integrations/{PERSONAL}/setup", json={"client_id": "personal-app"})
    assert provider(owner, PERSONAL)["secret_expires_on"] == str(today() + timedelta(days=20)), "Leaving the date out keeps it"
    setup(owner, secret_expires_on=str(date(2026, 1, 1)))
    assert remind() == 2
    assert "synthetic" not in json.dumps([s.value for s in db.query(m.Setting)])


# --- Going back a version ---------------------------------------------------------------------------------------
def test_the_older_version_keeps_other_accounts_and_cannot_use_a_personal_one(db, account):
    from alembic import command
    from alembic.config import Config
    from conftest import ROOT
    from sqlalchemy import text

    config = Config()
    config.set_main_option("script_location", str(ROOT / "services/api/migrations"))
    account()
    home = account("microsoft")
    home.application = PERSONAL
    db.add(m.Calendar(account_id=home.id, external_id="c1", name="Calendar", access="owner"))
    db.commit()
    command.downgrade(config, "0003")
    try:
        rows = {r.provider: r for r in db.execute(text("SELECT provider, status, token IS NOT NULL AS usable FROM integration_accounts"))}
        db.commit()
    finally:
        command.upgrade(config, "head")
    assert (rows["google"].status, rows["google"].usable) == ("connected", True)
    assert (rows["microsoft"].status, rows["microsoft"].usable) == ("disconnected", False)
