"""Capture, upload, transcripts and speakers (gates A05-A07). Speech recognition itself is replaced; a real-model run is recorded separately."""

import hashlib
import os
import re
import subprocess
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from stratum import models as m
from stratum import storage
from stratum.services import transcribe

VTT = b"""WEBVTT

00:00:01.000 --> 00:00:04.000
<v Alex Morgan>Thank you for coming.</v>

00:00:05.500 --> 00:00:09.000
I did not see the log.
"""


@pytest.fixture
def meeting(owner, world):
    return owner.post("/meetings", {"matter_id": world.case_a["id"], "title": "Fact find", "starts_at": "2026-03-10T10:00:00Z", "ends_at": "2026-03-10T11:00:00Z", "meeting_type": "investigation_interview"})


@pytest.fixture
def wav(tmp_path):
    path = tmp_path / "t.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=2", str(path)], check=True)
    return path.read_bytes()


@pytest.fixture
def speech(monkeypatch):
    out = {"segments": [{"start_ms": 0, "end_ms": 900, "text": "Hello there.", "confidence": 0.9, "flag": None}, {"start_ms": 1000, "end_ms": 1900, "text": "mumble", "confidence": 0.2, "flag": "uncertain"}],
           "language": "en", "duration": 2.0, "device": "cpu", "compute_type": "int8", "real_time_factor": 0.2, "model": "small"}  # fmt: skip
    monkeypatch.setattr(transcribe, "run", lambda *a, **k: out)
    return out


def test_capture_needs_recorded_permission(owner, meeting):
    owner.post(f"/meetings/{meeting['id']}/capture-session", expect=409)
    row = owner.patch(f"/meetings/{meeting['id']}", {"capture_mode": "live_transcript", "capture_permission": "granted", "permission_note": "Agreed on the call"}, meeting["version"])
    out = owner.post(f"/meetings/{row['id']}/capture-session")
    assert out["allowed"] and out["live"] is False and "after the meeting" in out["live_reason"]  # Not benchmarked, so live is off and says so.


def test_resumable_upload_checks_hashes_and_never_accepts_a_wrong_file(owner, meeting, wav, work, speech):
    row = owner.patch(f"/meetings/{meeting['id']}", {"capture_mode": "recording_only", "capture_permission": "granted", "permission_note": "ok"}, meeting["version"])
    begin = {"upload_key": "spool-0001", "track": "microphone", "filename": "mic.wav", "sample_rate": 44100, "channels": 1}
    rec = owner.post(f"/meetings/{row['id']}/recordings", begin)["recording"]
    parts = [wav[i : i + 50_000] for i in range(0, len(wav), 50_000)]
    put = lambda n, data, **k: owner.call("PUT", f"/recordings/{rec['id']}/chunks/{n}", content=data, headers={"X-Chunk-SHA256": hashlib.sha256(k.pop("claim", data)).hexdigest()}, **k)  # noqa: E731
    put(0, parts[0])
    put(0, parts[0])  # A repeat after a lost reply is harmless.
    put(0, parts[1], expect=409)
    put(1, parts[1], claim=b"other", expect=422)
    put(2, parts[2])
    state = owner.post(f"/meetings/{row['id']}/recordings", begin)  # As after a crash: same key, same recording.
    assert state["recording"]["id"] == rec["id"] and state["received"] == [0, 2]
    whole = {"total_chunks": len(parts), "sha256": hashlib.sha256(wav).hexdigest()}
    owner.post(f"/recordings/{rec['id']}/complete", whole, expect=409)
    for n, p in enumerate(parts):
        put(n, p)
    owner.post(f"/recordings/{rec['id']}/complete", {**whole, "sha256": "0" * 64}, expect=422)
    done = owner.post(f"/recordings/{rec['id']}/complete", whole)
    assert done["status"] == "verified"
    assert owner.post(f"/recordings/{rec['id']}/complete", whole)["source_version_id"] == done["source_version_id"]
    owner.get(f"/source-versions/{done['source_version_id']}/content", expect=409)  # Quarantined until scanned.
    work()
    assert owner.call("GET", f"/source-versions/{done['source_version_id']}/content").content == wav
    lines = owner.get(f"/transcripts/{owner.get(f'/meetings/{row["id"]}/transcripts')[0]['id']}")["segments"]
    assert [x["flag"] for x in lines] == [None, "uncertain"]


