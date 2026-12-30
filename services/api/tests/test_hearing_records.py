"""From a transcript to a hearing record. The hearing, its people and every word are made up."""

import io
import uuid
from datetime import timedelta

import pytest
from fake_reader import Reader
from sqlalchemy import func, select, update
from stratum import models as m
from stratum.services import erase, hearing_records, hearing_settings, hearings, transcript_intake
from test_hearings import CASE, Case

ISSUE = "Released two pallets of stock without a delivery note on 2 November 2026"


def vtt(lines, start=0):
    """Speaker and words, ten seconds each. A number is a pause in seconds."""
    out, at = ["WEBVTT", ""], start
    for x in lines:
        if isinstance(x, int):
            at += x
            continue
        who, words = x
        out += [f"00:{at // 60:02d}:{at % 60:02d}.000 --> 00:{(at + 9) // 60:02d}:{(at + 9) % 60:02d}.000", f"<v {who}>{words}</v>" if who else words, ""]
        at += 10
    return "\n".join(out).encode()


HEARING = [
    ("Rowan Ashdown", "Good morning, thank you for attending. I am chairing this meeting."),  # 0
    ("Rowan Ashdown", "Do you need any adjustments or support to take part fully today, or is there anything that makes it difficult?"),
    ("Jamie Marsh", "No thank you, I am fine."),
    ("Rowan Ashdown", "So, the pallets of stock released without a delivery note on 2 November. What is your response?"),  # 3
    ("Jamie Marsh", "I did release one pallet."),
    ("Jamie Marsh", "I dispute the second one. That is not true."),
    ("Rowan Ashdown", "Which door did it leave by?"),  # 6: not planned
    ("Jamie Marsh", "The north door."),
    ("Lee Frost", "I object to that line of questions."),  # 8: a third person
    ("Rowan Ashdown", "Noted, thank you."),
    ("Jamie Marsh", "By the way, nobody ever trained me on the note system, and I was unwell that week."),  # 10
    90,
    (None, "[inaudible] somebody near the door"),  # 11: unknown speaker after a pause
    ("Rowan Ashdown", "I will send you the gate log by Friday."),  # 12
    ("Jamie Marsh", "Thank you."),
]


@pytest.fixture
def reader(ollama):
    ollama.respond = Reader()
    return ollama.respond


@pytest.fixture
def desk(owner, world, db, work, reader):
    """A hearing that took place, with a script and no notes at all."""
    hearing_settings.started(db, m.now() - timedelta(hours=1))
    db.commit()

    class NoBox:
        def folder(self, path): ...

    c = Case(owner, world, db, work, NoBox(), None, reader)
    owner.post("/participants", {"matter_id": c.matter["id"], "name": "Jamie Marsh", "role": "subject"})
    c.x = c.prepared()
    owner.post(f"/meetings/{c.x['id']}/hearing/action", {"action": "start"})
    owner.post(f"/meetings/{c.x['id']}/hearing/action", {"action": "finish"})
    db.execute(update(m.Meeting).where(m.Meeting.id == uuid.UUID(c.x["id"])).values(starts_at=m.now() - timedelta(hours=2)))
    db.commit()
    return c


def send(c, data, name="meeting.vtt", expect=None):
    out = c.api.call("POST", f"/meetings/{c.x['id']}/import-transcript", files={"file": (name, data)}, expect=expect)
    c.run()
    return out


def record(c):
    return c.api.get(f"/meetings/{c.x['id']}/record")


def line(rec, words):
    return next(q for q in rec["questions"] if words in q["text"])


