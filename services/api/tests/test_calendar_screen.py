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
