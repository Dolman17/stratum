"""Changing calendars: off by default, approved exactly, written once, and recovered when a reply is lost. Everything is simulated."""

import json
import uuid
from datetime import timedelta

import pytest
from fake_calendars import ME, NOON, Calendars, approve_rules, iso
from stratum import models as m
from stratum.integrations import calendar_write as cw
from stratum.integrations.calendar_sync import Direction, Rules
from stratum.jobs import enqueue
from stratum.services import ops
from stratum.services.ops import put_setting

PERSONAL = "microsoft_calendar"
BOTH = pytest.mark.parametrize("who", ["google", "microsoft"])


@pytest.fixture
def cal(replay):
    c = Calendars()
    replay(c)
    return c


@pytest.fixture
def ready(db, account):
    """A test calendar at each provider, with writing switched on for test calendars."""
    put_setting(db, "calendar_writing", {"mode": "test"})
    out = {}
    for who, name in (("google", ME), ("microsoft", "ms")):
        row = account(who)
        row.capabilities = {"calendar_read": True, "calendar_list": True, "calendar_write": True}
        if who == "microsoft":
            row.application, row.external_account = PERSONAL, "rowan@home.example"
        c = m.Calendar(account_id=row.id, external_id=name, name=f"Test {who}", access="owner", is_primary=True, is_read=True, is_test=True)
        db.add(c)
        db.flush()
        out[who] = c
    db.commit()
    return out


@pytest.fixture
def read(db, work):
    def run(calendar):
        enqueue(db, "sync.calendar", {"account_id": str(calendar.account_id)})
        db.commit()
        work("ingestion")
        db.expire_all()

    return run


def times(days=1, hours=1):
    start = NOON + timedelta(days=days)
    return {"starts_at": iso(start), "ends_at": iso(start + timedelta(hours=hours))}


def go(owner, approval):
    owner.approve(approval)
    return owner.post(f"/approvals/{approval['id']}/execute")


def make(owner, calendar, **kw):
    return owner.post("/calendar-changes", {"action": "create", "calendar_id": str(calendar.id), "title": "Planning", **times(), **kw})


def live(cal, name):
    return [e for e in cal.store.get(name, {}).values() if not e["gone"]]


def stored(db, title="Planning"):
    db.expire_all()
    return db.query(m.CalendarEvent).filter_by(title=title).one()


NAME = {"google": ME, "microsoft": "ms"}


# --- Off --------------------------------------------------------------------------------------------------------
def test_writing_is_off_and_not_even_offered(owner, db, account, cal, ready):
    db.query(m.Setting).filter_by(key="calendar_writing").delete()
    db.commit()
    assert owner.post("/calendar-changes", {"action": "create", "calendar_id": str(ready["google"].id), "title": "x", **times()}, expect=409)["code"] == "calendar_writing_off"
    owner.call("PUT", f"/integrations/{PERSONAL}/setup", json={"client_id": "a", "client_secret": "synthetic"})
    for name in ("google", PERSONAL):
        assert "calendar_write" not in next(p for p in owner.get("/integrations") if p["provider"] == name)["scope_sets"]
        assert owner.post(f"/integrations/{name}/connect", {"scope_set": "calendar_write"}, expect=409)["code"] == "calendar_writing_off"
    assert cal.writes == []


def test_switching_off_stops_a_change_that_was_already_approved(owner, db, cal, ready, work):
    ask = make(owner, ready["google"])
    owner.approve(ask)
    owner.post(f"/approvals/{ask['id']}/execute")
    put_setting(db, "calendar_writing", {"mode": "off"})
    db.commit()
    work("ingestion")
    assert cal.writes == []
    assert owner.get("/calendar-changes")[0]["state"] == "failed"


@pytest.mark.parametrize("change,code", [({"is_test": False}, "not_a_test_calendar"), ({"access": "writer"}, "calendar_not_writable")])
def test_only_own_test_calendars_can_be_changed(owner, db, cal, ready, change, code):
    for k, v in change.items():
        setattr(ready["google"], k, v)
    db.commit()
    assert owner.post("/calendar-changes", {"action": "create", "calendar_id": str(ready["google"].id), "title": "x", **times()}, expect=409)["code"] == code


def test_only_the_owner_can_prepare_a_change(db, http, cal, ready):
    from conftest import sign_in

    sign_in(db, http, "member").post("/calendar-changes", {"action": "create", "calendar_id": str(ready["google"].id), "title": "x", **times()}, expect=403)