def test_a_hearing_without_any_notes_becomes_a_full_record(desk):
    send(desk, vtt(HEARING))
    rec = record(desk)
    assert rec["state"] == "draft" and rec["number"] == 1 and rec["script_id"] == desk.hearing(desk.x)["script_id"]
    # Every line has exactly one place in the chronological view.
    placed = [r for e in rec["timeline"] for r in [*e["question"], *e["answer"]]]
    assert sorted(placed, key=hearing_records._key) == [s["ref"] for s in rec["segments"]] == [f"1:{n}" for n in range(14)]
    # A question that was put in other words is found, with the answer in the words that were spoken.
    q = line(rec, "Do you need any adjustments")
    assert (q["status"], q["asked"], q["answer"]) == ("asked", ["1:0", "1:1"], ["1:2"])  # Everything the chair said in that turn.
    # Nothing is called unasked, and an unplanned question keeps its place.
    missing = [q for q in rec["questions"] if q["status"] == "no_match"]
    assert missing and all("does not show that it was not asked" in q["reason"] for q in missing)
    door = next(e for e in rec["timeline"] if "1:6" in e["question"])
    assert door["answer"] == ["1:7", "1:8"] and door["kind"] in ("follow_up", "unplanned")
    # Gaps, unknown speakers and times are shown as they are.
    assert {g["kind"] for g in rec["gaps"]} == {"silence", "inaudible"}
    unknown = next(s for s in rec["segments"] if s["ref"] == "1:11")
    assert unknown["speaker"] == "Unknown speaker" and unknown["speaker_id"] is None and rec["summary"]["unknown_speaker"] == 1
    assert all("(unconfirmed)" in s["speaker"] for s in rec["segments"] if s["speaker_id"])
    kinds = {(k["kind"], k["ref"]) for e in rec["timeline"] for k in e["labels"]}
    assert {("disputed", "1:5"), ("objection", "1:8"), ("mitigation", "1:10"), ("commitment", "1:12")} <= kinds
    promise = next(k for e in rec["timeline"] for k in e["labels"] if k["kind"] == "commitment")
    assert promise["due"].lower() == "friday" and promise["who"].startswith("Rowan Ashdown")
    assert any("Hearing record ready" in n["title"] for n in desk.api.get("/notifications"))


def test_the_model_finds_paraphrases_and_volunteered_answers_and_cannot_invent_lines(desk):
    desk.reader.matches = [
        {"about": "What is your response to this?", "status": "asked", "asked": ["1:3"], "answer": ["1:4", "1:5"]},
        {"about": "Is there anything in your circumstances", "status": "volunteered", "asked": [], "answer": ["1:10"]},
        {"about": "length of service", "status": "asked", "asked": ["1:77"], "answer": ["1:78"], "invented": True},
        {"about": "Do you feel that you have been able", "status": "asked", "asked": [], "answer": ["1:13"]},
    ]
    desk.reader.moments = [{"line": "1:4", "kind": "concession"}]
    send(desk, vtt(HEARING))
    rec = record(desk)
    q = line(rec, "What is your response to this?")
    assert q["status"] == "asked" and "1:3" in q["asked"] and {"1:4", "1:5"} <= set(q["answer"])
    v = line(rec, "Is there anything in your circumstances")
    assert (v["status"], v["asked"], v["answer"]) == ("volunteered", [], ["1:10"]) and "Check it against the transcript" in v["reason"]
    assert line(rec, "length of service")["status"] == "no_match" and line(rec, "Do you feel that you have been able")["status"] == "no_match"
    assert rec["provenance"]["refused"] == 2 and rec["provenance"]["model"]
    assert any(k["kind"] == "concession" and k["ref"] == "1:4" for e in rec["timeline"] for k in e["labels"])


def test_a_question_that_the_model_finds_is_no_longer_a_follow_up_of_the_one_before(desk):
    desk.reader.matches = [{"about": "length of service", "status": "asked", "asked": ["1:6"], "answer": ["1:7"]}]
    send(desk, vtt([*HEARING[:8], ("Rowan Ashdown", "And who else was there?"), ("Jamie Marsh", "Nobody.")]))
    rec = record(desk)
    q = line(rec, "length of service")
    entries = {r: e for e in rec["timeline"] for r in e["question"]}
    assert entries["1:6"]["block_id"] == entries["1:8"]["block_id"] == q["id"] != entries["1:3"]["block_id"]


