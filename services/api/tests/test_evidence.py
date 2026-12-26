"""Cases, evidence, findings and bundles (gates A03, A04, A09)."""

import pymupdf
import pytest
from test_ingestion import pdf

WORDS = b"I saw the crates leave at noon. Nobody signed the log. I agreed that the crates could go."


@pytest.fixture
def case(owner, world, work):
    mid = world.case_a["id"]
    v = owner.upload("statement.txt", WORDS, client_id=world.a["id"], matter_id=mid)["version"]
    work()
    allegation = owner.post("/allegations", {"matter_id": mid, "text": "Removed crates without permission"})
    return {"matter": mid, "version": v["id"], "allegation": allegation["id"]}


def link(owner, case, relation, quote, **kw):
    return owner.post("/evidence-links", {"matter_id": case["matter"], "allegation_id": case["allegation"], "source_version_id": case["version"], "relation": relation, "quote": quote}, **kw)


def test_quotes_must_be_in_the_source_and_matrix_shows_both_sides(owner, case):
    good = link(owner, case, "supports", "I saw the crates leave at noon.")
    assert "char_start" in good["locator"]
    link(owner, case, "contradicts", "I agreed that the crates could go.")
    link(owner, case, "supports", "He admitted stealing the crates.", expect=422)
    matrix = owner.get(f"/matters/{case['matter']}/evidence-matrix")
    text = str(matrix)
    assert "supports" in text and "contradicts" in text


def test_finding_needs_human_owner_contrary_evidence_and_is_versioned(owner, case):
    ids = [link(owner, case, r, q)["id"] for r, q in (("supports", "I saw the crates leave at noon."), ("contradicts", "I agreed that the crates could go."))]
    f = owner.post("/findings", {"matter_id": case["matter"], "allegation_id": case["allegation"], "finding_type": "finding", "outcome": "not_substantiated", "rationale": "Draft", "limitations": "", "contrary_evidence": ""})
    owner.post(f"/findings/{f['id']}/finalise", version=f["version"], expect=422)
    f = owner.patch(f"/findings/{f['id']}", {"rationale": "Permission was given.", "limitations": "The log is missing.", "contrary_evidence": "One witness saw no signature."}, f["version"])
    owner.call("PUT", f"/findings/{f['id']}/evidence", json={"evidence_link_ids": ids})
    f = owner.get(f"/findings/{f['id']}")
    done = owner.post(f"/findings/{f['id']}/finalise", version=f["version"])
    assert done["status"] == "final" and done["reviewer_id"] == str(owner.user.id)
    owner.patch(f"/findings/{f['id']}", {"rationale": "changed"}, done["version"], expect=409)
    revised = owner.post(f"/findings/{f['id']}/revise")
    assert revised["supersedes_id"] == f["id"] and revised["status"] == "draft"


def test_investigator_is_never_asked_for_a_sanction(owner, world):
    m = owner.post("/matters", {"client_id": world.a["id"], "type": "assignment", "subtype": "investigation", "title": "Independent review"})
    al = owner.post("/allegations", {"matter_id": m["id"], "text": "x"})
    owner.post("/findings", {"matter_id": m["id"], "finding_type": "hearing_decision", "outcome": "Dismissal", "rationale": "x"}, expect=409)
    owner.post("/findings", {"matter_id": m["id"], "allegation_id": al["id"], "finding_type": "finding", "outcome": "inconclusive", "rationale": "x"})
    hearing = owner.post("/matters", {"client_id": world.a["id"], "type": "assignment", "subtype": "hearing", "title": "Hearing"})
    owner.post("/findings", {"matter_id": hearing["id"], "finding_type": "hearing_decision", "outcome": "Final written warning", "rationale": "x"})


def test_assignment_gates(owner, world):
    m = owner.post("/matters", {"client_id": world.a["id"], "type": "assignment", "subtype": "investigation", "title": "Independent review"})
    stages = owner.get(f"/matters/{m['id']}/stages")["stages"]
    version = m["version"]
    after_conflict = stages[stages.index("conflict_check") + 1]
    owner.post(f"/matters/{m['id']}/stage", {"stage": after_conflict, "reason": "Moving on"}, version=version, expect=409)
    a = owner.get(f"/assignments?matter_id={m['id']}")["items"][0]
    a = owner.patch(f"/assignments/{a['id']}", {"conflict_status": "clear", "terms_of_reference": "Find facts", "in_scope": "Rota"}, a["version"])
    m = owner.post(f"/matters/{m['id']}/stage", {"stage": after_conflict, "reason": "Moving on"}, version=version)
    a = owner.post(f"/assignments/{a['id']}/approve-terms", version=a["version"])
    a = owner.patch(f"/assignments/{a['id']}", {"in_scope": "Rota and pay"}, a["version"])
    assert a["terms_approved_at"] is None  # Changing agreed scope needs approval again.


def test_advisory_converts_to_a_case_and_keeps_everything(owner, world, work):
    m = owner.post("/matters", {"client_id": world.a["id"], "type": "advisory", "title": "Lateness query"})
    owner.post("/tasks", {"matter_id": m["id"], "title": "Call back"})
    owner.post("/advice", {"matter_id": m["id"], "question": "What next?"})
    s = owner.upload("s.txt", b"note", client_id=world.a["id"], matter_id=m["id"])["source"]
    c = owner.post(f"/matters/{m['id']}/convert", {"subtype": "disciplinary"}, version=m["version"])
    assert (c["id"], c["reference"], c["type"], c["converted_from"]) == (m["id"], m["reference"], "er_case", "advisory")
    assert owner.get(f"/tasks?matter_id={m['id']}")["items"] and owner.get(f"/advice?matter_id={m['id']}")["items"]
    assert [x["id"] for x in owner.get(f"/sources?matter_id={m['id']}")["items"]] == [s["id"]]
    assert "convert" in {h["change"] for h in owner.get(f"/matters/{m['id']}/stages")["history"]}