# --- Create, change, delete -------------------------------------------------------------------------------------
@BOTH
def test_an_approved_event_is_made_changed_and_deleted(owner, db, cal, ready, work, read, who):
    calendar = ready[who]
    ask = make(owner, calendar, location="Room 1", description="Bring notes", availability="free", private=True)
    assert ask["summary"]["calendar"] == f"Test {who}" and "London time" in ask["summary"]["new_event"]["when"]
    work("ingestion")
    assert cal.writes == [], "Nothing is written before approval"
    go(owner, ask)
    work("ingestion")
    e = stored(db)
    assert (e.location, e.description, e.availability, e.visibility) == ("Room 1", "Bring notes", "free", "private")
    assert len(live(cal, NAME[who])) == 1 and e.label.count(":") == 1

    ask = owner.post("/calendar-changes", {"action": "change", "event_id": str(e.id), "title": "Planning 2", "location": "Room 1", **times(2)})
    assert set(ask["summary"]["change"]) == {"title", "when"} and ask["summary"]["change"]["title"] == {"from": "Planning", "to": "Planning 2"}
    go(owner, ask)
    work("ingestion")
    sent = cal.writes[-1][3]
    assert not {"location", "description", "body"} & set(sent), "Only what changes is sent"
    e = stored(db, "Planning 2")
    assert e.starts_at == NOON + timedelta(days=2) and e.location == "Room 1"
    read(calendar)
    assert db.query(m.CalendarEvent).count() == 1

    go(owner, owner.post("/calendar-changes", {"action": "delete", "event_id": str(e.id)}))
    work("ingestion")
    assert live(cal, NAME[who]) == [] and stored(db, "Planning 2").status == "cancelled"
    assert [w[0] for w in cal.writes] == ["POST", "PATCH", "DELETE"]
    assert "Planning" not in json.dumps([b.payload for b in db.query(m.Outbox)]), "The content is not kept after it was written"


@BOTH
def test_an_all_day_event_keeps_its_dates(owner, db, cal, ready, work, read, who):
    calendar = ready[who]
    ask = owner.post("/calendar-changes", {"action": "create", "calendar_id": str(calendar.id), "title": "Planning", "start_date": "2027-03-27", "end_date": "2027-03-29"})
    assert ask["summary"]["new_event"]["when"] == "27 March 2027 to 29 March 2027, all day"
    go(owner, ask)
    work("ingestion")
    e = stored(db)
    assert e.all_day and (str(e.start_date), str(e.end_date)) == ("2027-03-27", "2027-03-30")
    go(owner, owner.post("/calendar-changes", {"action": "change", "event_id": str(e.id), **times()}))
    work("ingestion")
    e = stored(db)
    assert not e.all_day and e.start_date is None and e.starts_at == NOON + timedelta(days=1)


def test_times_must_make_sense(owner, db, cal, ready):
    base = {"action": "create", "calendar_id": str(ready["google"].id), "title": "x"}
    for bad in ({}, {"starts_at": iso(NOON), "ends_at": iso(NOON)}, {"starts_at": iso(NOON)}, {**times(), "start_date": "2027-01-01", "end_date": "2027-01-01"}, {"start_date": "2027-01-02", "end_date": "2027-01-01"}, {**times(), "title": " "}):
        owner.post("/calendar-changes", {**base, **bad}, expect=422)


def test_an_approval_covers_one_exact_change_once(owner, db, cal, ready, work):
    ask = make(owner, ready["google"])
    owner.post(f"/approvals/{ask['id']}/execute", expect=409)
    box = db.query(m.Outbox).filter_by(topic="calendar.write").one()
    box.payload = {**box.payload, "fields": {**box.payload["fields"], "title": "Something else"}}
    db.commit()
    owner.approve(ask)
    assert owner.post(f"/approvals/{ask['id']}/execute", expect=409)["code"] == "payload_changed"
    ask = make(owner, ready["google"])
    go(owner, ask)
    owner.post(f"/approvals/{ask['id']}/execute", expect=409)
    work("ingestion")
    assert len(cal.writes) == 1