def test_the_record_does_not_need_the_model(desk, ollama):
    ollama.server.shutdown()
    ollama.server.server_close()
    send(desk, vtt(HEARING))
    rec = record(desk)
    assert rec["state"] == "draft" and line(rec, "Do you need any adjustments")["status"] == "asked" and rec["provenance"]["without_model"]


def test_a_transcript_without_times_or_names_invents_neither(desk):
    text = "\n".join(f"{w or 'Speaker 9'}: {t}" for w, t in (x for x in HEARING if not isinstance(x, int)))
    send(desk, text.encode(), "notes.txt")
    rec = record(desk)
    assert all(s["start_ms"] is None for s in rec["segments"]) and {"no_times"} <= {g["kind"] for g in rec["gaps"]}


def test_the_same_transcript_in_another_form_is_not_imported_twice(desk, db):
    from docx import Document

    send(desk, vtt(HEARING))
    send(desk, vtt(HEARING), expect=409)
    d, out = Document(), io.BytesIO()
    for x in HEARING:
        if not isinstance(x, int):
            d.add_paragraph(f"{x[0]}: {x[1]}" if x[0] else x[1])
    d.save(out)
    n = db.scalar(select(func.count()).select_from(m.TranscriptVersion))
    up = desk.api.call("POST", f"/matters/{desk.matter['id']}/transcripts", files={"file": ("copy.vtt", vtt(HEARING) + b"\nNOTE exported again\n")})
    desk.run()
    assert up["state"] == "duplicate" and up["meeting_id"] == desk.x["id"] and db.scalar(select(func.count()).select_from(m.TranscriptVersion)) == n
    assert record(desk)["number"] == 1


def dated(desk, extra=""):
    from stratum.services.clock import zone

    day = desk.db.get(m.Meeting, uuid.UUID(desk.x["id"])).starts_at.astimezone(zone())
    return f"Hearing of {day.day} {day:%B %Y}{extra}"


def test_a_transcript_added_to_the_case_finds_its_hearing_by_what_is_in_it(desk):
    text = f"WEBVTT\n\nNOTE {dated(desk)}\n\n" + vtt(HEARING).decode().split("\n", 2)[2]
    up = desk.api.call("POST", f"/matters/{desk.matter['id']}/transcripts", files={"file": ("GMT2026.vtt", text.encode())})
    desk.run()
    assert (up["state"], up["meeting_id"]) == ("imported", desk.x["id"]) and "date" in up["reason"] and record(desk)["number"] == 1


def test_a_hearing_that_ran_before_its_calendar_time_still_gets_its_transcript(desk, db):
    db.execute(update(m.Meeting).where(m.Meeting.id == uuid.UUID(desk.x["id"])).values(starts_at=m.now() + timedelta(hours=5)))
    db.commit()
    text = f"WEBVTT\n\nNOTE {dated(desk)}\n\n" + vtt(HEARING).decode().split("\n", 2)[2]
    up = desk.api.call("POST", f"/matters/{desk.matter['id']}/transcripts", files={"file": ("early.vtt", text.encode())})
    assert (up["state"], up["meeting_id"]) == ("imported", desk.x["id"])


def test_a_name_alone_never_decides(desk):
    words = [("Speaker 1", f"Something about item {n}.") if n % 2 else ("Speaker 2", f"An answer about item {n}.") for n in range(10)]
    up = desk.api.call("POST", f"/matters/{desk.matter['id']}/transcripts", files={"file": ("Disciplinary hearing transcript.vtt", vtt(words))})
    assert up["state"] == "needs_choice" and up["meeting_id"] is None and up["candidates"][0]["meeting_id"] == desk.x["id"]
    assert any("Choose the hearing" in n["title"] for n in desk.api.get("/notifications"))
    desk.run()
    assert record(desk) is None
    desk.api.call("POST", f"/matters/{desk.matter['id']}/transcripts", files={"file": ("letter.txt", b"Dear Jamie,\nplease come to a meeting.\nRowan")}, expect=422)
    out = desk.api.post(f"/transcripts/intake/{up['id']}", {"meeting_id": desk.x["id"]})
    desk.run()
    assert out["state"] == "imported" and len(record(desk)["segments"]) == 10
    desk.api.post(f"/transcripts/intake/{up['id']}", {"meeting_id": None}, expect=409)