def test_import_and_correction_keep_the_original(owner, meeting, work):
    url = f"/meetings/{meeting['id']}/import-transcript"
    t = owner.call("POST", url, files={"file": ("teams.vtt", VTT)})
    owner.call("POST", url, files={"file": ("teams.vtt", VTT)}, expect=409)
    before = owner.get(f"/transcripts/{t['id']}")
    assert before["segments"][0]["speaker"].startswith("Alex Morgan") and before["segments"][0]["start_ms"] == 1000
    assert "nknown" in before["segments"][1]["speaker"]  # No name was given, so none is guessed.
    fixed = owner.post(f"/transcripts/{t['id']}/correct", {"segments": [{"ordinal": before["segments"][1]["ordinal"], "text": "I did not see the stock log."}], "note": "Checked against audio"})
    assert fixed["parent_id"] == t["id"] and fixed["number"] == t["number"] + 1
    assert owner.get(f"/transcripts/{t['id']}")["segments"] == before["segments"]
    assert owner.get(f"/transcripts/{fixed['id']}")["segments"][1]["text"] == "I did not see the stock log."
    work()
    assert owner.get(f"/sources/search?client_id={meeting['client_id']}&matter_id={meeting['matter_id']}&q=stock")["items"]


def test_speaker_names_need_confirmation(owner, meeting):
    t = owner.call("POST", f"/meetings/{meeting['id']}/import-transcript", files={"file": ("teams.vtt", VTT)})
    s = next(x for x in owner.get(f"/meetings/{meeting['id']}/speakers"))
    owner.call("PATCH", f"/speakers/{s['id']}", json={"confirmed": True}, expect=422)
    owner.call("PATCH", f"/speakers/{s['id']}", json={"display_name": "Alex M.", "confirmed": True})
    assert any(x["speaker"] == "Alex M." for x in owner.get(f"/transcripts/{t['id']}")["segments"])


def test_live_audio_is_refused_until_a_benchmark_passes(owner, meeting, wav, db, work, speech):
    owner.patch(f"/meetings/{meeting['id']}", {"capture_mode": "live_transcript", "capture_permission": "granted", "permission_note": "ok"}, meeting["version"])
    url = f"/meetings/{meeting['id']}/live-audio?offset_ms=30000"
    owner.call("POST", url, files={"file": ("a.wav", wav)}, expect=409)
    db.add(m.AiBenchmark(model="whisper:small", task="transcription", hardware={}, passed=True, metrics={"real_time_factor": 0.3}))
    db.commit()
    owner.call("POST", url, files={"file": ("a.wav", wav)})
    work()
    view = owner.get(f"/meetings/{meeting['id']}/live")
    assert view["segments"][0]["start_ms"] == 30000 and view["waiting"] == 0
    job = db.query(m.Job).filter_by(kind="meeting.live_chunk").one()
    assert not storage.blob_path(job.payload["pointer"]).exists()  # The temporary audio is gone.


def test_calendar_event_keeps_london_time_over_a_clock_change(owner, world, db):
    from stratum.integrations.google import parse_event

    weekly = [parse_event({"id": f"r_{d}", "recurringEventId": "r", "summary": "Weekly", "start": {"dateTime": f"{d}T09:00:00{o}", "timeZone": "Europe/London"}, "end": {"dateTime": f"{d}T10:00:00{o}"}}) for d, o in (("2026-03-23", "+00:00"), ("2026-03-30", "+01:00"))]
    for x in weekly:
        db.add(m.CalendarEvent(client_id=uuid.UUID(world.a["id"]), **x))
    db.commit()
    assert (weekly[1]["starts_at"] - weekly[0]["starts_at"]) == timedelta(days=7) - timedelta(hours=1)
    assert [e["title"] for e in owner.get("/my-day?on=2026-03-30")["agenda"]] == ["Weekly"]
    day = owner.get("/my-day/week?on=2026-03-29")
    assert day["start"] == "2026-03-23"


def test_prep_pack_and_meeting_matrix(owner, meeting, work):
    owner.post("/questions", {"matter_id": meeting["matter_id"], "meeting_id": meeting["id"], "text": "Where is the log?", "position": 1})
    pack = owner.post(f"/meetings/{meeting['id']}/prepare")
    assert pack["content"]
    assert owner.get(f"/matters/{meeting['matter_id']}/meeting-matrix")


@pytest.mark.skipif(not os.environ.get("STRATUM_TEST_WHISPER_DIR"), reason="needs a downloaded speech model: infra/stratum.sh models tiny")
def test_a_real_speech_model_reads_real_audio(monkeypatch):
    """Runs the actual libraries. Without this, a change in one of them can break every transcription unnoticed."""
    from stratum.config import get_settings
    from stratum.services import transcribe

    monkeypatch.setattr(get_settings(), "whisper_model_dir", Path(os.environ["STRATUM_TEST_WHISPER_DIR"]))
    result = transcribe.run(Path(__file__).parents[3] / "tests/fixtures/speech.flac", "tiny")
    heard = set(re.findall(r"[a-z]+", " ".join(s["text"] for s in result["segments"]).lower()))
    said = set(re.findall(r"[a-z]+", "thank you both for coming this is an investigation meeting about the cash shortage i understand counted and it was short did anybody else count with"))
    # The smallest model mishears a word or two, and not the same ones on every processor.
    assert len(said & heard) / len(said) >= 0.8 and result["duration"] > 5
    assert all(a["end_ms"] <= b["start_ms"] + 500 for a, b in zip(result["segments"], result["segments"][1:], strict=False))