# --- Guests -----------------------------------------------------------------------------------------------------
@BOTH
def test_guests_who_are_emailed_are_shown_first(owner, db, cal, ready, work, read, who):
    guests = {"attendees": [{"email": "mara@example.com"}], "organizer": {"email": ME, "self": True}} if who == "google" else {"attendees": [{"emailAddress": {"address": "mara@example.com"}}], "organizer": {"emailAddress": {"address": "alias@outlook.example"}}, "isOrganizer": True}
    cal.put(NAME[who], "e1", title="Planning", raw=guests)
    read(ready[who])
    ask = owner.post("/calendar-changes", {"action": "change", "event_id": str(stored(db).id), **times(3)})
    assert ask["summary"]["guests_who_are_emailed"] == ["mara@example.com"]
    go(owner, ask)
    work("ingestion")
    if who == "google":
        assert cal.writes[0][4]["sendUpdates"] == "all"
    assert "attendees" not in cal.writes[0][3]


@BOTH
def test_somebody_elses_meeting_cannot_be_changed(owner, db, cal, ready, read, who):
    raw = {"organizer": {"email": "mara@example.com"}} if who == "google" else {"organizer": {"emailAddress": {"address": "mara@example.com"}}, "isOrganizer": False}
    cal.put(NAME[who], "e1", title="Planning", raw=raw)
    read(ready[who])
    for body in ({"action": "delete"}, {"action": "change", "title": "Mine"}):
        assert owner.post("/calendar-changes", {**body, "event_id": str(stored(db).id)}, expect=409)["code"] == "not_organiser"


def test_the_link_to_an_online_meeting_is_not_overwritten(owner, db, cal, ready, read):
    cal.put("ms", "e1", title="Planning", raw={"onlineMeeting": {"joinUrl": "https://teams.live.com/x"}, "isOrganizer": True})
    read(ready["microsoft"])
    assert owner.post("/calendar-changes", {"action": "change", "event_id": str(stored(db).id), "description": "New"}, expect=409)["code"] == "keeps_meeting_link"


# --- Lost replies -----------------------------------------------------------------------------------------------
@BOTH
def test_a_lost_reply_never_makes_a_second_event(owner, db, cal, ready, work, who):
    cal.lose = 1
    go(owner, make(owner, ready[who]))
    work("ingestion")
    assert db.query(m.CalendarEvent).count() == 0
    work("ingestion", due=True)
    assert len(live(cal, NAME[who])) == 1 and len(cal.writes) == 1, "It was found, not made again"
    assert stored(db).external_id == live(cal, NAME[who])[0]["id"]


@BOTH
@pytest.mark.parametrize("action", ["change", "delete"])
def test_a_lost_reply_to_a_change_is_recognised(owner, db, cal, ready, work, read, who, action):
    cal.put(NAME[who], "e1", title="Planning")
    read(ready[who])
    cal.lose = 1
    go(owner, owner.post("/calendar-changes", {"action": action, "event_id": str(stored(db).id), **({"title": "Planning 2"} if action == "change" else {})}))
    work("ingestion")
    work("ingestion", due=True)
    assert len(cal.writes) == 1 and owner.get("/calendar-changes") == []
    assert stored(db, "Planning 2" if action == "change" else "Planning").status == ("confirmed" if action == "change" else "cancelled")


def test_microsoft_accepting_a_change_without_showing_it_is_not_a_failure(owner, db, cal, ready, work, read):
    cal.put("ms", "e1", title="Planning")
    read(ready["microsoft"])
    go(owner, owner.post("/calendar-changes", {"action": "change", "event_id": str(stored(db).id), "title": "Planning 2"}))
    real = cal.write

    def write(*a):
        cal.fault["e1"] = 503
        return real(*a)

    cal.write = write
    work("ingestion")
    cal.fault.clear()
    work("ingestion", due=True)
    assert len(cal.writes) == 1 and stored(db, "Planning 2")


@BOTH
def test_a_refusal_is_tried_again(owner, db, cal, ready, work, who):
    cal.refuse = 2
    go(owner, make(owner, ready[who]))
    for _ in range(3):
        work("ingestion", due=True)
    assert len(live(cal, NAME[who])) == 1 and len(cal.writes) == 3


@BOTH
def test_when_it_stays_unclear_a_person_is_told_and_can_check(owner, db, cal, ready, work, who):
    cal.lose = 1
    go(owner, make(owner, ready[who]))
    work("ingestion")
    cal.fault[NAME[who]] = 503
    for _ in range(cw.ATTEMPTS):
        work("ingestion", due=True)
    change = owner.get("/calendar-changes")[0]
    assert change["state"] == "uncertain" and change["title"] == "Planning"
    assert "not confirmed" in db.query(m.Notification).filter_by(kind="calendar").one().title
    cal.fault.clear()
    owner.post(f"/calendar-changes/{change['id']}/check")
    work("ingestion")
    assert owner.get("/calendar-changes") == [] and len(live(cal, NAME[who])) == 1 and len(cal.writes) == 1
    owner.post(f"/calendar-changes/{change['id']}/check", expect=409)