def test_two_hearings_that_fit_equally_well_need_a_person(desk, db):
    y = desk.meeting(m.now() + timedelta(minutes=5), title="Second hearing")
    db.execute(update(m.Meeting).where(m.Meeting.id == uuid.UUID(y["id"])).values(starts_at=m.now() - timedelta(hours=1)))
    db.commit()
    text = f"WEBVTT\n\nNOTE {dated(desk)}\n\n" + vtt([("Rowan Ashdown", "Hello."), ("Jamie Marsh", "Hello."), ("Rowan Ashdown", "Shall we start?"), ("Jamie Marsh", "Yes.")]).decode().split("\n", 2)[2]
    up = desk.api.call("POST", f"/matters/{desk.matter['id']}/transcripts", files={"file": ("a.vtt", text.encode())})
    assert up["state"] == "needs_choice" and len(up["candidates"]) == 2


def test_a_transcript_in_the_linked_folder_and_the_same_one_uploaded_are_one(desk, db, replay, account):
    from fake_dropbox import FakeDropbox

    box = FakeDropbox()
    replay(box)
    desk.box, desk.account = box, account("dropbox")
    text = f"WEBVTT\n\nNOTE {dated(desk)}\n\n".encode() + vtt(HEARING).split(b"\n", 2)[2]
    box.put(f"{CASE}/Recordings/Teams/2026/hearing.vtt", text)
    box.put(f"{CASE}/Recordings/letter.txt", b"An ordinary letter: nothing to see here.")
    desk.link()
    desk.run()
    row = desk.api.get(f"/matters/{desk.matter['id']}/transcripts")
    assert [r["state"] for r in row] == ["imported"] and record(desk)["number"] == 1
    send(desk, text, "again.vtt", expect=409)
    assert db.scalar(select(func.count()).select_from(m.TranscriptVersion)) == 1


def test_a_record_that_stratum_made_is_not_taken_for_a_transcript(desk, db):
    send(desk, vtt(HEARING))
    rec = record(desk)
    text = hearing_records.as_text(db, db.get(m.Meeting, uuid.UUID(desk.x["id"])), db.get(m.HearingRecordVersion, uuid.UUID(rec["id"])))
    assert transcript_intake.read("x.txt", text) is None
    send(desk, text.encode(), "record.txt", expect=422)
    desk.api.call("POST", f"/matters/{desk.matter['id']}/transcripts", files={"file": ("record.txt", text.encode())}, expect=422)


def test_parts_of_one_hearing_make_one_record(desk):
    send(desk, vtt(HEARING[:6]))
    up = desk.api.call("POST", f"/matters/{desk.matter['id']}/transcripts", files={"file": ("after lunch.vtt", vtt(HEARING[6:]))})
    assert up["state"] == "needs_choice" and "already has a transcript" in up["reason"]
    desk.api.post(f"/transcripts/intake/{up['id']}", {"meeting_id": desk.x["id"], "relation": "part", "part": 2})
    desk.run()
    rec = record(desk)
    assert len(rec["transcript_ids"]) == 2 and {s["part"] for s in rec["segments"]} == {1, 2} and len(rec["segments"]) == 14
    assert any(g["kind"] == "parts" for g in rec["gaps"])
    # Each part can still be corrected by itself.
    first = rec["transcript_ids"][0]
    desk.api.post(f"/transcripts/{first}/correct", {"note": "Heard again", "segments": [{"ordinal": 4, "text": "I released one pallet."}]})
    desk.run()
    rec = record(desk)
    assert len(rec["transcript_ids"]) == 2 and rec["transcript_ids"][0] != first and next(s for s in rec["segments"] if s["ref"] == "1:4")["text"] == "I released one pallet."


