"""Two calendars kept in step: approval, privacy, both directions, conflicts, trial runs, holds. Everything is simulated."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from fake_calendars import ME, NOON, Calendars, iso
from stratum import models as m
from stratum.integrations import calendar_sync as cs
from stratum.integrations import calendar_write as cw
from stratum.services import ops, schedule
from stratum.services.ops import put_setting

NAME = {"google": ME, "microsoft": "ms"}
BUSY: dict = {}  # The rules as they stand: nothing but "Busy".
ALL = {"title": True, "location": True, "description": True, "link": True}


@pytest.fixture
def cal(replay):
    c = Calendars()
    replay(c)
    return c


@pytest.fixture
def two(db, account):
    put_setting(db, "calendar_writing", {"mode": "test"})
    out = {}
    for who, name in NAME.items():
        row = account(who)
        row.capabilities = {"calendar_read": True, "calendar_list": True, "calendar_write": True}
        if who == "microsoft":
            row.application, row.external_account = "microsoft_calendar", "rowan@home.example"
        out[who] = m.Calendar(account_id=row.id, external_id=name, name=f"Test {who}", access="owner", is_read=True, is_test=True)
        db.add(out[who])
    db.commit()
    return out


@pytest.fixture
def go(owner, db, cal, two, work):
    """Drives one synchronisation the way the owner and the scheduler do."""

    class Go:
        id = ""

        def add(self, **rules):
            rules = rules or {"to_second": BUSY, "to_first": BUSY}
            made = owner.post("/calendar-syncs", {"first_calendar_id": str(two["google"].id), "second_calendar_id": str(two["microsoft"].id), "rules": rules})
            self.id = made["id"]
            return made

        def trial(self):
            owner.post(f"/calendar-syncs/{self.id}/trial")
            work("ingestion")
            db.expire_all()
            return owner.get(f"/calendar-syncs/{self.id}/runs")[0]

        def yes(self, ask):
            owner.approve(ask)
            return owner.post(f"/approvals/{ask['id']}/execute")

        def begin(self, **rules):
            self.add(**rules)
            self.trial()
            self.yes(owner.post(f"/calendar-syncs/{self.id}/approval"))
            self.settle()

        def run(self, times=1):
            for _ in range(times):
                sync = db.get(m.CalendarSync, self.id, populate_existing=True)
                sync.next_run_at = m.now()
                db.commit()
                cs.start_due(db, m.now())
                db.commit()
                self.settle()

        def settle(self):
            work("ingestion")
            db.expire_all()

        @property
        def now(self):
            return owner.get("/calendar-syncs")[0]

        def conflict(self):
            return next(c for c in owner.get("/calendar-conflicts") if c["open"])

    return Go()


def live(cal, name):
    return [e for e in cal.store.get(name, {}).values() if not e["gone"]]


def copies(cal, name):
    return [e for e in live(cal, name) if e["raw"].get("extendedProperties") or e["raw"].get("singleValueExtendedProperties")]


def edit(cal, name, e, **kw):
    e.update(kw)
    cal.touch(name, e)


# --- Approval ---------------------------------------------------------------------------------------------------
def test_nothing_is_copied_before_the_exact_rules_are_approved(owner, cal, go):
    cal.put(ME, "a", title="Dentist")
    go.add()
    assert owner.post(f"/calendar-syncs/{go.id}/approval", expect=409)["code"] == "trial_first"
    go.trial()
    ask = owner.post(f"/calendar-syncs/{go.id}/approval")
    s = ask["summary"]
    assert ME in s["first_calendar"] and "rowan@home.example" in s["second_calendar"]
    assert "Busy" in s["from_first_to_second"]["a_copy_shows"] and "private events" in s["from_first_to_second"]["never_copied"]
    assert "make 1," in s["the_trial_run_would"]
    go.settle()
    assert cal.writes == [] and go.now["state"] == "draft"
    owner.post(f"/approvals/{ask['id']}/execute", expect=409)
    go.yes(ask)
    go.settle()
    assert go.now["state"] == "active" and [e["title"] for e in copies(cal, "ms")] == ["Busy"]


def test_other_rules_need_another_approval_and_the_old_ones_stay_in_force(owner, cal, go):
    cal.put(ME, "a", title="Dentist")
    go.begin()
    row = go.now
    owner.patch(f"/calendar-syncs/{go.id}", {"rules": {"to_second": {"title": True}}}, row["version"])
    go.run()
    assert [e["title"] for e in copies(cal, "ms")] == ["Busy"]
    assert go.now["approved_rules"]["to_second"]["title"] is False and go.now["rules"]["to_second"]["title"] is True
    assert owner.post(f"/calendar-syncs/{go.id}/approval", expect=409)["code"] == "trial_first", "The earlier trial was of other rules"
    go.trial()
    ask = owner.post(f"/calendar-syncs/{go.id}/approval")
    owner.patch(f"/calendar-syncs/{go.id}", {"rules": {"to_second": ALL}}, go.now["version"])
    owner.approve(ask)
    assert owner.post(f"/approvals/{ask['id']}/execute", expect=409)["code"] == "payload_changed"
    go.trial()
    go.yes(owner.post(f"/calendar-syncs/{go.id}/approval"))
    go.settle()
    assert [e["title"] for e in copies(cal, "ms")] == ["Dentist"]


@pytest.mark.parametrize("what", ["rules", "account", "expired", "test", "off"])
def test_a_run_stops_when_what_was_approved_no_longer_holds(owner, db, cal, go, two, what):
    go.begin()
    cal.put(ME, "a")
    if what == "rules":
        db.query(m.CalendarSyncPolicy).update({"rules": cs.Rules(to_second=cs.Direction(title=True)).model_dump()})
    elif what == "account":
        db.get(m.IntegrationAccount, two["microsoft"].account_id).external_account = "someone@else.example"
    elif what == "expired":
        db.query(m.CalendarSyncPolicy).update({"expires_at": m.now()})
    elif what == "test":
        db.get(m.Calendar, two["microsoft"].id).is_test = False
    else:
        owner.call("PUT", "/calendar-writing", json={"mode": "off"})
    db.commit()
    go.run()
    assert cal.writes == [] and go.now["state"] == "held" and go.now["held_reason"]
    assert db.query(m.Notification).filter(m.Notification.title.contains("has stopped")).count() == 1


def test_pausing_stops_writes_that_are_already_queued(owner, db, cal, go, work):
    go.begin()
    cal.put(ME, "a")
    db.get(m.CalendarSync, go.id).next_run_at = m.now()
    db.commit()
    cs.start_due(db, m.now())
    db.commit()
    from stratum.jobs import claim, execute

    execute(db, claim(db, "ingestion"))
    assert db.query(m.Job).filter_by(kind="calendar.write", status="queued").count() == 1
    owner.post(f"/calendar-syncs/{go.id}/pause")
    go.settle()
    assert cal.writes == [] and go.now["conflicts"] == 0
    go.trial()
    go.yes(owner.post(f"/calendar-syncs/{go.id}/approval"))
    go.settle()
    assert len(copies(cal, "ms")) == 1, "It is made once the owner starts it again"


def test_only_test_calendars_can_be_chosen_and_never_a_main_one(owner, db, cal, two):
    main = db.get(m.Calendar, two["google"].id)
    main.is_primary, main.is_test = True, False
    db.commit()
    assert owner.patch(f"/calendars/{main.id}", {"is_test": True}, main.version, expect=409)["code"] == "cannot_be_test"
    body = {"first_calendar_id": str(main.id), "second_calendar_id": str(two["microsoft"].id), "rules": {"to_second": BUSY}}
    assert owner.post("/calendar-syncs", body, expect=409)["code"] == "not_a_test_calendar"


def test_choosing_a_test_calendar_does_not_change_whether_it_is_read(owner, db, two):
    row = owner.patch(f"/calendars/{two['google'].id}", {"is_test": False}, two["google"].version)
    assert row["is_test"] is False and row["is_read"] is True
    owner.patch(f"/calendars/{two['google'].id}", {}, row["version"], expect=422)


def test_writing_is_off_until_the_owner_switches_it_on(owner, db):
    assert owner.get("/calendar-writing") == {"mode": "off"}
    assert owner.call("PUT", "/calendar-writing", json={"mode": "test"}) == {"mode": "test"}
    owner.call("PUT", "/calendar-writing", json={"mode": "real"}, expect=422)


def test_only_the_owner_reaches_any_of_it(db, http, owner, cal, go):
    from conftest import sign_in

    go.add()
    other = sign_in(db, http, "member")
    for method, path in (("GET", "/calendar-syncs"), ("GET", "/calendar-conflicts"), ("GET", "/calendar-writing"), ("GET", f"/calendar-syncs/{go.id}/runs"), ("POST", f"/calendar-syncs/{go.id}/trial"), ("POST", f"/calendar-syncs/{go.id}/pause")):
        other.call(method, path, expect=403)


# --- Trial runs -------------------------------------------------------------------------------------------------
def test_a_trial_run_sends_no_write_and_says_what_it_would_do(owner, db, cal, go):
    owner.call("PUT", "/calendar-writing", json={"mode": "off"})
    cal.put(ME, "a", title="Dentist")
    cal.put("ms", "b", title="Football")
    seen = []
    real = cal.write
    cal.write = lambda *a: seen.append(a) or real(*a)
    go.add(to_second={"title": True}, to_first=BUSY)
    done = go.trial()
    assert seen == [] and db.query(m.CalendarLink).count() == 0 and db.query(m.Outbox).filter_by(topic="calendar.write").count() == 0
    assert done["is_trial"] and done["counts"]["create"] == 2
    says = {s["way"]: (s["title"].split(",")[0], s["copy_says"]) for s in done["steps"]}
    assert says == {"to_second": ("Dentist", "Dentist"), "to_first": ("Football", "Busy")}
    assert "Dentist" not in json.dumps([r.proposals for r in db.query(m.SyncRun)])


def test_the_connection_of_a_run_refuses_to_write(db, two):
    from stratum.integrations.sync import api_for

    api = api_for(db, db.get(m.IntegrationAccount, two["google"].account_id))
    api.read_only = True
    with pytest.raises(RuntimeError):
        api.request("POST", "https://www.googleapis.com/calendar/v3/x", mutating=True)


# --- Privacy ----------------------------------------------------------------------------------------------------
RICH = {"description": "Bring https://meet.google.com/abc notes", "location": "Room 4", "hangoutLink": "https://meet.google.com/abc", "attendees": [{"email": "mara@friend.example"}]}


def test_a_copy_says_only_what_the_rules_allow(cal, go):
    cal.put(ME, "a", title="Dentist", raw=RICH)
    go.begin(to_second=BUSY)
    sent = cal.writes[0][3]
    assert sent["subject"] == "Busy" and sent["sensitivity"] == "private" and "attendees" not in sent
    assert not any(x in json.dumps(sent) for x in ("Dentist", "Room 4", "notes", "meet.google", "mara"))


def test_each_detail_is_a_choice_of_its_own_and_guests_never_are(cal, go):
    cal.put(ME, "a", title="Dentist", raw=RICH)
    go.begin(to_second={"title": True, "description": True})
    sent = json.dumps(cal.writes[0][3])
    assert "Dentist" in sent and "notes" in sent and "Room 4" not in sent
    assert "meet.google" not in sent, "The link was not allowed, so it is taken out of the text as well"
    assert "mara" not in sent


@pytest.mark.parametrize("how", ["contact", "domain", "name", "case", "person", "meeting"])
def test_an_event_that_may_be_about_a_client_never_says_more_than_busy(owner, world, db, cal, go, how):
    owner.post("/contacts", {"client_id": world.a["id"], "name": "Mara Quillfeather", "email": "mara@private.example"})
    title, raw = "Review", dict(RICH)
    if how == "contact":
        raw["attendees"] = [{"email": "Mara@private.example"}]
    elif how == "domain":
        raw["attendees"] = [{"email": "anyone@aldermill.example"}]
    elif how == "name":
        title = "Call about alder mill"
    elif how == "case":
        raw["description"] = f"See {world.case_a['reference']}"
    elif how == "person":
        title = "Lunch with Mara Quillfeather"
    cal.put(ME, "a", title=title, raw=raw)
    if how == "meeting":
        go.add(to_second=ALL)
        go.trial()
        owner.post(f"/calendar-events/{db.query(m.CalendarEvent).one().id}/meeting", {"client_id": world.a["id"]})
        go.trial()
        go.yes(owner.post(f"/calendar-syncs/{go.id}/approval"))
        go.settle()
    else:
        go.begin(to_second=ALL)
    sent = cal.writes[0][3]
    assert sent["subject"] == "Busy" and not sent["location"]["displayName"] and not sent["body"]["content"]


def test_an_ordinary_event_shows_what_was_approved(owner, world, cal, go):
    cal.put(ME, "a", title="Dentist", raw=RICH)
    go.begin(to_second=ALL)
    sent = cal.writes[0][3]
    assert sent["subject"] == "Dentist" and sent["location"]["displayName"] == "Room 4" and "meet.google" in sent["body"]["content"]


def test_private_free_and_declined_events_are_left_out_unless_chosen(cal, go, owner):
    cal.put(ME, "p", title="Secret", raw={"visibility": "private"})
    cal.put(ME, "f", title="Holiday", raw={"transparency": "transparent"})
    cal.put(ME, "d", title="No thanks", raw={"attendees": [{"email": ME, "self": True, "responseStatus": "declined"}]})
    go.begin(to_second={"title": True})
    assert cal.writes == []
    owner.patch(f"/calendar-syncs/{go.id}", {"rules": {"to_second": {"title": True, "include_private": True, "include_free": True, "include_declined": True}}}, go.now["version"])
    go.trial()
    go.yes(owner.post(f"/calendar-syncs/{go.id}/approval"))
    go.settle()
    assert sorted(w[3]["subject"] for w in cal.writes) == ["Busy", "Holiday", "No thanks"], "A private event is copied as Busy only"


def test_an_event_that_becomes_private_loses_its_copy(cal, go):
    e = cal.put(ME, "a", title="Dentist")
    go.begin(to_second=BUSY)
    edit(cal, ME, e, raw={"visibility": "private"})
    go.run()
    assert copies(cal, "ms") == [] and len(live(cal, ME)) == 1


# --- Both directions --------------------------------------------------------------------------------------------
def test_copies_go_both_ways_and_never_come_back(cal, go):
    cal.put(ME, "a", title="Dentist")
    cal.put("ms", "b", title="Football", start=NOON + timedelta(days=2))
    go.begin()
    go.run(3)
    assert len(live(cal, ME)) == len(live(cal, "ms")) == 2
    assert len(cal.writes) == 2


def test_a_moved_event_moves_its_copy_and_a_cancelled_one_removes_it(cal, go):
    e = cal.put(ME, "a")
    go.begin()
    edit(cal, ME, e, start=NOON + timedelta(days=9), end=NOON + timedelta(days=9, hours=2))
    go.run()
    assert (copies(cal, "ms")[0]["start"], copies(cal, "ms")[0]["end"]) == (e["start"], e["end"])
    cal.remove(ME, "a")
    go.run(2)
    assert live(cal, "ms") == []
    cal.put(ME, "a")
    go.run()
    assert len(copies(cal, "ms")) == 1, "An event that comes back gets a copy again"


def test_a_copy_can_stay_when_its_original_goes(cal, go):
    cal.put(ME, "a")
    go.begin(to_second=BUSY, delete_copies=False)
    cal.remove(ME, "a")
    go.run(2)
    assert len(copies(cal, "ms")) == 1


def test_a_meeting_that_is_in_both_calendars_gets_no_copy(cal, go):
    cal.put(ME, "a", raw={"iCalUID": "same@x"})
    cal.put("ms", "b", raw={"iCalUId": "same@x"})
    go.begin()
    assert cal.writes == []


def test_whole_days_keep_their_dates(cal, go):
    day = {"start": {"date": "2027-03-28"}, "end": {"date": "2027-03-29"}}
    cal.put(ME, "a", start=datetime(2027, 3, 28, tzinfo=UTC), end=datetime(2027, 3, 29, tzinfo=UTC), raw=day)
    go.begin(to_second=BUSY)
    sent = cal.writes[0][3]
    assert sent["isAllDay"] and (sent["start"]["dateTime"][:10], sent["end"]["dateTime"][:10]) == ("2027-03-28", "2027-03-29")
    go.run(2)
    assert len(cal.writes) == 1


@pytest.mark.parametrize("day", [datetime(2027, 3, 28, tzinfo=UTC), datetime(2027, 5, 30, tzinfo=UTC)])
def test_the_hour_is_the_same_moment_on_both_sides_across_a_clock_change(cal, go, day):
    for n, hour in enumerate((0, 1, 2)):
        cal.put(ME, f"a{n}", start=day + timedelta(hours=hour), end=day + timedelta(hours=hour, minutes=30))
    go.begin(to_second=BUSY)
    assert sorted(e["start"] for e in copies(cal, "ms")) == [day + timedelta(hours=h) for h in (0, 1, 2)]


def test_only_what_is_still_to_come_is_copied(cal, go):
    cal.put(ME, "old", start=m.now() - timedelta(days=2))
    cal.put(ME, "far", start=m.now() + timedelta(days=20))
    cal.put(ME, "near", start=m.now() + timedelta(days=5))
    go.begin(to_second=BUSY, ahead_days=10)
    assert len(cal.writes) == 1


def test_many_events_are_spread_over_runs(cal, go, monkeypatch):
    monkeypatch.setattr(cs, "WRITES", 4)
    for n in range(10):
        cal.put(ME, f"e{n}", start=NOON + timedelta(days=1, hours=n))
    go.begin(to_second=BUSY)
    assert len(copies(cal, "ms")) == 4
    go.run(2)
    assert len(copies(cal, "ms")) == 10


# --- By hand ----------------------------------------------------------------------------------------------------
def test_a_copy_deleted_by_hand_stays_deleted_until_restore(owner, cal, go):
    e = cal.put(ME, "a")
    go.begin()
    cal.remove("ms", copies(cal, "ms")[0]["id"])
    go.run(2)
    edit(cal, ME, e, title="Changed")
    go.run()
    assert live(cal, "ms") == [] and len(live(cal, ME)) == 1 and len(cal.writes) == 1
    c = go.conflict()
    assert c["kind"] == "copy_deleted"
    owner.post(f"/calendar-conflicts/{c['id']}/settle", {"choice": "keep"})
    go.run()
    assert live(cal, "ms") == [] and go.now["conflicts"] == 0
    left = owner.get("/calendar-conflicts")[0]
    assert left["choices"] == ["restore"] and not left["open"]
    owner.post(f"/calendar-conflicts/{left['id']}/settle", {"choice": "restore"})
    go.settle()
    go.run()
    assert len(copies(cal, "ms")) == 1


@pytest.mark.parametrize("also,kind", [(False, "copy_changed"), (True, "both_changed")])
@pytest.mark.parametrize("choice", ["restore", "keep"])
def test_a_copy_changed_by_hand_waits_for_a_decision(owner, cal, go, also, kind, choice):
    e = cal.put(ME, "a")
    go.begin()
    c = copies(cal, "ms")[0]
    edit(cal, "ms", c, title="Mine now")
    if also:
        edit(cal, ME, e, start=NOON + timedelta(days=4), end=NOON + timedelta(days=4, hours=1))
    go.run(2)
    assert c["title"] == "Mine now" and e["title"] != "Mine now" and len(cal.writes) == 1
    found = go.conflict()
    assert found["kind"] == kind and "Mine now" in found["copy"]
    owner.post(f"/calendar-conflicts/{found['id']}/settle", {"choice": choice})
    go.settle()
    go.run(2)
    assert c["title"] == ("Busy" if choice == "restore" else "Mine now") and go.now["conflicts"] == 0
    if choice == "restore":
        assert c["start"] == e["start"]


def test_a_new_version_without_a_change_is_not_a_conflict(cal, go):
    e = cal.put(ME, "a")
    go.begin()
    cal.touch("ms", copies(cal, "ms")[0])
    go.run()
    assert go.now["conflicts"] == 0
    edit(cal, ME, e, start=NOON + timedelta(days=4), end=NOON + timedelta(days=4, hours=1))
    go.run()
    assert copies(cal, "ms")[0]["start"] == e["start"]


def test_a_copy_of_a_copy_is_shown_and_never_copied(owner, cal, go):
    cal.put(ME, "a")
    go.begin()
    c = copies(cal, "ms")[0]
    cal.put("ms", "dup", title="Busy", start=NOON + timedelta(days=3), raw={"singleValueExtendedProperties": c["raw"]["singleValueExtendedProperties"]})
    go.run(2)
    assert len(live(cal, ME)) == 1 and go.conflict()["kind"] == "unknown_copy" and go.now["conflicts"] == 1
    owner.post(f"/calendar-conflicts/{go.conflict()['id']}/settle", {"choice": "keep"})
    go.run()
    assert go.now["conflicts"] == 0


def test_the_event_of_another_stratum_is_not_copied(cal, go):
    cal.put("ms", "x", raw={"singleValueExtendedProperties": [{"id": _label(), "value": "otherone:123"}]})
    go.begin()
    assert cal.writes == [] and go.conflict()["kind"] == "unknown_copy"


def _label():
    from stratum.integrations import microsoft

    return microsoft.LABEL


# --- Many deletions ---------------------------------------------------------------------------------------------
@pytest.fixture
def many(cal, go):
    for n in range(8):
        cal.put(ME, f"e{n}", title=f"Event {n}", start=NOON + timedelta(days=1, hours=n))
    go.begin(to_second={"title": True})
    for n in range(6):
        cal.remove(ME, f"e{n}")
    cal.put(ME, "new", title="New one", start=NOON + timedelta(days=5))
    go.run()


def test_many_deletions_at_once_stop_everything_until_the_list_is_approved(owner, cal, go, many):
    assert len(copies(cal, "ms")) == 8 and go.now["state"] == "held" and go.now["awaiting"] == 6
    assert owner.post(f"/calendar-syncs/{go.id}/approval", expect=409)["code"] == "decide_first"
    ask = owner.post(f"/calendar-syncs/{go.id}/remove-copies")
    assert len(ask["summary"]["copies_to_delete"]) == 6 and "Event 0" in ask["summary"]["copies_to_delete"][0]
    go.yes(ask)
    go.settle()
    go.run()
    assert sorted(e["title"] for e in copies(cal, "ms")) == ["Event 6", "Event 7", "New one"] and go.now["state"] == "active"


def test_many_copies_can_be_kept_instead(owner, cal, go, many):
    assert owner.post(f"/calendar-syncs/{go.id}/keep-copies")["state"] == "paused"
    go.trial()
    go.yes(owner.post(f"/calendar-syncs/{go.id}/approval"))
    go.settle()
    assert len(copies(cal, "ms")) == 9 and go.now["state"] == "active"


def test_an_empty_reply_or_a_missing_calendar_deletes_nothing(db, cal, go):
    for n in range(3):
        cal.put(ME, f"e{n}")
    go.begin()
    cal.fault[ME] = 404
    go.run()
    assert len(copies(cal, "ms")) == 3 and go.now["state"] == "held" and "no longer listed" in go.now["held_reason"]


def test_every_copy_can_be_removed_and_no_original_is(owner, cal, go):
    cal.put(ME, "a", title="Dentist")
    cal.put("ms", "b", title="Football")
    go.begin()
    assert owner.post(f"/calendar-syncs/{go.id}/remove-copies", expect=409)["code"] == "pause_first"
    owner.post(f"/calendar-syncs/{go.id}/pause")
    ask = owner.post(f"/calendar-syncs/{go.id}/remove-copies")
    assert len(ask["summary"]["copies_to_delete"]) == 2
    go.yes(ask)
    go.settle()
    assert [e["title"] for e in live(cal, ME)] == ["Dentist"] and [e["title"] for e in live(cal, "ms")] == ["Football"]
    assert go.now["state"] == "paused" and go.now["copies"] == 0
    owner.post(f"/calendar-syncs/{go.id}/archive")
    assert owner.get("/calendar-syncs") == []
    go.add()
    go.trial()
    go.yes(owner.post(f"/calendar-syncs/{go.id}/approval"))
    go.settle()
    assert len(copies(cal, ME)) == len(copies(cal, "ms")) == 1, "Set up again, it starts afresh"


# --- Faults -----------------------------------------------------------------------------------------------------
def test_a_lost_reply_makes_one_copy(cal, go, work):
    cal.put(ME, "a")
    cal.put("ms", "b", start=NOON + timedelta(days=2))
    cal.lose = 2
    go.begin()
    go.run()
    work("ingestion", due=True)
    go.run()
    assert len(copies(cal, "ms")) == len(copies(cal, ME)) == 1 and go.now["conflicts"] == 0


def test_a_copy_that_stays_in_doubt_is_shown_and_can_be_checked(owner, db, cal, go, work):
    go.begin()
    cal.put(ME, "a")
    cal.lose = 1
    go.run()
    real = cal.write
    cal.fault["ms"] = 503
    for _ in range(cw.ATTEMPTS):
        db.query(m.Job).filter_by(kind="calendar.write", status="queued").update({"run_after": m.now() - timedelta(seconds=1)})
        db.commit()
        work("ingestion")
    cal.fault.clear()
    cal.write = real
    c = go.conflict()
    assert c["kind"] == "uncertain" and c["choices"] == ["check"]
    owner.post(f"/calendar-conflicts/{c['id']}/settle", {"choice": "check"})
    go.settle()
    assert go.now["conflicts"] == 0 and len(copies(cal, "ms")) == 1 and len(cal.writes) == 1


def test_an_outage_is_told_once_and_slows_down(db, cal, go):
    go.begin()
    cal.fault["ms"] = 503
    go.run(5)
    row = db.get(m.CalendarSync, go.id)
    assert row.state == "active" and row.failures == 5 and row.next_run_at > m.now() + timedelta(minutes=30)
    assert db.query(m.Notification).filter(m.Notification.title.contains("not working")).count() == 1
    assert db.query(m.SyncRun).filter_by(sync_id=row.id, status="failed").count() == 1
    cal.fault.clear()
    cal.put(ME, "a")
    go.run()
    assert db.get(m.CalendarSync, go.id).failures == 0 and len(copies(cal, "ms")) == 1


def test_an_expired_sign_in_is_told_at_once_and_goes_on_after_reconnecting(db, cal, go, two):
    go.begin()
    cal.fault["ms"] = 401
    cal.put(ME, "a")
    go.run()
    account = db.get(m.IntegrationAccount, two["microsoft"].account_id)
    assert account.status == "expired" and db.query(m.Notification).filter(m.Notification.title.contains("not working")).count() == 1
    cal.fault.clear()
    account.status = "connected"
    db.commit()
    go.run()
    assert len(copies(cal, "ms")) == 1


def test_two_workers_at_once_make_one_copy(db, cal, go):
    from concurrent.futures import ThreadPoolExecutor

    from stratum.db import new_session
    from stratum.jobs import enqueue, execute

    go.begin()
    cal.put(ME, "a")
    ids = [enqueue(db, "calendar.sync", {"sync_id": go.id, "trial": False}).id for _ in range(4)]
    db.commit()

    def one(id_):
        with new_session() as s:
            row = s.get(m.Job, id_)
            row.status, row.attempts = "running", 1
            s.commit()
            return execute(s, row).status

    with ThreadPoolExecutor(4) as pool:
        assert set(pool.map(one, ids)) <= {"succeeded", "queued"}
    go.settle()
    go.run()
    assert len(copies(cal, "ms")) == 1 and db.query(m.CalendarLink).count() == 1


def test_a_lock_left_by_a_dead_worker_ends_by_itself(db, cal, go):
    go.begin()
    cal.put(ME, "a")
    row = db.get(m.CalendarSync, go.id)
    row.locked_until = m.now() + timedelta(minutes=5)
    db.commit()
    go.run()
    assert cal.writes == []
    db.get(m.CalendarSync, go.id).locked_until = m.now() - timedelta(seconds=1)
    db.commit()
    go.run()
    assert len(cal.writes) == 1


# --- Upkeep -----------------------------------------------------------------------------------------------------
def test_the_scheduler_starts_only_what_is_due(db, cal, go):
    go.begin()
    count = lambda: db.query(m.Job).filter_by(kind="calendar.sync", status="queued").count()  # noqa: E731
    schedule.tick(db, m.now())
    assert count() == 0
    schedule.tick(db, m.now() + timedelta(minutes=3))
    schedule.tick(db, m.now() + timedelta(minutes=3))
    assert count() == 1


def test_a_restored_backup_starts_nothing(owner, db, cal, go):
    import os

    go.begin()
    ops.stop_calendar_writing(os.environ["STRATUM_DATABASE_URL"])
    db.expire_all()
    assert go.now["state"] == "held" and "backup" in go.now["held_reason"] and owner.get("/calendar-writing") == {"mode": "off"}


def test_an_erased_event_is_named_nowhere(owner, world, db, cal, go):
    cal.put(ME, "a", title="Turnstone review")
    go.begin(to_second={"title": True})
    owner.post(f"/calendar-syncs/{go.id}/pause")
    owner.post(f"/calendar-syncs/{go.id}/remove-copies")
    e = db.query(m.CalendarEvent).filter_by(external_id="a").one()
    meeting = owner.post(f"/calendar-events/{e.id}/meeting", {"client_id": world.a["id"]})
    owner.post(f"/meetings/{meeting['id']}/archive", version=meeting["version"])
    go.yes(owner.post("/ops/erase/request", {"kind": "meetings", "id": meeting["id"]}))
    db.expire_all()
    left = [[a.summary for a in db.query(m.Approval).filter(m.Approval.action != "record.erase")], [b.payload for b in db.query(m.Outbox)], [r.proposals for r in db.query(m.SyncRun)], owner.get(f"/calendar-syncs/{go.id}/runs"), owner.get("/calendar-conflicts")]
    assert "Turnstone" not in json.dumps(left)
    go.trial()
    go.yes(owner.post(f"/calendar-syncs/{go.id}/approval"))
    go.settle()
    assert len(cal.writes) == 1 and db.query(m.CalendarEvent).count() == 0


def test_copies_are_left_out_of_my_day(owner, cal, go):
    cal.put(ME, "a", title="Dentist", start=NOON + timedelta(days=1))
    go.begin()
    q = {"start": iso(NOON), "end": iso(NOON + timedelta(days=5))}
    assert [e["title"] for e in owner.call("GET", "/calendar-events", params=q)] == ["Dentist"]


def test_logs_and_the_audit_name_no_event(owner, db, cal, go, caplog):
    caplog.set_level("DEBUG")
    cal.put(ME, "a", title="Turnstone review")
    go.begin(to_second=ALL)
    assert "Turnstone" not in caplog.text + json.dumps([a.details for a in db.query(m.AuditEvent)], default=str)
