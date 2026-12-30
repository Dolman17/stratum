"""The Calendar screen: every event once, what it says about copies, and what can be changed from it. Everything is simulated."""

from datetime import UTC, date, datetime, timedelta

import pytest
from fake_calendars import approve_rules
from stratum import models as m
from stratum.integrations import calendar_write as cw
from stratum.services.ops import put_setting
from test_calendar_writing import ready  # noqa: F401

AT = datetime(2027, 1, 5, 9, tzinfo=UTC)
WEEK = "/calendar/items?start=2027-01-04T00:00:00Z&end=2027-01-11T00:00:00Z"


@pytest.fixture
def add(db):
    def make(calendar, id_, title=None, start=AT, **kw):
        row = m.CalendarEvent(account_id=calendar.account_id, calendar_id=calendar.id, external_id=id_, title=title or id_, starts_at=start, ends_at=kw.pop("end", start + timedelta(hours=1)), change_version="1", **kw)
        db.add(row)
        db.commit()
        return row

    return make


@pytest.fixture
def pair(db, ready, owner):  # noqa: F811
    busy = {k: False for k in ("title", "location", "description", "link", "include_private", "include_free", "include_declined")}
    rules = {"to_second": busy, "to_first": busy, "every_minutes": 2, "ahead_days": 180, "delete_copies": True}
    sync = m.CalendarSync(first_calendar_id=ready["google"].id, second_calendar_id=ready["microsoft"].id, rules=rules, state="active")
    db.add(sync)
    db.flush()
    approve_rules(db, sync, db.query(m.User).filter_by(role="owner").one().id)
    sync.state = "active"
    db.commit()
    return sync


def copied(db, sync, event, add, target, **kw):
    link = m.CalendarLink(source_calendar_id=event.calendar_id, source_external_id=event.external_id, target_calendar_id=target.id, target_external_id="copy", label="x:1", source_version="1", state="active", sync_id=sync.id)
    for k, v in kw.items():
        setattr(link, k, v)
    db.add(link)
    db.commit()
    add(target, "copy", "Busy", event.starts_at, label="x:1")
    return link


def test_an_event_with_a_copy_or_a_meeting_record_is_shown_once(owner, db, world, ready, pair, add):  # noqa: F811
    first = add(ready["google"], "Dentist")
    copied(db, pair, first, add, ready["microsoft"])
    review = add(ready["microsoft"], "Review", start=AT + timedelta(days=1))
    owner.post(f"/calendar-events/{review.id}/meeting", {"client_id": world.a["id"]}, expect=201)
    owner.post("/meetings", {"client_id": world.a["id"], "title": "Walk-in", "starts_at": "2027-01-07T10:00:00Z", "meeting_type": "general"}, expect=201)
    rows = owner.get(WEEK, expect=200)
    assert [(x["title"], x["kind"], x["source"]) for x in rows] == [("Dentist", "event", "google"), ("Review", "meeting", "microsoft"), ("Walk-in", "meeting", "stratum")]
    assert rows[1]["event_id"] == str(review.id) and rows[1]["client"] and rows[2]["ends_at"] is None and rows[2]["event_id"] is None


def test_days_are_london_days_and_an_event_that_ends_at_midnight_stays_on_its_day(owner, ready, add):  # noqa: F811
    c = ready["google"]
    add(c, "Holiday", start=datetime(2027, 1, 5, tzinfo=UTC), end=datetime(2027, 1, 7, tzinfo=UTC), all_day=True, start_date=date(2027, 1, 5), end_date=date(2027, 1, 7))
    add(c, "Late", start=datetime(2027, 1, 8, 22, tzinfo=UTC), end=datetime(2027, 1, 9, tzinfo=UTC))
    add(c, "Summer", start=datetime(2027, 7, 1, 23, 30, tzinfo=UTC), end=datetime(2027, 7, 2, 0, 30, tzinfo=UTC))
    rows = {x["title"]: (x["first_day"], x["last_day"]) for x in owner.get(WEEK) + owner.get("/calendar/items?start=2027-07-01T00:00:00Z&end=2027-07-03T00:00:00Z")}
    assert rows == {"Holiday": ("2027-01-05", "2027-01-06"), "Late": ("2027-01-08", "2027-01-08"), "Summer": ("2027-07-02", "2027-07-02")}