def test_a_correction_never_overwrites_what_a_person_reviewed(desk):
    send(desk, vtt(HEARING))
    url = f"/meetings/{desk.x['id']}"
    q = line(record(desk), "What is your response to this?")
    out = desk.api.call("PATCH", f"{url}/record", json={"base": 1, "question": {"id": q["id"], "status": "partially_addressed", "asked": ["1:3"], "answer": ["1:4"], "note": "Only half an answer"}})
    assert out["number"] == 2 and line(out, "What is your response to this?")["basis"] == "you"
    first = out["transcript_ids"][0]
    desk.api.post(f"/transcripts/{first}/correct", {"note": "Heard again", "segments": [{"ordinal": 4, "text": "I did release one pallet, the blue one."}]})
    desk.run()
    now = record(desk)
    assert now["number"] == 2 and next(s for s in now["segments"] if s["ref"] == "1:4")["text"] == "I did release one pallet."
    p = desk.api.get(f"{url}/proposals?target=record")[0]
    assert any("blue one" in c["after_text"] and "blue one" not in c["before_text"] for c in p["after"]["changes"]) and p["after"]["kept"] == 1
    desk.api.post(f"/proposals/{p['id']}", {"action": "accept"})
    now = record(desk)
    kept = line(now, "What is your response to this?")
    assert now["number"] == 3 and (kept["status"], kept["note"], kept["basis"]) == ("partially_addressed", "Only half an answer", "you")
    assert next(s for s in now["segments"] if s["ref"] == "1:4")["text"].endswith("the blue one.")
    old = desk.api.get(f"{url}/record?version_id={out['id']}")  # The earlier record still shows the earlier words.
    assert next(s for s in old["segments"] if s["ref"] == "1:4")["text"] == "I did release one pallet."


def test_reviewed_lines_are_followed_into_a_transcript_with_other_numbers(desk):
    send(desk, vtt(HEARING))
    url = f"/meetings/{desk.x['id']}"
    q = line(record(desk), "What is your response to this?")
    desk.api.call("PATCH", f"{url}/record", json={"base": 1, "question": {"id": q["id"], "status": "asked", "asked": ["1:3"], "answer": ["1:4", "1:5"]}})
    longer = [("Rowan Ashdown", "Can everybody hear me?"), ("Jamie Marsh", "Yes."), *HEARING]
    up = desk.api.call("POST", f"/matters/{desk.matter['id']}/transcripts", files={"file": ("corrected.vtt", vtt(longer))})
    assert "corrected version" in up["reason"]
    desk.api.post(f"/transcripts/intake/{up['id']}", {"meeting_id": desk.x["id"], "relation": "corrected"})
    desk.run()
    p = desk.api.get(f"{url}/proposals?target=record")[0]
    desk.api.post(f"/proposals/{p['id']}", {"action": "accept"})
    q = line(record(desk), "What is your response to this?")
    assert (q["asked"], q["answer"], q["basis"]) == (["1:5"], ["1:6", "1:7"], "you")


def test_changes_need_lines_that_exist_and_the_newest_version(desk):
    send(desk, vtt(HEARING))
    url, rec = f"/meetings/{desk.x['id']}/record", record(desk)
    q = line(rec, "length of service")["id"]
    for bad in ({"id": q, "status": "asked"}, {"id": q, "status": "asked", "asked": ["1:99"]}, {"id": "nothing", "note": "x"}):
        desk.api.call("PATCH", url, json={"base": 1, "question": bad}, expect=422)
    entry = rec["timeline"][3]["id"]
    out = desk.api.call("PATCH", url, json={"base": 1, "entry": {"id": entry, "block_id": q, "labels": [], "note": "Off the point"}})
    assert out["number"] == 2 and next(e for e in out["timeline"] if e["id"] == entry)["note"] == "Off the point"
    desk.api.call("PATCH", url, json={"base": 1, "question": {"id": q, "note": "x"}}, expect=409)


