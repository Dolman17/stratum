"""Reading events from Google and Microsoft calendars. Both are simulated, with made-up events, and keep their state between calls."""

import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote

import httpx
import pytest
from stratum import models as m
from stratum.jobs import enqueue

PERSONAL = "microsoft_calendar"
ME = "rowan@consultant.example"
NOON = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)


def iso(t):
    return t.isoformat().replace("+00:00", "Z")


class Calendars:
    """A provider with calendars. Google and Microsoft addresses are both answered from the same store."""

    def __init__(self):
        self.store, self.log, self.fault = {}, [], {}
        self.changes, self.expired, self.page = [], False, 100

    def put(self, cal, id_, days=1, **kw):
        start = NOON + timedelta(days=days)
        event = {"id": id_, "title": id_, "start": start, "end": start + timedelta(hours=1), "gone": False, "raw": {}, **kw}
        self.store.setdefault(cal, {})[id_] = event
        self.changes.append((cal, id_))
        return event

    def remove(self, cal, id_, forget=False):
        self.store[cal][id_]["gone"] = True
        if forget:
            del self.store[cal][id_]
        else:
            self.changes.append((cal, id_))

    def google(self, e):
        if e["gone"]:
            return {"id": e["id"], "status": "cancelled"}
        return {"id": e["id"], "summary": e["title"], "etag": f'"{len(self.changes)}"', "iCalUID": f"{e['id']}@uid", "start": {"dateTime": iso(e["start"])}, "end": {"dateTime": iso(e["end"])}, **e["raw"]}

    def microsoft(self, e):
        at = lambda t: {"dateTime": t.strftime("%Y-%m-%dT%H:%M:%S.0000000"), "timeZone": "UTC"}  # noqa: E731
        return {"id": e["id"], "subject": e["title"], "changeKey": str(len(self.changes)), "iCalUId": f"{e['id']}@uid", "start": at(e["start"]), "end": at(e["end"]), "isAllDay": False, "isCancelled": e["gone"],
                "showAs": "busy", "sensitivity": "normal", "body": {"contentType": "text", "content": "notes"}, "responseStatus": {"response": "organizer"}, **e["raw"]}  # fmt: skip

    def __call__(self, r):
        path, q = unquote(r.url.raw_path.decode().split("?")[0]), r.url.params
        self.log.append((r.method, r.url.host, path, dict(q), dict(r.headers)))
        ok = lambda body, code=200: httpx.Response(code, json=body)  # noqa: E731
        mine = "graph" in r.url.host
        parts = path.split("/calendars/", 1)[1].split("/")
        cal, rest = parts[0], parts[1:]
        if cal == "primary":
            cal = ME
        if code := self.fault.get(cal):
            return ok({}, code)
        events = self.store.get(cal, {})
        shape = self.microsoft if mine else self.google
        if len(rest) == 2:
            if code := self.fault.get(rest[1]):
                return ok({}, code)
            e = events.get(rest[1])
            return ok(shape(e)) if e and not (mine and e["gone"]) else ok({}, 404)
        if q.get("syncToken"):
            if self.expired:
                return ok({}, 410)
            ids = dict.fromkeys(i for c, i in self.changes[int(q["syncToken"]) :] if c == cal)
            return ok({"items": [shape(events[i]) for i in ids if i in events], "nextSyncToken": str(len(self.changes))})
        a, b = (datetime.fromisoformat(q[k]) for k in (("startDateTime", "endDateTime") if mine else ("timeMin", "timeMax")))
        rows = [shape(e) for e in events.values() if not e["gone"] and e["end"] > a and e["start"] < b]
        n = int(q.get("$skip") or q.get("pageToken") or 0)
        more = n + self.page < len(rows)
        if mine:
            link = str(r.url.copy_merge_params({"$skip": str(n + self.page)}))
            return ok({"value": rows[n : n + self.page], **({"@odata.nextLink": link} if more else {})})
        return ok({"items": rows[n : n + self.page], "timeZone": "Europe/London", **({"nextPageToken": str(n + self.page)} if more else {"nextSyncToken": str(len(self.changes))})})


@pytest.fixture
def cal(replay):
    c = Calendars()
    replay(c)
    return c