@pytest.mark.parametrize(("kind", "subtype"), [("advisory", "general"), ("er_case", "grievance"), ("assignment", "appeal"), ("retained", "retained")])
def test_all_four_workstreams_run_from_open_to_closed_and_back(owner, world, kind, subtype):
    m = owner.post("/matters", {"client_id": world.a["id"], "type": kind, "subtype": subtype, "title": "Lifecycle"})
    if kind == "assignment":
        a = owner.get(f"/assignments?matter_id={m['id']}")["items"][0]
        a = owner.patch(f"/assignments/{a['id']}", {"conflict_status": "clear", "terms_of_reference": "x", "in_scope": "y", "handover": "Notes"}, a["version"])
        a = owner.post(f"/assignments/{a['id']}/approve-terms", version=a["version"])
        owner.post(f"/assignments/{a['id']}/approve-handover", version=a["version"])
    for stage in owner.get(f"/matters/{m['id']}/stages")["stages"][1:]:
        m = owner.post(f"/matters/{m['id']}/stage", {"stage": stage, "reason": "No formal decision applies"}, version=m["version"])
    owner.post("/tasks", {"matter_id": m["id"], "title": "Loose end"})
    owner.post(f"/matters/{m['id']}/close", {"reason": "Complete"}, version=m["version"], expect=409)
    m = owner.post(f"/matters/{m['id']}/close", {"reason": "Complete", "acknowledge_open": True}, version=m["version"])
    assert m["status"] == "closed"
    m = owner.post(f"/matters/{m['id']}/reopen", {"reason": "New information"}, version=m["version"])
    assert m["status"] == "open"


def test_stale_version_is_refused(owner, world):
    t = owner.post("/tasks", {"matter_id": world.case_a["id"], "title": "One"})
    owner.patch(f"/tasks/{t['id']}", {"title": "Two"}, t["version"])
    owner.patch(f"/tasks/{t['id']}", {"title": "Three"}, t["version"], expect=409)


def test_chronology_correction_keeps_the_original(owner, world):
    e = owner.post("/chronology", {"matter_id": world.case_a["id"], "occurred_at": "2026-03-03T17:15:00Z", "text": "Crates left"})
    new = owner.post(f"/chronology/{e['id']}/correct", {"text": "Two crates left", "reason": "Miscounted"})
    assert new["supersedes_id"] == e["id"]
    rows = owner.get(f"/chronology?matter_id={world.case_a['id']}")
    assert "Two crates left" in str(rows)
    owner.post(f"/chronology/{e['id']}/correct", {"text": "Three", "reason": "Again"}, expect=409)


def test_bundle_order_page_numbers_index_and_links(owner, world, work):
    ids = [owner.upload(n, pdf(*p), client_id=world.a["id"], matter_id=world.case_a["id"])["version"]["id"] for n, p in (("first.pdf", ["Alpha one", "Alpha two"]), ("second.pdf", ["Beta one"]))]
    work()
    b = owner.post("/bundles", {"matter_id": world.case_a["id"], "title": "Hearing bundle", "items": [{"source_version_id": i, "title": f"Item {n}"} for n, i in enumerate(reversed(ids))]})
    work()
    b = next(x for x in owner.get(f"/bundles?matter_id={world.case_a['id']}") if x["id"] == b["id"])
    assert b["status"] == "ready", b["error"]
    doc = pymupdf.open(stream=owner.call("GET", f"/source-versions/{b['output_version_id']}/content").content)
    parts = b["manifest"]["index"]
    assert [p["source_version_id"] for p in parts] == list(reversed(ids))
    links = [x for page in doc for x in page.get_links() if x["kind"] == pymupdf.LINK_GOTO]
    assert len(links) >= 2
    assert "Beta one" in doc[links[0]["page"]].get_text() and "Alpha one" in doc[links[1]["page"]].get_text()
    assert str(doc.page_count) in doc[-1].get_text()


def test_dependent_tasks_and_verified_deadlines(owner, world):
    mid = world.case_a["id"]
    a = owner.post("/tasks", {"matter_id": mid, "title": "A"})
    b = owner.post("/tasks", {"matter_id": mid, "title": "B", "depends_on_id": a["id"]})
    owner.patch(f"/tasks/{a['id']}", {"depends_on_id": b["id"]}, a["version"], expect=422)
    owner.patch(f"/tasks/{b['id']}", {"state": "done"}, b["version"], expect=409)
    d = owner.post("/deadlines", {"matter_id": mid, "title": "Limit", "due_at": "2026-06-01T09:00:00Z", "basis": "statutory", "source": "Act"}, expect=422)
    d = owner.post("/deadlines", {"matter_id": mid, "title": "Limit", "due_at": "2026-06-01T09:00:00Z", "basis": "statutory", "source": "Act", "jurisdiction": "england_wales"})
    d = owner.post(f"/deadlines/{d['id']}/verify", version=d["version"])
    owner.patch(f"/deadlines/{d['id']}", {"due_at": "2026-06-02T09:00:00Z"}, d["version"], expect=422)
    d = owner.patch(f"/deadlines/{d['id']}", {"due_at": "2026-06-02T09:00:00Z", "override_reason": "Extension agreed"}, d["version"])
    assert d["verified_at"] is None