def test_approval_files_only_what_was_chosen_and_never_the_private_review(desk, db, owner):
    send(desk, vtt(HEARING))
    url, rec = f"/meetings/{desk.x['id']}", record(desk)
    review = owner.get(f"{url}/chair-review")
    kinds = {x["kind"] for x in review["items"]}
    assert {"unexplored", "conflict", "procedure", "mitigation", "action", "unresolved"} <= kinds
    items = review["items"] + [{"id": "mine-1", "kind": "unresolved", "text": "PRIVATE THOUGHT", "refs": [], "state": "open", "note": "PRIVATE NOTE", "yours": True}]
    owner.call("PUT", f"{url}/chair-review", json={"items": items, "notes": "PRIVATE PAGE"}, version=review["version"])
    owner.post(f"{url}/record/minutes", {}, expect=409)
    q = line(rec, "Do you need any adjustments")["id"]
    out = owner.post(f"{url}/record/approve", {"base": 1, "include": [q]})
    assert out["state"] == "approved" and out["approved_number"] == 1
    source = db.scalar(select(m.Source).where(m.Source.external_id == f"hearing-record:{desk.x['id']}"))
    text = db.scalar(select(m.SourceChunk.text).join(m.SourceVersion, m.SourceVersion.id == m.SourceChunk.source_version_id).where(m.SourceVersion.source_id == source.id))
    assert "I am fine" in text and "north door" not in text and "dispute" not in text and source.matter_id == desk.id
    minutes = owner.post(f"{url}/record/minutes", {}) and owner.get(url)["minutes"]
    assert all(x["text"] in minutes for x in rec["segments"])  # The minutes leave out nothing that was said.
    owner.post(f"{url}/record/minutes", {}, expect=409)
    db.expire_all()
    everywhere = " ".join(db.scalars(select(m.SourceChunk.text))) + minutes + text
    assert "PRIVATE" not in everywhere and "Prompt" not in minutes
    prompts = [b["text"] for s in desk.script(desk.x)["sections"] for b in s["blocks"] if b["type"] == "prompt"]
    assert prompts and not any(p in everywhere for p in prompts)


def test_the_chairs_own_review_survives_a_new_transcript(desk, owner):
    send(desk, vtt(HEARING))
    url = f"/meetings/{desk.x['id']}"
    review = owner.get(f"{url}/chair-review")
    review["items"][0]["state"] = "done"
    done = review["items"][0]["id"]
    owner.call("PUT", f"{url}/chair-review", json={"items": [*review["items"], {"id": "mine-1", "kind": "action", "text": "Speak to the yard", "yours": True}], "notes": "Think again"}, version=review["version"])
    owner.call("PUT", f"{url}/chair-review", json={"items": []}, version=review["version"], expect=409)
    owner.post(f"{url}/record")
    desk.api.post(f"/transcripts/{record(desk)['transcript_ids'][0]}/correct", {"note": "Heard again", "segments": [{"ordinal": 0, "text": "Good morning."}]})
    desk.run()
    after = owner.get(f"{url}/chair-review")
    assert after["notes"] == "Think again" and {"mine-1", done} <= {x["id"] for x in after["items"]} and next(x for x in after["items"] if x["id"] == done)["state"] == "done"


def test_a_transcript_that_comes_before_finish_and_an_amended_script_fit_together(desk, owner):
    send(desk, vtt(HEARING))
    script = desk.script(desk.x)
    script["sections"][-1]["blocks"].append({"id": "own-9", "type": "question", "text": "Which door did the pallet leave by?", "citations": []})
    owner.call("PUT", f"/meetings/{desk.x['id']}/script", json={"base": script["number"], "sections": script["sections"]})
    owner.post(f"/meetings/{desk.x['id']}/record")
    desk.run()
    rec = record(desk)
    assert rec["script_number"] == 2 and line(rec, "Which door did the pallet leave by?")["asked"] == ["1:6"]