@pytest.fixture
def read(db, work):
    def run(account):
        enqueue(db, "sync.calendar", {"account_id": str(account.id)})
        db.commit()
        work("ingestion")
        db.expire_all()

    return run


@pytest.fixture
def home(db, account):
    """A personal Microsoft account with one calendar that is read."""
    row = account("microsoft")
    row.application, row.external_account, row.capabilities = PERSONAL, "rowan@home.example", {"calendar_read": True, "calendar_list": True}
    db.add(m.Calendar(account_id=row.id, external_id="ms", name="Calendar", access="owner", is_primary=True, is_read=True))
    db.commit()
    return row


def titles(owner, days=200):
    q = {"start": iso(NOON - timedelta(days=5)), "end": iso(NOON + timedelta(days=90))}
    return [e["title"] for e in owner.call("GET", "/calendar-events", params=q)]


def next_day(db, monkeypatch=None):
    """The whole window was last read yesterday."""
    for c in db.query(m.Calendar):
        c.full_read_at = m.now() - timedelta(days=1)
    db.commit()


def one(db, title):
    return db.query(m.CalendarEvent).filter_by(title=title).one()


# --- Which calendars --------------------------------------------------------------------------------------------
def test_only_the_main_google_calendar_is_read_until_others_are_chosen(owner, db, account, cal, read):
    google = account(calendar_list=True)
    cal.put(ME, "main")
    cal.put("club@group", "choir")
    db.add(m.Calendar(account_id=google.id, external_id="club@group", name="Club", access="reader"))
    db.commit()
    read(google)
    assert titles(owner) == ["main"]
    club = next(c for c in owner.get("/calendars") if c["name"] == "Club")
    assert club["is_read"] is False
    owner.patch(f"/calendars/{club['id']}", {"is_read": True}, club["version"])
    read(google)
    assert sorted(titles(owner)) == ["choir", "main"]
    club = next(c for c in owner.get("/calendars") if c["name"] == "Club")
    owner.patch(f"/calendars/{club['id']}", {"is_read": False}, club["version"])
    assert titles(owner) == ["main"], "Events of a calendar that is not read are hidden"
    assert db.query(m.CalendarEvent).count() == 2, "but nothing is deleted"
    asked = len(cal.log)
    read(google)
    assert not any("club" in path for _, _, path, _, _ in cal.log[asked:])


def test_a_microsoft_calendar_is_not_read_until_it_is_chosen(owner, db, home, cal, read):
    calendar = db.query(m.Calendar).one()
    calendar.is_read = False
    db.commit()
    read(home)
    assert cal.log == []


def test_only_the_owner_chooses_and_free_busy_calendars_cannot_be_read(owner, db, http, account):
    from conftest import sign_in

    row = account()
    db.add(m.Calendar(account_id=row.id, external_id="x", name="Shared", access="free_busy"))
    db.commit()
    c = owner.get("/calendars")[0]
    assert owner.call("PATCH", f"/calendars/{c['id']}", version=c["version"], json={"is_read": True}, expect=409)["code"] == "calendar_not_readable"
    sign_in(db, http, "member").call("PATCH", f"/calendars/{c['id']}", version=c["version"], json={"is_read": False}, expect=403)


def test_the_same_event_id_in_two_calendars_is_two_events(owner, db, account, cal, read):
    google = account()
    db.add(m.Calendar(account_id=google.id, external_id="club@group", name="Club", access="reader", is_read=True))
    db.commit()
    cal.put(ME, "e1", title="Mine", raw={"iCalUID": "a"})
    cal.put("club@group", "e1", title="Theirs", raw={"iCalUID": "b"})
    read(google)
    read(google)
    assert sorted(titles(owner)) == ["Mine", "Theirs"]


def test_one_meeting_in_both_providers_is_shown_once(owner, world, db, account, home, cal, read):
    google = account()
    cal.put(ME, "g1", title="Review", raw={"iCalUID": "shared"})
    cal.put("ms", "m1", title="Review", raw={"iCalUId": "shared"})
    read(google)
    read(home)
    assert db.query(m.CalendarEvent).count() == 2 and titles(owner) == ["Review"]
    for e in db.query(m.CalendarEvent):  # Whichever copy the meeting record was made from, the other one is not shown beside it.
        made = owner.post(f"/calendar-events/{e.id}/meeting", {"client_id": world.a["id"]})
        day = owner.get(f"/my-day?on={(NOON + timedelta(days=1)).date()}")["agenda"]
        assert [a["kind"] for a in day if a["title"] == "Review"] == ["meeting"]
        db.query(m.Meeting).filter_by(id=uuid.UUID(made["id"])).delete()
        db.commit()


