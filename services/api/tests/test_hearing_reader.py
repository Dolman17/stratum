"""Claude reads the documents of a hearing and writes the script. Claude is simulated, and every name is made up."""

import json
import re
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select, update
from stratum import models as m
from stratum.ai import providers
from stratum.services import analysis, hearing_reader, hearings
from test_hearing_claude import SOURCE, approve, claude, money, night, planned, seen, switch, useful  # noqa: F401
from test_hearings import CASE, case, reader  # noqa: F401


@pytest.fixture
def full(case, claude, owner, monkeypatch):  # noqa: F811
    """Claude answers the reading and the questions by the same rules as the pretend local model."""
    monkeypatch.setattr(hearing_reader, "WAITS", (0, 0))
    claude.parts, claude.fail, claude.size = [], None, 1000
    review = claude.__call__

    def call(provider, model, system, user, limit, client=None):
        if hearing_reader.MATERIAL not in user:
            return review(provider, model, system, user, limit)
        claude.parts.append(user)
        if claude.fail:
            claude.fail()
        n = len(case.reader.seen)
        data = case.reader({"messages": [{"content": user.split(hearing_reader.STAND_INS)[0]}, {"content": user}]})
        del case.reader.seen[n:]
        return {"text": json.dumps(data), "input_tokens": claude.size, "output_tokens": 100, "latency_ms": 5, "refused": False, "truncated": False}

    monkeypatch.setattr(providers, "call", call)
    switch(owner, engine="claude", claude_review=False)
    return claude


def analyses(db):
    db.expire_all()
    return list(db.scalars(select(m.DocumentAnalysis)))


def fresh(case):  # noqa: F811
    """Documents that nobody has read yet."""
    case.reader.seen.clear()
    for name in ("One", "Two"):
        case.box.put(f"{CASE}/New {name}.txt", f"{name}: Marsh said that the gate was open. Jon Marsh was off sick with stress. Mr M told Ada Bell.".encode())


def test_after_one_approval_claude_reads_writes_and_reviews_and_the_local_model_does_nothing(case, full, owner, db):  # noqa: F811
    owner.patch(f"/meetings/{(x := case.meeting(m.now() + timedelta(hours=9)))['id']}/hearing", {"chair": "me", "claude": True, "claude_names": ["Jonathan Marsh", "Jonno"]}, case.hearing(x)["version"])
    fresh(case)
    assert night(case) == 1
    assert case.reader.seen == [] and len(full.sent) == 1
    assert len([p for p in full.parts if "\nDocument " in p]) >= 2 and any("Issue:" in p for p in full.parts)
    for text in [*full.parts, *full.sent]:
        for hidden in ("marsh", "jon", "ada", "bell", "mr m"):
            assert hidden not in text.split(hearing_reader.MATERIAL)[-1].lower(), hidden
    assert any("[EMPLOYEE_1] was off sick with stress" in p for p in full.parts)  # Sensitive text goes too. The owner chose that.
    out = seen(case, x)
    assert out["approved_reads"] and out["requests"] == len(full.parts) and Decimal(out["spent"]) == Decimal("0.0015") * (len(full.parts) + 1) and out["approved_most"] == "1.00"
    script = case.script(x)
    assert "What can you tell me about the gate?" in json.dumps(script["sections"])
    assert "Claude" in owner.get(f"/matters/{case.matter['id']}/register")["coverage"]["summary"]


def test_findings_carry_the_real_name_and_the_exact_words_of_the_document(case, full, db):  # noqa: F811
    planned(case)
    fresh(case)
    old = case.reader.__class__.__call__

    def echo(self, body):
        out = old(self, body)
        if "items" in out:
            for ref, _, text in re.findall(r'<source id="([^"]+)" title="([^"]*)">\n(.*?)\n</source>', body["messages"][1]["content"], re.S):
                if "off sick" in text:
                    out["items"].append({"kind": "account", "text": "[EMPLOYEE_1] was off sick", "who": "[EMPLOYEE_1]", "claim": True, "ref": ref, "quote": text})
        return out

    case.reader.__class__.__call__ = echo
    try:
        night(case)
    finally:
        case.reader.__class__.__call__ = old
    db.expire_all()
    rows = [(s, db.get(m.Citation, s.citation_id)) for s in db.scalars(select(m.CaseSuggestion).where(m.CaseSuggestion.text.contains("off sick")))]
    assert len(rows) == 2 and all(s.who == "J Marsh" and "Marsh said" in c.quote and "[" not in c.quote for s, c in rows)