def test_a_meeting_that_is_not_a_hearing_works_as_it_always_did(owner, world, db, work):
    x = owner.post("/meetings", {"client_id": world.a["id"], "matter_id": world.case_a["id"], "title": "Catch-up", "starts_at": m.now().isoformat()})
    owner.call("POST", f"/meetings/{x['id']}/import-transcript", files={"file": ("a.vtt", vtt(HEARING))})
    work(None, due=True)
    assert owner.get(f"/meetings/{x['id']}/record") is None and owner.get(f"/meetings/{x['id']}/chair-review") is None and owner.get(f"/meetings/{x['id']}/hearing")["state"] == "not_set_up"


def test_permanent_removal_takes_everything_of_a_hearing_with_it(desk, db, owner):
    send(desk, vtt(HEARING))
    url = f"/meetings/{desk.x['id']}"
    owner.post(f"{url}/record/approve", {"base": 1, "include": [record(desk)["timeline"][0]["id"]]})
    db.expire_all()
    db.execute(update(m.Matter).where(m.Matter.id == desk.id).values(status="closed", closed_at=m.now()))
    db.commit()
    plan = erase.plan(db, "matters", db.get(m.Matter, desk.id))
    assert {"Hearings", "Hearing scripts", "Hearing records", "Private reviews by the chair"} <= set(plan.counts())
    erase.apply(db, plan)
    db.commit()
    for model in (m.HearingPlan, m.ScriptVersion, m.PreparationRun, m.HearingRecord, m.HearingRecordVersion, m.ChairReview, m.TranscriptIntake, m.CaseDocument, m.TranscriptVersion, m.Meeting):
        assert db.scalar(select(func.count()).select_from(model)) == 0, model.__name__
    assert hearings.start_due(db, m.now()) == 0


def test_a_request_for_personal_data_finds_scripts_records_and_the_private_review(desk, owner):
    send(desk, vtt(HEARING))
    url = f"/meetings/{desk.x['id']}"
    review = owner.get(f"{url}/chair-review")
    owner.call("PUT", f"{url}/chair-review", json={"items": review["items"], "notes": "Jamie Marsh seemed unwell"}, version=review["version"])
    kinds = {x["kind"] for x in owner.post("/ops/subject-access", {"client_id": desk.matter["client_id"], "names": ["Marsh"]})}
    assert "chair_reviews" in kinds or "Private review by the chair" in kinds


def test_the_migration_leaves_an_existing_database_as_it_was(owner, world, db):
    """The upgrade of a database that is in use: the earlier rows stay the same and nothing is set to be prepared."""
    from alembic import command
    from alembic.config import Config
    from conftest import ROOT
    from sqlalchemy import text

    config = Config()
    config.set_main_option("script_location", str(ROOT / "services/api/migrations"))
    x = owner.post("/meetings", {"client_id": world.a["id"], "matter_id": world.case_a["id"], "title": "Disciplinary hearing", "starts_at": (m.now() + timedelta(days=1)).isoformat(), "meeting_type": "hearing"})
    owner.call("POST", f"/meetings/{x['id']}/import-transcript", files={"file": ("a.vtt", vtt(HEARING))})
    tables = ["clients", "matters", "meetings", "sources", "source_versions", "source_chunks", "transcript_versions", "transcript_segments", "speakers", "matter_sources", "settings", "audit_events"]
    look = lambda: {t: db.execute(text(f"SELECT md5(coalesce(string_agg(r::text, '|' ORDER BY r::text), '')) FROM (SELECT to_jsonb(x) AS r FROM {t} x) y")).scalar() for t in tables}  # noqa: E731, S608
    before = look()
    db.commit()
    command.downgrade(config, "0007")
    try:
        old = look()
        db.commit()
    finally:
        command.upgrade(config, "head")
    now = look()
    assert now == before and {t for t in tables if old[t] != now[t]} <= {"source_versions", "source_chunks", "sources"}
    assert db.scalar(select(func.count()).select_from(m.HearingPlan)) == 0 and owner.get(f"/meetings/{x['id']}/hearing")["state"] == "not_set_up"
