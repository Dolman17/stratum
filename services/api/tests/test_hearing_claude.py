"""Claude's review of a hearing: what the owner approves, what goes out, and what may come back. Claude itself is simulated."""

import json
import re
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from conftest import answer
from sqlalchemy import func, select, update
from stratum import models as m
from stratum.ai import providers, redaction
from stratum.config import get_settings
from stratum.services import hearing_claude, hearings
from test_hearings import case, reader  # noqa: F401

SOURCE = re.compile(r'<source id="(S\d+)" title="([^"]*)">\n(.*?)\n</source>', re.S)


class Claude:
    def __init__(self):
        self.sent, self.reply, self.before, self.raw = [], lambda at: answer(), None, None

    def __call__(self, provider, model, system, user, limit, client=None):
        self.sent.append(user)
        if self.before:
            self.before()

        def at(words):
            return next(({"ref": a, "quote": words} for a, title, text in SOURCE.findall(user) if words in text and not title.startswith("Context")), {"ref": "S99", "quote": words})

        text = self.raw or json.dumps(self.reply(at))
        return {"text": text, "input_tokens": 1000, "output_tokens": 100, "latency_ms": 5, "refused": False, "truncated": False}


def useful(at):
    one, two = at("two pallets leave the yard"), at("one pallet left with a signed delivery note")
    return answer(
        summary="Two records differ.",
        conflicts=[{"description": "The number of pallets differs", "citations": [one, two]}],
        claims=[{"text": "The gate log speaks for the person", "kind": "analysis", "citations": [two]}, {"text": "Nobody checked the camera", "kind": "analysis", "citations": []}],
        items=[{"type": "question", "text": "How was the delivery recorded?", "citations": [two]}],
        gaps=["There is no statement from the driver"],
    )


@pytest.fixture
def claude(monkeypatch, owner):
    from pydantic import SecretStr

    monkeypatch.setattr(get_settings(), "anthropic_api_key", SecretStr("sk-test"))
    c = Claude()
    c.reply = useful
    monkeypatch.setattr(providers, "call", c)
    owner.post("/ai/models", {"provider": "anthropic", "name": "small-model", "capabilities": ["chat"], "context_tokens": 100000, "licence_accepted": True, "enabled": True, "input_price": "1.0000", "output_price": "5.0000"})
    money(owner)
    switch(owner)
    return c


def money(owner, month="5.00", task="1.00"):
    owner.call("PUT", "/ai/budget", json={"monthly_cap": month, "per_task_cap": task, "enabled_providers": ["anthropic"], "terms_verified": ["anthropic"]})


def switch(owner, **kw):
    now = owner.get("/settings/hearings")
    now.pop("since")
    return owner.call("PUT", "/settings/hearings", json={**now, "claude_review": True, "claude_max_cost": "0.20", **kw})


def approve(case, meeting, on=True, **kw):  # noqa: F811
    return case.api.patch(f"/meetings/{meeting['id']}/hearing", {"claude": on, **({"chair": "me", "claude_names": ["J Marsh"]} if on else {})}, case.hearing(meeting)["version"], **kw)


def seen(case, meeting):  # noqa: F811
    return case.api.get(f"/meetings/{meeting['id']}/hearing/claude")


def planned(case, **kw):  # noqa: F811
    """A hearing that the owner confirmed in the evening, with Claude, and that is prepared later by the scheduler alone."""
    meeting = case.meeting(m.now() + timedelta(hours=9))
    case.tick()
    approve(case, meeting, **kw)
    return meeting


def night(case):  # noqa: F811
    n = case.tick(m.now() + timedelta(hours=4))
    case.run()
    return n


def test_confirming_the_hearing_is_enough_and_the_rest_happens_by_itself(case, claude):  # noqa: F811
    meeting = planned(case)
    assert claude.sent == [] and seen(case, meeting)["approved_at"]
    assert night(case) == 1
    assert len(claude.sent) == 1
    out = seen(case, meeting)
    assert out["status"] == "completed" and Decimal(out["spent"]) == Decimal("0.0015") and out["model"] == "small-model"
    kinds = {(p["kind"], p["supported"]) for p in out["points"]}
    assert kinds == {("conflict", True), ("point", True), ("point", False), ("gap", True)}
    assert all(str(c) in out["citations"] for p in out["points"] for c in p["citations"])
    [new] = [p for p in case.api.get(f"/meetings/{meeting['id']}/proposals?target=script") if "Claude" in p["reason"]]
    assert "How was the delivery recorded?" in new["after"]["text"] and "one pallet left with a signed delivery note" in new["after"]["text"]
    assert "How was the delivery recorded?" not in json.dumps(case.script(meeting)["sections"])  # Only a suggestion.
    case.api.post(f"/proposals/{new['id']}", {"action": "accept", "base": case.script(meeting)["number"]})
    assert "How was the delivery recorded?" in json.dumps(case.script(meeting)["sections"])


