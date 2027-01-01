"""How far the AI has got is measured, and what is not known is not shown. Made-up data only."""

import uuid

from sqlalchemy import select
from stratum import models as m
from stratum.services import progress
from test_hearings import CASE, case, reader  # noqa: F401


def look(case):  # noqa: F811
    out = case.api.get(f"/matters/{case.id}/ai-progress")
    return {x["key"]: x for x in out["items"]}, out


def test_nothing_is_shown_when_nothing_happens(case):  # noqa: F811
    assert set(look(case)[0]) <= {"files"}  # The linked folder may still be fetching; the AI has nothing to show.


def test_reading_is_followed_part_by_part(case):  # noqa: F811
    case.box.put(f"{CASE}/Long.txt", "\n\n".join(f"Paragraph {n}. " + "The mill was busy that day. " * 30 for n in range(40)).encode())
    seen = []
    case.reader.before = lambda: seen.append(look(case)[0])
    case.run()
    reading = [x["reading"] for x in seen if "reading" in x and x["reading"]["state"] == "running"]
    percents = [x["percent"] for x in reading]
    assert percents == sorted(percents) and len(set(percents)) > 2 and percents[-1] < 100
    parts = [x for x in reading if "Long.txt, part" in (x["detail"] or "")]
    assert len(parts) > 2 and "with the local AI" in parts[0]["detail"] and parts[0]["since"] and "of 4 documents" in parts[0]["text"]
    assert reading[0]["minutes_left"] is None and parts[-1]["minutes_left"] == 1  # An estimate only after something was timed.
    end, out = look(case)
    assert end["reading"]["state"] == "done" and end["reading"]["percent"] == 100 and not out["active"]


def test_the_script_counts_its_issues(case):  # noqa: F811
    case.api.post("/allegations", {"matter_id": str(case.id), "text": "Left the gate open on 2 November 2026"})
    seen = []
    case.reader.before = lambda: seen.append(look(case)[0])
    x = case.prepared()
    script = [s["script"] for s in seen if s.get("script", {}).get("state") == "running"]
    assert {"Part 1 of 2", "Part 2 of 2"} <= {s["text"] for s in script} and {s["percent"] for s in script} >= {0, 50}
    assert all(s["meeting_id"] == x["id"] for s in script)


def test_waiting_and_stopped_say_why(case, db):  # noqa: F811
    case.run()
    a = db.scalar(select(m.DocumentAnalysis).where(m.DocumentAnalysis.matter_id == case.id))
    a.status, a.read_passages, a.parts_done = "waiting", [], 0
    db.commit()
    now = look(case)[0]["reading"]
    assert now["state"] == "stopped" and "Analyse what is left" in now["detail"] and now["percent"] < 100
    case.api.post(f"/matters/{case.id}/analyse", {})
    now, out = look(case)
    assert now["reading"]["state"] == "waiting" and now["reading"]["detail"] == "Starts in a moment" and out["active"]
    other = m.Job(kind="ai.run", queue="gpu", status="running", payload={}, priority=10)
    db.add(other)
    db.commit()
    assert look(case)[0]["reading"]["detail"] == "Waiting for AI work outside this case to finish"  # And nothing about which.


def test_another_case_shows_none_of_it(case, owner, db):  # noqa: F811
    case.run()
    other = owner.post("/matters", {"client_id": case.world.a["id"], "type": "er_case", "subtype": "grievance", "title": "Another"})
    assert owner.get(f"/matters/{other['id']}/ai-progress") == {"active": False, "items": []}
    assert progress.of_case(db, uuid.UUID(other["id"]))["items"] == []
    owner.get("/matters/00000000-0000-4000-8000-000000000000/ai-progress", expect=404)