def test_a_calendar_that_disappears_does_not_stop_the_others_or_lose_events(owner, db, account, cal, read):
    google = account()
    db.add(m.Calendar(account_id=google.id, external_id="club@group", name="Club", access="reader", is_read=True))
    db.commit()
    cal.put("club@group", "choir")
    read(google)
    cal.fault["club@group"] = 404
    cal.put(ME, "new")
    next_day(db)
    read(google)
    assert sorted(titles(owner)) == ["choir", "new"]
    db.refresh(google)
    assert google.status == "connected"
    assert next(c for c in owner.get("/calendars") if c["name"] == "Club")["missing_since"]


# --- Microsoft --------------------------------------------------------------------------------------------------
def test_microsoft_events_are_read_with_their_details(owner, db, home, cal, read):
    cal.page = 1
    cal.put("ms", "m1", title="Dentist", raw={"showAs": "oof", "sensitivity": "private", "location": {"displayName": "High Street"}, "attendees": [{"emailAddress": {"address": "Guest@Example.com"}}], "organizer": {"emailAddress": {"address": ME}}})
    cal.put("ms", "m2", title="Holiday", raw={"isAllDay": True, "start": {"dateTime": "2026-07-01T00:00:00.0000000", "timeZone": "UTC"}, "end": {"dateTime": "2026-07-03T00:00:00.0000000", "timeZone": "UTC"}})
    read(home)
    e = one(db, "Dentist")
    assert (e.availability, e.visibility, e.location, e.attendees, e.my_response, e.description) == ("out_of_office", "private", "High Street", ["guest@example.com"], "accepted", "notes")
    assert e.starts_at == NOON + timedelta(days=1)
    h = one(db, "Holiday")
    assert h.all_day and (str(h.start_date), str(h.end_date)) == ("2026-07-01", "2026-07-03")
    assert h.starts_at.isoformat() == "2026-06-30T23:00:00+00:00", "Midnight in London"
    asked = next(headers for _, host, _, _, headers in cal.log if "graph" in host)
    assert 'IdType="ImmutableId"' in asked["prefer"] and 'outlook.timezone="UTC"' in asked["prefer"]


def test_microsoft_pages_never_lead_to_another_host(db, home, cal, read, replay):
    seen = []

    def graph(r):
        seen.append(r.url.host)
        return httpx.Response(200, json={"value": [], "@odata.nextLink": "https://elsewhere.example/x"})

    replay(graph)
    read(home)
    assert set(seen) == {"graph.microsoft.com"}
    assert db.query(m.SyncRun).filter_by(status="failed").count() == 1


# --- Google details ---------------------------------------------------------------------------------------------
def test_google_details_are_kept_and_a_description_is_plain_text(owner, db, account, cal, read):
    google = account()
    cal.put(ME, "g1", title="Lunch", raw={"transparency": "transparent", "visibility": "private", "location": "Cafe", "description": "<b>Bring</b> notes<script>x()</script>", "attendees": [{"email": ME, "self": True, "responseStatus": "tentative"}]})
    cal.put(ME, "g2", title="Away", raw={"eventType": "outOfOffice"})
    cal.put(ME, "g3", title="Day off", raw={"start": {"date": "2026-10-25"}, "end": {"date": "2026-10-26"}})
    read(google)
    e = one(db, "Lunch")
    assert (e.availability, e.visibility, e.location, e.my_response, e.description) == ("free", "private", "Cafe", "tentative", "Bring notes")
    assert one(db, "Away").availability == "out_of_office"
    day = one(db, "Day off")
    assert (str(day.start_date), str(day.end_date)) == ("2026-10-25", "2026-10-26")