def test_only_short_passages_without_names_go_out(case, claude, owner, world):  # noqa: F811
    owner.post("/allegations", {"matter_id": case.matter["id"], "text": "Shouted at Mr Tom Reed and at Olive Kerr, tel 07700 900123, near the gate"})
    meeting = planned(case)
    night(case)
    [text] = claude.sent
    assert seen(case, meeting)["sent"] == text
    for hidden in ("Marsh", "Reed", "Kerr", "Olive", "07700", "Alder Mill", ".txt", "The gate was open", "Gate closed at"):
        assert hidden not in text, hidden
    assert "two pallets leave the yard" in text and "[PERSON_" in text


def test_passages_about_health_stay_unless_they_were_approved_too(case, claude, owner):  # noqa: F811
    owner.post("/allegations", {"matter_id": case.matter["id"], "text": "Did not say that a new medication made driving unsafe"})
    meeting = planned(case)
    night(case)
    assert "medication" not in claude.sent[0] and seen(case, meeting)["held_back"] >= 1
    switch(owner, claude_health=True)
    approve(case, meeting)
    case.run()
    assert "medication" in claude.sent[1]


@pytest.mark.parametrize("change", ["never", "withdrawn", "switched_off", "not_mine", "other_case", "tampered", "expired", "governance"])
def test_without_an_approval_in_force_nothing_goes_out(case, claude, owner, world, db, change):  # noqa: F811
    meeting = case.meeting(m.now() + timedelta(hours=9)) if change == "never" else planned(case)
    case.tick()
    A = m.Approval
    if change == "withdrawn":
        assert approve(case, meeting, on=False) and seen(case, meeting)["approved_at"] is None
    elif change == "switched_off":
        switch(owner, claude_review=False)
    elif change == "not_mine":
        path = f"/meetings/{meeting['id']}/hearing"
        owner.patch(path, {"chair": "someone_else"}, case.hearing(meeting)["version"])
        owner.patch(path, {"chair": "me"}, case.hearing(meeting)["version"])
    elif change == "other_case":
        other = owner.post("/matters", {"client_id": world.a["id"], "type": "assignment", "subtype": "hearing", "title": "Another case"})
        owner.patch(f"/meetings/{meeting['id']}", {"matter_id": other["id"]}, owner.get(f"/meetings/{meeting['id']}")["version"])
    elif change == "tampered":
        row = db.scalar(select(A).where(A.action == hearing_claude.ACTION))
        row.summary = {**row.summary, "most": "99.00"}
        db.commit()
    elif change == "expired":
        db.execute(update(A).values(expires_at=m.now() - timedelta(minutes=1)))
        db.commit()
    elif change == "governance":
        db.execute(update(m.Client).values(synthetic=False))
        db.commit()
    night(case)
    assert claude.sent == []
    if change != "other_case":
        assert case.script(meeting)["sections"]  # The script never depends on it.


def test_an_approval_is_the_owners_explicit_act(case, claude, owner, db):  # noqa: F811
    meeting = case.meeting(m.now() + timedelta(hours=9))
    case.tick()
    owner.patch(f"/meetings/{meeting['id']}/hearing", {"chair": "me"}, case.hearing(meeting)["version"])  # An older app does not mention Claude.
    assert db.scalar(select(func.count()).select_from(m.Approval)) == 0
    switch(owner, claude_review=False)
    approve(case, meeting, expect=409)
    assert owner.get("/hearings/claude")["available"] is False
    switch(owner)
    approve(case, meeting)
    db.expire_all()
    row = db.scalar(select(m.Approval))
    assert row.status == "approved" and row.approver_id and row.summary["most"] == "0.20" and row.summary["sensitive"] is False
    switch(owner, claude_max_cost="5.00", claude_health=True)  # A wider setting does not widen what was approved.
    assert seen(case, meeting)["approved_most"] == "0.20" and seen(case, meeting)["approved_sensitive"] is False