def test_the_period_is_checked(owner):
    assert owner.get("/calendar/items?start=2027-01-01T00:00:00Z&end=2027-06-01T00:00:00Z", expect=422)
    assert owner.get("/calendar/items?start=2027-01-02T00:00:00Z&end=2027-01-01T00:00:00Z", expect=422)


@pytest.mark.parametrize(
    "link, sync, state",
    [({}, {}, "in_step"), ({"source_version": "0"}, {}, "waiting"), ({"state": "pending"}, {}, "waiting"), ({}, {"state": "paused"}, "paused"), ({"state": "deleted"}, {}, "deleted"), ({"state": "kept"}, {}, "kept")],
)
def test_an_event_says_how_its_copy_stands(owner, db, ready, pair, add, link, sync, state):  # noqa: F811
    e = add(ready["google"], "Dentist")
    copied(db, pair, e, add, ready["microsoft"], **link)
    for k, v in sync.items():
        setattr(pair, k, v)
    db.commit()
    (copy,) = owner.get(f"/calendar-events/{e.id}")["copies"]
    assert (copy["calendar"], copy["source"], copy["state"], copy["says"]) == ("Test microsoft", "microsoft", state, "Busy")
    assert owner.get(WEEK)[0]["attention"] is False


def test_a_copy_that_waits_for_a_decision_marks_its_event(owner, db, ready, pair, add):  # noqa: F811
    e = add(ready["google"], "Dentist")
    link = copied(db, pair, e, add, ready["microsoft"])
    db.add(m.CalendarConflict(sync_id=pair.id, link_id=link.id, calendar_id=ready["microsoft"].id, kind="copy_changed", open_key="k"))
    db.commit()
    assert owner.get(f"/calendar-events/{e.id}")["copies"][0]["state"] == "decide" and owner.get(WEEK)[0]["attention"] is True


def test_the_same_event_in_two_calendars_names_the_other_one(owner, ready, add):  # noqa: F811
    a = add(ready["google"], "One", ical_uid="same")
    add(ready["microsoft"], "Two", ical_uid="same")
    assert len(owner.get(WEEK)) == 1 and owner.get(f"/calendar-events/{a.id}")["also_in"] == ["Test microsoft"]


def test_an_event_says_why_it_cannot_be_changed(owner, db, ready, add):  # noqa: F811
    c = ready["google"]
    mine, theirs = add(c, "Mine"), add(c, "Theirs", organiser="lee@example.com", attendees=["lee@example.com"], is_organiser=False)
    look = lambda e: (lambda x: (x["can_change"], x["why_not"]))(owner.get(f"/calendar-events/{e.id}"))  # noqa: E731
    assert look(mine) == (True, None)
    assert look(theirs) == (False, "Someone else organises this event. Answer or change it in your calendar")
    assert [x["name"] for x in owner.get("/calendar-writing/calendars")] == ["Test google", "Test microsoft"]
    ready["google"].is_test = False
    db.commit()
    assert look(mine) == (False, "Only calendars that you marked as test calendars can be changed")
    assert [x["name"] for x in owner.get("/calendar-writing/calendars")] == ["Test microsoft"]
    put_setting(db, "calendar_writing", {"mode": "off"})
    db.commit()
    assert look(mine) == (False, "Changing calendars is switched off") and owner.get("/calendar-writing/calendars") == []


def test_another_person_sees_only_their_client_and_no_calendar_names(owner, db, http, world, ready, pair, add):  # noqa: F811
    from conftest import sign_in

    shared = add(ready["google"], "Shared", client_id=world.a["id"])
    private = add(ready["google"], "Private")
    copied(db, pair, shared, add, ready["microsoft"])
    other = sign_in(db, http, role="member", email="lee@consultant.example")
    db.add(m.ClientAccess(user_id=other.user.id, client_id=world.a["id"]))
    db.commit()
    (row,) = other.get(WEEK, expect=200)
    assert row["title"] == "Shared" and row["calendar"] is None and row["calendar_id"] is None
    seen = other.get(f"/calendar-events/{shared.id}")
    assert seen["account"] is None and seen["calendar"] is None and seen["copies"] == [] and seen["can_change"] is False
    other.get(f"/calendar-events/{private.id}", expect=404)
    other.get("/calendar-writing/calendars", expect=403)