@pytest.mark.parametrize("who", ["google", "microsoft"])
def test_a_declined_invitation_is_kept_but_not_shown(owner, db, account, home, cal, read, who):
    row, name = (account(), ME) if who == "google" else (home, "ms")
    raw = {"attendees": [{"email": ME, "self": True, "responseStatus": "declined"}]} if who == "google" else {"responseStatus": {"response": "declined"}}
    cal.put(name, "no", days=0, raw=raw)
    cal.put(name, "yes", days=0)
    read(row)
    assert db.query(m.CalendarEvent).count() == 2 and titles(owner) == ["yes"]
    assert [a["title"] for a in owner.get(f"/my-day?on={NOON.date()}")["agenda"]] == ["yes"]


# --- The window moves -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("who", ["google", "microsoft"])
def test_an_event_far_ahead_appears_when_the_window_reaches_it(db, account, home, cal, read, who):
    row, name = (account(), ME) if who == "google" else (home, "ms")
    e = cal.put(name, "far", days=200)
    read(row)
    assert db.query(m.CalendarEvent).count() == 0
    e["start"] -= timedelta(days=40)  # The same as forty days passing, without a change that the provider would report.
    e["end"] -= timedelta(days=40)
    next_day(db)
    read(row)
    assert one(db, "far")


def test_google_is_asked_only_for_changes_between_full_reads(db, account, cal, read):
    google = account()
    cal.put(ME, "a")
    read(google)
    cal.put(ME, "b")
    read(google)
    lists = [q for _, _, path, q, _ in cal.log if path.endswith("/events")]
    assert "timeMin" in lists[0] and lists[1].get("syncToken")
    assert db.query(m.CalendarEvent).count() == 2


# --- Deletions --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("who", ["google", "microsoft"])
def test_a_deletion_that_was_missed_is_found_by_the_full_read(db, account, home, cal, read, who):
    row, name = (account(), ME) if who == "google" else (home, "ms")
    cal.put(name, "a")
    cal.put(name, "b")
    read(row)
    cal.expired = True
    cal.remove(name, "a", forget=True)
    next_day(db)
    read(row)
    assert (one(db, "a").status, one(db, "b").status) == ("cancelled", "confirmed")


def test_an_event_that_is_only_missing_from_the_list_is_not_treated_as_deleted(db, home, cal, read):
    e = cal.put("ms", "moved")
    cal.put("ms", "stays")
    read(home)
    e["start"] += timedelta(days=300)
    e["end"] += timedelta(days=300)
    cal.changes.append(("ms", "moved"))  # Gives it a new version, as a provider does.
    next_day(db)
    read(home)
    db.expire_all()
    row = one(db, "moved")
    assert row.status == "confirmed" and row.starts_at == e["start"]


@pytest.mark.parametrize("code,status", [(401, "expired"), (503, "error"), (403, "error")])
def test_a_fault_while_checking_never_counts_as_a_deletion(db, home, cal, read, code, status):
    cal.put("ms", "a")
    read(home)
    cal.remove("ms", "a", forget=True)
    cal.fault["a"] = code
    next_day(db)
    read(home)
    assert one(db, "a").status == "confirmed"
    db.refresh(home)
    assert home.status == status
    assert db.query(m.Calendar).one().full_read_at < m.now() - timedelta(hours=12), "The next run checks again"


def test_the_whole_calendar_missing_never_counts_as_deletions(db, home, cal, read):
    cal.put("ms", "a")
    read(home)
    cal.fault["ms"] = 404
    next_day(db)
    read(home)
    assert one(db, "a").status == "confirmed"


def test_events_outside_the_window_are_left_alone(db, account, home, cal, read):
    cal.put("ms", "now")
    read(home)
    c = db.query(m.Calendar).one()
    old = NOON - timedelta(days=60)
    db.add(m.CalendarEvent(account_id=home.id, calendar_id=c.id, external_id="old", title="old", starts_at=old, ends_at=old + timedelta(hours=1)))
    db.commit()
    next_day(db)
    read(home)
    assert one(db, "old").status == "confirmed" and not any(path.endswith("/old") for _, _, path, _, _ in cal.log)