def test_an_expired_sign_in_after_a_lost_reply_stays_in_doubt(owner, db, cal, ready, work):
    cal.lose = 1
    go(owner, make(owner, ready["google"]))
    work("ingestion")
    cal.fault[ME] = 401
    work("ingestion", due=True)
    assert owner.get("/calendar-changes")[0]["state"] == "uncertain"


def test_an_event_deleted_by_hand_after_a_lost_reply_is_not_made_again(owner, db, cal, ready, work):
    cal.lose = 1
    go(owner, make(owner, ready["google"]))
    work("ingestion")
    cal.remove(ME, live(cal, ME)[0]["id"])
    work("ingestion", due=True)
    assert len(cal.writes) == 1 and live(cal, ME) == []


# --- Changed in the meantime ------------------------------------------------------------------------------------
@BOTH
@pytest.mark.parametrize("action", ["change", "delete"])
def test_a_newer_version_is_never_overwritten(owner, db, cal, ready, work, read, who, action):
    e = cal.put(NAME[who], "e1", title="Planning")
    read(ready[who])
    ask = owner.post("/calendar-changes", {"action": action, "event_id": str(stored(db).id), **({"location": "Room 2"} if action == "change" else {})})
    e["title"] = "Changed on the phone"
    cal.touch(NAME[who], e)
    go(owner, ask)
    work("ingestion")
    assert cal.writes == [] and len(live(cal, NAME[who])) == 1
    assert "changed in the meantime" in owner.get("/calendar-changes")[0]["error"]


def test_after_a_lost_reply_a_later_edit_is_kept_and_the_doubt_is_said(owner, db, cal, ready, work, read):
    e = cal.put(ME, "e1", title="Planning")
    read(ready["google"])
    cal.lose = 1
    go(owner, owner.post("/calendar-changes", {"action": "change", "event_id": str(stored(db).id), "title": "Planning 2"}))
    work("ingestion")
    e["title"] = "Planning 3"
    cal.touch(ME, e)
    work("ingestion", due=True)
    assert e["title"] == "Planning 3" and len(cal.writes) == 1
    assert "had no reply" in owner.get("/calendar-changes")[0]["error"]


def test_the_audit_names_no_event_and_no_guest(owner, db, cal, ready, work, caplog):
    caplog.set_level("DEBUG")
    go(owner, make(owner, ready["google"], title="Turnstone review", description="Turnstone notes"))
    work("ingestion")
    assert "Turnstone" not in json.dumps([a.details for a in db.query(m.AuditEvent)], default=str) + caplog.text


def test_google_refuses_a_change_that_arrives_too_late(owner, db, cal, ready, work, read):
    """The event changes between Stratum's last look and its write."""
    e = cal.put(ME, "e1", title="Planning")
    read(ready["google"])
    go(owner, owner.post("/calendar-changes", {"action": "change", "event_id": str(stored(db).id), "title": "Planning 2"}))
    real = cal.write

    def write(*a):
        cal.touch(ME, e)
        return real(*a)

    cal.write = write
    work("ingestion")
    assert e["title"] == "Planning" and owner.get("/calendar-changes")[0]["state"] == "failed"


# --- Copies -----------------------------------------------------------------------------------------------------
@pytest.fixture
def link(owner, db, cal, ready, read):
    cal.put(ME, "source", title="Secret client meeting")
    read(ready["google"])
    sync = m.CalendarSync(first_calendar_id=ready["google"].id, second_calendar_id=ready["microsoft"].id, rules=Rules(to_second=Direction()).model_dump(), next_run_at=m.now() + timedelta(days=1))
    db.add(sync)
    db.flush()
    row = m.CalendarLink(source_calendar_id=ready["google"].id, source_external_id="source", target_calendar_id=ready["microsoft"].id, label=cw.new_label(db), sync_id=sync.id)
    db.add(row)
    row.by = approve_rules(db, sync, owner.user.id)
    db.commit()
    return row


BUSY = {"title": "Busy", "location": None, "description": None, "availability": "busy", "private": True, "all_day": False, "start": (NOON + timedelta(days=1)).isoformat(), "end": (NOON + timedelta(days=1, hours=1)).isoformat()}