def test_a_failed_change_can_be_taken_off_the_list_but_one_in_doubt_cannot(owner, db, ready):  # noqa: F811
    ids = {}
    for state in ("failed", "uncertain"):
        box = m.Outbox(topic=cw.ACTION, idempotency_key=state, state=state, payload={"action": "create", "calendar_id": str(ready["google"].id), "link_id": None, "fields": {"title": "Planning"}, "guests": [], "error": "No"})
        db.add(box)
        db.flush()
        ids[state] = box.id
    db.commit()
    owner.post(f"/calendar-changes/{ids['uncertain']}/dismiss", expect=409)
    owner.post(f"/calendar-changes/{ids['failed']}/dismiss", expect=204)
    owner.post(f"/calendar-changes/{ids['uncertain']}/dismiss", expect=409)
    assert [x["state"] for x in owner.get("/calendar-changes")] == ["uncertain"]
    db.expire_all()
    assert db.get(m.Outbox, ids["failed"]).payload["fields"] == {}


# --- My Day and preparation -------------------------------------------------------------------------------------
def test_my_day_lists_tomorrow_and_what_happens_at_the_same_time(owner, world, ready, add):  # noqa: F811
    c = ready["google"]
    late = AT + timedelta(days=1)
    add(c, "Dentist", start=late)
    add(c, "Free lunch", start=late, availability="free")
    add(c, "Holiday", start=late.replace(hour=0), end=late.replace(hour=0) + timedelta(days=1), all_day=True)
    add(c, "Straight after", start=late + timedelta(hours=1))
    owner.post("/meetings", {"client_id": world.a["id"], "title": "Review", "starts_at": "2027-01-06T09:30:00Z", "ends_at": "2027-01-06T09:45:00Z", "meeting_type": "general"}, expect=201)
    day = owner.get("/my-day?on=2027-01-05")
    assert day["agenda"] == [] and [a["title"] for a in day["tomorrow"]] == ["Holiday", "Dentist", "Free lunch", "Review", "Straight after"]
    (clash,) = day["clashes"]
    assert (clash["title"], clash["starts_at"][11:16], clash["ends_at"][11:16]) == ("Dentist and Review", "09:30", "09:45")
    assert owner.get("/my-day?on=2027-01-06")["clashes"] == day["clashes"]


def test_my_day_lists_meetings_that_nobody_prepared(owner, world, ready, add):  # noqa: F811
    c = ready["google"]
    add(c, "Personal", start=AT)
    add(c, "Client call", start=AT, client_id=world.a["id"])
    add(c, "Too far", start=AT + timedelta(days=9), client_id=world.a["id"])
    row = owner.post("/meetings", {"client_id": world.a["id"], "title": "Review", "starts_at": "2027-01-06T09:00:00Z", "meeting_type": "general"}, expect=201)
    look = lambda: [(x["title"], x["basis"]) for x in owner.get("/my-day?on=2027-01-04")["to_prepare"]]  # noqa: E731
    assert look() == [("Client call", "No meeting record yet"), ("Review", "No preparation yet")]
    owner.post(f"/meetings/{row['id']}/prepare")
    assert look() == [("Client call", "No meeting record yet")]


def test_the_week_gives_times_and_shows_an_event_on_each_of_its_days(owner, ready, add):  # noqa: F811
    c = ready["google"]
    add(c, "Night", start=AT.replace(hour=22), end=AT.replace(hour=2) + timedelta(days=1))
    add(c, "Holiday", start=AT.replace(hour=0), end=AT.replace(hour=0) + timedelta(days=2), all_day=True)
    days = {d["date"]: [(i["title"], i["all_day"], i["continues"]) for i in d["items"]] for d in owner.get("/my-day/week?on=2027-01-05")["days"]}
    assert days["2027-01-05"] == [("Holiday", True, False), ("Night", False, False)] and days["2027-01-06"] == [("Holiday", True, True), ("Night", False, True)] and days["2027-01-07"] == []