# --- Erased events ----------------------------------------------------------------------------------------------
def test_an_erased_event_does_not_come_back_from_either_calendar(owner, world, db, account, home, cal, read):
    google = account()
    for day in (1, 8):  # Two dates of one series, which share an ID between providers.
        cal.put(ME, f"g{day}", days=day, title=f"Turnstone {day}", raw={"iCalUID": "series", "originalStartTime": {"dateTime": iso(NOON + timedelta(days=day))}})
        cal.put("ms", f"m{day}", days=day, title=f"Turnstone {day}", raw={"iCalUId": "series", "originalStart": iso(NOON + timedelta(days=day))})
    read(google)
    read(home)
    e = db.query(m.CalendarEvent).filter_by(external_id="g1").one()
    meeting = owner.post(f"/calendar-events/{e.id}/meeting", {"client_id": world.a["id"]})
    owner.post(f"/meetings/{meeting['id']}/archive", version=meeting["version"])
    ask = owner.post("/ops/erase/request", {"kind": "meetings", "id": meeting["id"]})
    assert ask["summary"]["removed"]["Calendar entries"] == 2, "The copy in the other calendar goes too"
    owner.approve(ask)
    owner.post(f"/approvals/{ask['id']}/execute")
    cal.put(ME, "g1", title="Turnstone 1", raw={"iCalUID": "series", "originalStartTime": {"dateTime": iso(NOON + timedelta(days=1))}})
    next_day(db)
    read(google)
    read(home)
    assert sorted(x.external_id for x in db.query(m.CalendarEvent)) == ["g8", "m8"], "Only the erased date stays away"
    assert not any("g1" in str(x.key) or "series" in str(x.key) for x in db.query(m.CalendarErasure)), "Only a fingerprint is kept"


def test_a_copy_that_another_meeting_record_uses_is_kept(owner, world, db, account, home, cal, read):
    google = account()
    cal.put(ME, "g1", raw={"iCalUID": "shared"})
    cal.put("ms", "m1", raw={"iCalUId": "shared"})
    read(google)
    read(home)
    first, second = (owner.post(f"/calendar-events/{db.query(m.CalendarEvent).filter_by(external_id=i).one().id}/meeting", {"client_id": world.a["id"]}) for i in ("g1", "m1"))
    owner.post(f"/meetings/{first['id']}/archive", version=first["version"])
    ask = owner.post("/ops/erase/request", {"kind": "meetings", "id": first["id"]})
    assert ask["summary"]["removed"]["Calendar entries"] == 1
    owner.approve(ask)
    owner.post(f"/approvals/{ask['id']}/execute")
    assert owner.get(f"/meetings/{second['id']}")["calendar_event_id"]


# --- Existing data ----------------------------------------------------------------------------------------------
def test_events_read_before_this_version_are_continued(db, account, cal, read):
    google = account()
    start = NOON + timedelta(days=1)
    db.add(m.CalendarEvent(account_id=google.id, external_id="a", title="a", starts_at=start, ends_at=start + timedelta(hours=1)))
    db.commit()
    cal.put(ME, "a")
    read(google)
    row = db.query(m.CalendarEvent).one()
    assert row.calendar_id == db.query(m.Calendar).one().id and row.ical_uid


def test_the_migration_files_earlier_events_under_the_main_calendar(db, account):
    from alembic import command
    from alembic.config import Config
    from conftest import ROOT
    from sqlalchemy import text

    config = Config()
    config.set_main_option("script_location", str(ROOT / "services/api/migrations"))
    google = account()
    other = m.Calendar(account_id=google.id, external_id="club@group", name="Club", access="reader", is_read=True)
    db.add(other)
    db.flush()
    for calendar_id, id_ in ((None, "a"), (other.id, "a")):
        db.add(m.CalendarEvent(account_id=google.id, calendar_id=calendar_id, external_id=id_, title="x", starts_at=NOON, ends_at=NOON))
    db.commit()
    command.downgrade(config, "0004")
    try:
        assert db.execute(text("SELECT count(*) FROM calendar_events")).scalar() == 1
        db.commit()
    finally:
        command.upgrade(config, "head")
    event = db.query(m.CalendarEvent).one()
    calendar = db.get(m.Calendar, event.calendar_id)
    assert (calendar.external_id, calendar.is_primary, calendar.is_read) == (ME, True, True)