def test_claude_goes_on_where_the_local_model_was(case, full, owner, db):  # noqa: F811
    """A document that the version before this one had read in part, with only a count of its parts."""
    case.box.put(f"{CASE}/Long.txt", "\n\n".join(f"Paragraph {n}: {'the van was in the yard and nobody saw it leave. ' * 25}" for n in range(24)).encode())
    x = case.meeting(m.now() + timedelta(hours=9))
    case.tick()
    case.api.post(f"/folders/{case.folder['id']}/sync", expect=None)
    case.run()
    a = max(analyses(db), key=lambda a: a.parts)
    chunks = list(db.scalars(select(m.SourceChunk).where(m.SourceChunk.source_version_id == a.source_version_id).order_by(m.SourceChunk.ordinal)))
    first = [c.ordinal for c in analysis.parts_of(chunks)[0]]
    assert a.parts > 2 and a.status == "done" and len(first) < len(chunks) and full.parts == []
    done = [b.id for b in analyses(db) if b.id != a.id]
    a.status, a.parts_done, a.read_passages, a.model, a.finished_at = "waiting", 1, None, "gemma3:4b", None
    db.commit()
    case.reader.seen.clear()
    approve(case, x)  # Nothing else is pressed. The rest is read at once, and only the rest.
    case.run()
    db.expire_all()
    a = db.get(m.DocumentAnalysis, a.id)
    read = [ref for p in full.parts for ref in re.findall(r'<source id="[^".]+\.(\d+)"', p)]
    assert a.status == "done" and a.model == "gemma3:4b and Claude (small-model)" and sorted(a.read_passages) == [c.ordinal for c in chunks]
    assert sorted(map(int, read)) == [c.ordinal + 1 for c in chunks if c.ordinal not in first] and case.reader.seen == [] and done


def test_without_the_name_nothing_can_be_approved(case, full, owner, db):  # noqa: F811
    x = case.meeting(m.now() + timedelta(hours=9))
    out = case.api.patch(f"/meetings/{x['id']}/hearing", {"chair": "me", "claude": True}, case.hearing(x)["version"], expect=422)
    assert "name of the person" in json.dumps(out)
    owner.post("/participants", {"matter_id": case.matter["id"], "name": "Jonathan Marsh", "role": "subject"})
    assert owner.get(f"/hearings/claude?matter_id={case.matter['id']}")["names"] == ["Jonathan Marsh"]
    case.api.patch(f"/meetings/{x['id']}/hearing", {"chair": "me", "claude": True}, case.hearing(x)["version"])


def test_an_approval_for_quotations_does_not_allow_the_whole_text(case, full, owner):  # noqa: F811
    switch(owner, engine="local", claude_review=True)
    planned(case)
    switch(owner, engine="claude")
    fresh(case)
    night(case)
    assert full.parts == [] and case.reader.seen


@pytest.mark.parametrize("change", ["withdrawn", "local_again", "governance", "started"])
def test_when_it_is_not_allowed_the_local_model_reads(case, full, owner, db, change):  # noqa: F811
    x = planned(case)
    full.parts.clear()
    fresh(case)
    if change == "withdrawn":
        approve(case, x, on=False)
    elif change == "local_again":
        switch(owner, engine="local", claude_review=False)
    elif change == "governance":
        db.execute(update(m.Client).values(synthetic=False))
    else:
        db.execute(update(m.HearingPlan).values(state="started"))
    db.commit()
    night(case)
    case.run()
    assert full.parts == [] and full.sent == [] and (case.reader.seen or change == "started")


def test_the_amount_is_a_hard_limit_and_the_local_model_takes_over(case, full, owner, db):  # noqa: F811
    switch(owner, engine="claude", claude_full_max_cost="0.05")
    full.size = 6000
    x = planned(case)
    full.parts.clear()
    fresh(case)
    night(case)
    assert full.parts and Decimal(seen(case, x)["spent"]) <= Decimal("0.05") and case.reader.seen
    assert case.hearing(x)["state"] in hearings.PREPARED


def test_a_busy_provider_is_asked_again_and_a_lost_answer_counts_as_paid(case, full, db):  # noqa: F811
    calls = []

    def busy():
        calls.append(1)
        if len(calls) == 1:
            raise providers.Busy("The provider returned an error (529)")
        if len(calls) == 3:
            raise providers.Busy("The provider could not be reached", unknown=True)

    full.fail = busy
    x = planned(case)
    fresh(case)
    night(case)
    assert case.hearing(x)["state"] in hearings.PREPARED and case.reader.seen
    db.expire_all()
    lost = [a for a in db.scalars(select(m.AiJob)) if a.target.get("unknown_cost")]
    assert len(lost) == 1 and Decimal(seen(case, x)["spent"]) > lost[0].estimated_cost > 0
    assert db.scalar(select(func.count()).select_from(m.AiJob).where(m.AiJob.status == "running")) == 0


def test_nothing_of_another_case_is_read(case, full, owner, world, db):  # noqa: F811
    other = owner.post("/matters", {"client_id": world.a["id"], "type": "assignment", "subtype": "hearing", "title": "Another case"})
    planned(case)
    db.expire_all()
    assert hearing_reader.Reader(db, uuid.UUID(case.matter["id"])).claude
    assert not hearing_reader.Reader(db, uuid.UUID(other["id"])).claude