def test_a_copy_is_linked_labelled_quiet_and_shown_nowhere_twice(owner, db, cal, ready, link, work, read):
    cal.lose = 1
    cw.write_copy(db, link, "create", BUSY, link.by)
    db.commit()
    work("ingestion")
    work("ingestion", due=True)
    db.refresh(link)
    assert link.state == "active" and link.target_external_id == live(cal, "ms")[0]["id"] and link.target_version and link.fingerprint
    body = cal.writes[0][3]
    assert body["isReminderOn"] is False and "attendees" not in body and "Secret" not in json.dumps(body)
    read(ready["microsoft"])
    q = {"start": iso(NOON), "end": iso(NOON + timedelta(days=5))}
    assert [e["title"] for e in owner.call("GET", "/calendar-events", params=q)] == ["Secret client meeting"]
    cw.write_copy(db, link, "change", {"title": "Busy 2"}, link.by)
    db.commit()
    work("ingestion")
    assert live(cal, "ms")[0]["title"] == "Busy 2"
    db.refresh(link)
    cw.write_copy(db, link, "delete", {}, link.by)
    db.commit()
    work("ingestion")
    db.refresh(link)
    assert link.state == "removed" and live(cal, "ms") == [] and len(live(cal, ME)) == 1


def test_a_copy_that_was_changed_by_hand_is_held(db, cal, ready, link, work):
    cw.write_copy(db, link, "create", BUSY, link.by)
    db.commit()
    work("ingestion")
    e = live(cal, "ms")[0]
    e["title"] = "Edited"
    cal.touch("ms", e)
    db.refresh(link)
    cw.write_copy(db, link, "change", {"title": "Busy 2"}, link.by)
    db.commit()
    work("ingestion")
    db.refresh(link)
    assert link.state == "held" and e["title"] == "Edited"
    assert db.query(m.Notification).filter_by(kind="calendar").count() == 0


def test_one_event_has_one_copy_in_a_calendar(db, link):
    from sqlalchemy.exc import IntegrityError

    db.add(m.CalendarLink(source_calendar_id=link.source_calendar_id, source_external_id="source", target_calendar_id=link.target_calendar_id, label="x"))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


# --- Permanent removal ------------------------------------------------------------------------------------------
def test_erasing_an_event_removes_its_copy_and_the_previews(owner, world, db, cal, ready, link, work):
    cw.write_copy(db, link, "create", BUSY, link.by)
    db.commit()
    work("ingestion")
    go(owner, make(owner, ready["google"], title="Turnstone review"))
    work("ingestion")
    for title, copies in (("Secret client meeting", 2), ("Turnstone review", 1)):
        e = stored(db, title)
        owner.post("/calendar-changes", {"action": "change", "event_id": str(e.id), "location": "Turnstone room"})
        meeting = owner.post(f"/calendar-events/{e.id}/meeting", {"client_id": world.a["id"]})
        owner.post(f"/meetings/{meeting['id']}/archive", version=meeting["version"])
        ask = owner.post("/ops/erase/request", {"kind": "meetings", "id": meeting["id"]})
        assert ask["summary"]["removed"]["Calendar entries"] == copies
        go(owner, ask)
    db.expire_all()
    left = json.dumps([[a.summary for a in db.query(m.Approval)], [b.payload for b in db.query(m.Outbox)]])
    assert "Turnstone" not in left and "Secret" not in left
    assert db.query(m.CalendarEvent).count() == 0


def test_a_change_that_nobody_approved_is_forgotten(owner, db, ready, cal, work):
    make(owner, ready["google"])
    go(owner, make(owner, ready["google"], title="Approved, and still waiting"))
    for box in db.query(m.Outbox).filter_by(topic="calendar.write"):
        box.created_at = m.now() - timedelta(days=3)
    db.commit()
    ops.maintenance(db, enqueue(db, "ops.maintenance"))
    db.commit()
    assert db.query(m.Outbox).filter_by(topic="calendar.write").one().payload["fields"]["title"] == "Approved, and still waiting"


def test_an_approved_change_cannot_be_retried_from_background_work(owner, db, ready, cal, work):
    go(owner, make(owner, ready["google"]))
    job = db.query(m.Job).filter_by(kind="calendar.write").one()
    owner.post(f"/ops/jobs/{job.id}/cancel", expect=409)
    assert uuid.UUID(str(job.id))