def test_a_meeting_record_hangs_on_the_original_and_never_on_a_copy(owner, db, world, ready, pair, add):  # noqa: F811
    e = add(ready["google"], "Dentist")
    copied(db, pair, e, add, ready["microsoft"])
    copy = db.query(m.CalendarEvent).filter_by(external_id="copy").one()
    row = owner.post(f"/calendar-events/{copy.id}/meeting", {"client_id": world.a["id"]}, expect=201)
    assert row["calendar_event_id"] == str(e.id) and row["title"] == "Dentist"
    owner.post(f"/calendar-events/{e.id}/meeting", {"client_id": world.a["id"]}, expect=409)


def test_a_copy_without_its_original_gets_no_meeting_record(owner, db, world, ready, pair, add):  # noqa: F811
    e = add(ready["google"], "Dentist")
    copied(db, pair, e, add, ready["microsoft"])
    copy = db.query(m.CalendarEvent).filter_by(external_id="copy").one()
    db.delete(e)
    db.commit()
    owner.post(f"/calendar-events/{copy.id}/meeting", {"client_id": world.a["id"]}, expect=409)


@pytest.fixture
def filed(db, owner, world):
    """The same kinds of record in case A, for client A outside a matter, in another case of client A, and for client B."""
    a, b = world.a["id"], world.b["id"]
    other = owner.post("/matters", {"client_id": a, "type": "er_case", "subtype": "grievance", "title": "Another case"})["id"]
    for name, client, matter in (("case", a, world.case_a["id"]), ("loose", a, None), ("other", a, other), ("birch", b, world.case_b["id"])):
        where = {"client_id": client, "matter_id": matter}
        owner.post("/meetings", {**where, "title": f"{name} meeting", "starts_at": "2026-11-02T10:00:00Z", "meeting_type": "general"}, expect=201)
        owner.post("/tasks", {**where, "title": f"{name} task"})
        owner.post("/commitments", {**where, "text": f"{name} promise", "direction": "ours"})
        db.add(m.Email(**where, subject=f"{name} email", channel="phone"))
        db.add(m.Document(**where, title=f"{name} document"))
        source = m.Source(**where, title=f"{name} file", access_scope="matter" if matter else "client")
        db.add(source)
        db.flush()
        db.add(m.SourceVersion(source_id=source.id, client_id=client, number=1, filename="a.txt", mime="text/plain", size=1, sha256="0" * 64, pointer=f"x/{name}"))
        if matter:
            db.add(m.MatterSource(client_id=client, matter_id=matter, source_id=source.id))
    db.commit()


def packed(owner, client, matter):
    row = owner.post("/meetings", {"client_id": client, "matter_id": matter, "title": "Now", "starts_at": "2027-01-05T10:00:00Z", "meeting_type": "general"}, expect=201)
    return row, owner.post(f"/meetings/{row['id']}/prepare")["content"]


@pytest.mark.parametrize("name", ["case", "loose"])
def test_a_pack_holds_only_what_belongs_to_the_same_client_and_matter(owner, world, filed, name):
    _, c = packed(owner, world.a["id"], world.case_a["id"] if name == "case" else None)
    found = [c["meetings"][0]["title"], c["tasks"][0]["title"], c["commitments"][0]["text"], c["emails"][0]["subject"], c["documents"][0]["title"], c["files"][0]["title"]]
    assert found == [f"{name} {x}" for x in ("meeting", "task", "promise", "email", "document", "file")]
    assert all(len(c[k]) == 1 for k in ("meetings", "tasks", "commitments", "emails", "documents", "files"))
    assert c["scope"] == ("matter" if name == "case" else "client")


def test_a_pack_that_names_an_erased_record_goes_with_it(owner, db, world, filed):
    row, _ = packed(owner, world.a["id"], world.case_a["id"])
    kept, _ = packed(owner, world.b["id"], world.case_b["id"])
    task = next(t for t in owner.get("/tasks?limit=100")["items"] if t["title"] == "case task")
    owner.post(f"/tasks/{task['id']}/archive", version=task["version"])
    approval = owner.post("/ops/erase/request", {"kind": "tasks", "id": task["id"]})
    owner.approve(approval)
    owner.post(f"/approvals/{approval['id']}/execute")
    assert owner.get(f"/meetings/{row['id']}/pack") is None and owner.get(f"/meetings/{kept['id']}/pack")
