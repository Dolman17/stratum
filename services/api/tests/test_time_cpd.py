"""Time, CPD and My Day (gates A15-A17)."""

import csv
import io
from datetime import UTC, datetime, timedelta

import pytest
from conftest import sign_in
from docx import Document
from openpyxl import load_workbook
from stratum import models as m
from stratum.db import new_session
from stratum.jobs import enqueue
from stratum.services import schedule


def entry(owner, world, a, b, **kw):
    return owner.post("/time/entries", {"client_id": world.a["id"], "matter_id": world.case_a["id"], "starts_at": a, "ends_at": b, "description": "Work", "category": "advice", "chargeable": True, **kw}, **{})


def test_overlap_needs_a_reason_and_totals_reconcile(owner, world):
    entry(owner, world, "2026-05-01T09:00:00Z", "2026-05-01T10:00:00Z")
    owner.post("/time/entries", {"client_id": world.a["id"], "starts_at": "2026-05-01T09:30:00Z", "ends_at": "2026-05-01T10:30:00Z", "description": "x"}, expect=409)
    entry(owner, world, "2026-05-01T09:30:00Z", "2026-05-01T10:30:00Z", overlap_reason="Two calls")
    entry(owner, world, "2026-05-01T11:00:00Z", "2026-05-01T11:20:00Z", chargeable=False, description="=HYPERLINK(1)")
    q = "start=2026-05-01&end=2026-05-01"
    r = owner.get(f"/time/report?{q}")
    assert (r["total_seconds"], r["chargeable_seconds"], r["non_chargeable_seconds"]) == (8400, 7200, 1200)
    for g in ("by_client", "by_matter", "by_category", "by_date"):
        assert sum(x["chargeable"] + x["non_chargeable"] for x in r[g]) == 8400
    rows = list(csv.DictReader(io.StringIO(owner.call("GET", f"/time/export?{q}&format=csv").content.decode("utf-8-sig"))))
    assert round(sum(float(x["Hours"]) for x in rows) * 3600) == 8400 and rows[-1]["Description"].startswith("'=")
    book = load_workbook(io.BytesIO(owner.call("GET", f"/time/export?{q}&format=xlsx").content))
    assert book.active.max_row >= 4


def test_one_timer_at_a_time(owner, world, db):
    owner.post("/time/timer", {"client_id": world.a["id"], "description": "Call"})
    owner.post("/time/timer", {"client_id": world.a["id"]}, expect=409)
    db.query(m.Timer).update({"started_at": m.now() - timedelta(minutes=10)})
    db.commit()
    done = owner.post("/time/timer/stop", {})
    assert 598 <= done["seconds"] <= 605 and done["origin"] == "timer" and owner.get("/time/timer") is None


def test_suggestions_count_only_after_approval_and_do_not_repeat(owner, world):
    now = m.now()
    x = owner.post("/meetings", {"matter_id": world.case_a["id"], "title": "Call", "starts_at": (now - timedelta(hours=2)).isoformat(), "ends_at": (now - timedelta(hours=1)).isoformat()})
    owner.post(f"/meetings/{x['id']}/complete")
    s = owner.post("/time/suggestions")
    assert len(s) == 1 and len(owner.post("/time/suggestions")) == 1
    day = f"start={(now - timedelta(days=1)).date()}&end={now.date()}"
    assert owner.get(f"/time/report?{day}")["total_seconds"] == 0
    owner.post(f"/time/entries/{s[0]['id']}/decide", {"approve": True})
    assert owner.get(f"/time/report?{day}")["total_seconds"] == 3600
    assert owner.post("/time/suggestions") == []


def test_cpd_flags_names_and_exports_confirmed_entries_only(owner, world, db, http):
    owner.post("/participants", {"matter_id": world.case_a["id"], "name": "Priya Nandakumar", "role": "witness"})
    c = owner.post("/cpd", {"occurred_on": "2026-05-01", "title": "Hearings", "kind": "learning", "reflection": "Priya Nandakumar at Alder Mill Ltd taught me patience.", "minutes": 60})
    assert c["anonymisation"] == "flagged" and len(c["anonymisation_flags"]) >= 2
    owner.post(f"/cpd/{c['id']}/approve", {"confirm_anonymised": False}, version=c["version"], expect=422)
    q = "/cpd/export?start=2026-01-01&end=2026-12-31"
    text = lambda: "\n".join(p.text for p in Document(io.BytesIO(owner.call("GET", q).content)).paragraphs)  # noqa: E731
    assert "patience" not in text()
    c = owner.patch(f"/cpd/{c['id']}", {"reflection": "A witness taught me patience."}, c["version"])
    assert c["anonymisation_flags"] == []
    owner.post(f"/cpd/{c['id']}/approve", {"confirm_anonymised": True}, version=c["version"])
    assert "A witness taught me patience." in text()
    other = sign_in(db, http, "member")
    assert other.get("/cpd") == []
    assert other.call("GET", f"/cpd/{c['id']}", expect=405) is not None
    owner.get("/cpd/suggestions")