def test_the_same_evidence_is_paid_for_once_and_the_amount_is_a_limit(case, claude, owner, db):  # noqa: F811
    meeting = planned(case)
    night(case)
    path = f"/meetings/{meeting['id']}/hearing"
    owner.post(f"{path}/prepare")
    case.run()
    assert len(claude.sent) == 1
    db.execute(update(m.AiRun).values(cost=Decimal("0.20")))
    db.commit()
    owner.post("/allegations", {"matter_id": case.matter["id"], "text": "Left the gate open on 2 November 2026"})
    owner.post(f"{path}/prepare")
    case.run()
    out = seen(case, meeting)
    assert len(claude.sent) == 1 and out["status"] == "failed" and "used up" in out["error"]


def test_the_monthly_budget_still_counts_and_the_script_is_not_affected(case, claude, owner):  # noqa: F811
    money(owner, month="0.01")
    meeting = planned(case)
    night(case)
    out = seen(case, meeting)
    assert claude.sent == [] and out["status"] == "failed" and "cap" in out["error"] and case.hearing(meeting)["state"] in hearings.PREPARED


def test_outcomes_verdicts_loaded_questions_and_invented_words_are_left_out(case, claude):  # noqa: F811
    def bad(at):
        good = at("two pallets leave the yard")
        return answer(
            summary="The employee should be dismissed.",
            claims=[{"text": "The witness is lying", "kind": "analysis", "citations": [good]}, {"text": "Give a warning", "kind": "recommendation", "citations": [good]}],
            conflicts=[{"description": "Only one side", "citations": [good]}],
            items=[{"type": "question", "text": "Why did you steal the pallets?", "citations": [good]}, {"type": "question", "text": "What happened on 9 March?", "citations": [good]}, {"type": "question", "text": "What did you see?", "citations": [at("these words are nowhere")]}],
        )

    claude.reply = bad
    meeting = planned(case)
    night(case)
    out = seen(case, meeting)
    assert out["summary"] is None and out["suggested"] == 0 and "left out" in out["warnings"][0]
    assert [(p["kind"], p["supported"]) for p in out["points"]] == [("conflict", False), ("question", False)]
    assert not [p for p in case.api.get(f"/meetings/{meeting['id']}/proposals?target=script") if "Claude" in p["reason"]]


def test_an_unusable_answer_is_said_and_counted(case, claude):  # noqa: F811
    claude.raw = "I would rather talk about something else"
    meeting = planned(case)
    night(case)
    out = seen(case, meeting)
    assert out["status"] == "failed" and "charges" in out["error"] and Decimal(out["spent"]) > 0 and case.script(meeting)


def test_a_worker_that_stopped_in_the_middle_does_not_send_it_twice(case, claude, db):  # noqa: F811
    meeting = planned(case)
    night(case)
    db.execute(update(m.AiJob).values(status="running"))
    db.execute(update(m.Job).where(m.Job.kind == "hearing.claude").values(status="queued", attempts=0))
    db.commit()
    case.run()
    assert len(claude.sent) == 1 and "Interrupted" in seen(case, meeting)["error"]


def test_nothing_is_suggested_when_the_hearing_starts_meanwhile(case, claude, db):  # noqa: F811
    meeting = planned(case)

    def start():
        from stratum.db import SessionLocal

        with SessionLocal() as other:
            other.execute(update(m.HearingPlan).values(state="started"))
            other.commit()

    claude.before = start
    night(case)
    assert not [p for p in case.api.get(f"/meetings/{meeting['id']}/proposals?target=script") if "Claude" in p["reason"]]


def test_nothing_of_another_case_is_sent(case, claude, owner, world, db):  # noqa: F811
    other = owner.post("/matters", {"client_id": world.a["id"], "type": "assignment", "subtype": "hearing", "title": "Another case"})
    owner.post("/allegations", {"matter_id": other["id"], "text": "Something entirely separate about invoices"})
    db.add(m.CaseSuggestion(client_id=uuid.UUID(world.a["id"]), matter_id=uuid.UUID(other["id"]), kind="gap", text="separate invoices", fingerprint="x", citation_id=None))
    db.commit()
    planned(case)
    night(case)
    assert "invoices" not in claude.sent[0]


def test_strict_replacement_finds_unknown_names_but_leaves_roles_and_dates():
    hide = redaction.Redactor([("J Marsh", "PERSON")], strict=True)
    out = hide("Mrs Ada Bell told Marsh and Peter Lowe on Monday 2 November 2026 that the Stock Policy applies. The manager agreed.")
    assert not any(x in out for x in ("Bell", "Marsh", "Lowe")) and "2 November 2026" in out and "manager agreed" in out
    assert redaction.restore(out, hide.map).startswith("Mrs Ada Bell told J Marsh and Peter Lowe")
    assert [redaction.names_in(x) for x in ("the stock controller", "HR Manager", "J Marsh, stock controller", "Witness A")] == [None, None, "J Marsh", None]