def test_my_day_orders_work_and_shows_waiting(owner, world):
    mid, soon = world.case_a["id"], (m.now() + timedelta(hours=2)).isoformat()
    owner.post("/tasks", {"matter_id": mid, "title": "Urgent", "priority": "urgent", "due_at": soon})
    owner.post("/tasks", {"matter_id": mid, "title": "Chase", "state": "waiting", "waiting_for": "Payroll"})
    owner.post("/drafts", {"client_id": world.a["id"], "subject": "Unsent", "body": "x"})
    day = owner.get("/my-day")
    text = str(day)
    assert "Urgent" in text and "Payroll" in text and "Unsent" in text


def test_reminder_is_sent_once(owner, world, work, db):
    owner.post("/tasks", {"matter_id": world.case_a["id"], "title": "Ring back", "reminder_at": (m.now() - timedelta(minutes=1)).isoformat()})
    for _ in range(2):
        enqueue(db, "notify.reminders")
        db.commit()
        work()
    assert len([n for n in owner.get("/notifications") if "Ring back" in str(n)]) == 1


def test_digest_reports_are_made_once_per_day(owner, world, work, db):
    for _ in range(2):
        for kind in ("report.morning", "report.weekly", "report.tomorrow"):
            enqueue(db, kind, {"date": "2026-05-01"})
        db.commit()
        work()
    assert db.query(m.Report).filter_by(kind="morning_digest").count() == 1
    assert db.query(m.Job).filter(m.Job.status != "succeeded").count() == 0


def at(name, *when):
    s = next(x for x in schedule.DEFAULTS if x.name == name)
    return schedule.occurrence(s, datetime(*when, tzinfo=UTC))


def test_schedules_follow_london_time_over_clock_changes():
    assert at("morning", 2026, 3, 28, 6, 59) is None and at("morning", 2026, 3, 28, 7, 0)  # GMT
    assert at("morning", 2026, 3, 29, 5, 59) is None and at("morning", 2026, 3, 29, 6, 0)  # Summer time begins
    assert at("morning", 2026, 10, 24, 6, 0) and at("morning", 2026, 10, 25, 6, 30) is None and at("morning", 2026, 10, 25, 7, 0)
    s = schedule.Schedule("x", "x", "x", at="01:30")  # Missing in spring, repeated in autumn.
    keys = [schedule.occurrence(s, datetime(2026, 3, 29, 0, 0, tzinfo=UTC) + timedelta(minutes=5 * n)) for n in range(84)]
    assert {k[0] for k in keys if k and "03-29" in k[0]} == {"day:2026-03-29"} and keys[18][0] == "day:2026-03-29"  # 02:30 summer time
    keys = [schedule.occurrence(s, datetime(2026, 10, 25, 0, 0, tzinfo=UTC) + timedelta(minutes=5 * n)) for n in range(6, 60)]
    assert {k[0] for k in keys if k} == {"day:2026-10-25"}


def test_two_schedulers_never_queue_twice(db):
    from concurrent.futures import ThreadPoolExecutor

    now = datetime(2026, 5, 1, 6, 0, 30, tzinfo=UTC)

    def go(_):
        with new_session() as s:
            return schedule.tick(s, now)

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(go, range(8)))
    started = [name for r in results for name in r]
    assert len(started) == len(set(started)) and "morning" in started
    assert db.query(m.Job).count() == len(started)


@pytest.mark.parametrize("kind", ["briefing", "activity-report"])
def test_client_reports(owner, world, kind):
    path = f"/clients/{world.a['id']}/{kind}"
    out = owner.http.post(f"/api/v1{path}", headers={"X-CSRF-Token": owner.csrf, "Cookie": f"stratum_session={owner.token}"}, json={"period_start": "2026-05-01", "period_end": "2026-05-31"} if kind != "briefing" else None)
    assert out.is_success, out.text
    assert "Birch" not in out.text
