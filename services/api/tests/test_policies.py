"""Which version of a policy applied is worked out from dates. Every document and name is made up."""

import json
from datetime import date, timedelta

import pytest
from sqlalchemy import select
from stratum import models as m
from stratum.services import policies
from stratum.services.policies import Span, family, in_text, in_title, month, spans
from test_hearing_claude import claude, night, switch  # noqa: F401
from test_hearing_reader import full  # noqa: F401
from test_hearings import CASE, case, reader  # noqa: F401

DAY = lambda y, mo, d: Span(date(y, mo, d), date(y, mo, d))  # noqa: E731


@pytest.mark.parametrize(("title", "found"), [
    ("Colleague Handbook - April 2026.pdf", month(2026, 4)), ("Discipline Policy - July 2026 (1).pdf", month(2026, 7)), ("Grievance Policy - July 2026- July 2026.pdf", month(2026, 7)),
    ("Safeguarding_2026_Mill_docx.docx", Span(date(2026, 1, 1), date(2026, 12, 31))), ("Conduct 2026-02-01.pdf", DAY(2026, 2, 1)), ("Conduct 1st March 2025.pdf", DAY(2025, 3, 1)),
    ("Conduct May 2024 to June 2025.pdf", None), ("Maybe conduct.pdf", None), ("Conduct 31.02.2025.pdf", Span(date(2025, 1, 1), date(2025, 12, 31))),
])  # fmt: skip
def test_dates_in_file_names(title, found):
    assert in_title(title) == found


def test_dates_and_names_of_policies():
    assert spans("On 2 November 2026, 03/04/2026 and in Sept 2025") == [DAY(2026, 11, 2), DAY(2026, 4, 3), month(2025, 9)]
    assert {family(x) for x in ("Discipline Policy - July 2026 (1).pdf", "Discipline Policy - July 2026.pdf", "discipline_policy_v2.docx")} == {"discipline policy"}
    assert in_text("Effective from 1 January 2024. Next review date: issued 1 May 2030")[0] == DAY(2024, 1, 1)
    assert in_text("Issued: May 2019\nIssued: June 2025")[0] == month(2025, 6) and in_text("Review 1 May 2027. Written in 2024") is None


def put(case, name, text):  # noqa: F811
    case.reader.types[name.rsplit(".", 1)[0].split(" - ")[0]] = "policy"
    case.box.put(f"{CASE}/{name}", text.encode())


def view(case):  # noqa: F811
    out = case.api.get(f"/matters/{case.id}/register")
    return {x["title"]: x for x in out["policies"]["rows"]}, out


def check(case):  # noqa: F811
    case.api.post(f"/matters/{case.id}/policies/check", {})
    case.run()
    return view(case)


def test_a_case_full_of_policies_asks_nothing(case):  # noqa: F811
    """The allegation is dated 2 November 2026."""
    put(case, "Colleague Handbook - April 2026.txt", "Handbook. Be kind to each other at work.")
    put(case, "Discipline Policy - July 2026 (1).txt", "Discipline policy. 2.1 Notes must be signed.")
    put(case, "Discipline Policy - July 2026.txt", "Discipline policy.  2.1 Notes must be signed.")
    put(case, "Discipline Policy - May 2023.txt", "Discipline policy. 2.1 Notes may be signed.")
    put(case, "Safeguarding_2026_Mill.txt", "Safeguarding at the mill.")
    case.reader.types["Safeguarding"] = "policy"
    x = case.prepared()
    rows, out = view(case)
    states = {k: v["state"] for k, v in rows.items() if "20" in k}
    assert states == {"Colleague Handbook - April 2026.txt": "applies", "Discipline Policy - July 2026 (1).txt": "applies", "Discipline Policy - July 2026.txt": "copy", "Discipline Policy - May 2023.txt": "replaced", "Safeguarding_2026_Mill.txt": "assumed"}
    assert not [w for w in out["policy_warnings"] if "Discipline" in w or "Handbook" in w or "Safeguarding" in w]
    assert "before the events" in rows["Colleague Handbook - April 2026.txt"]["why"] and rows["Colleague Handbook - April 2026.txt"]["from_where"] == "its file name"
    assert out["policies"]["events_from"] == "2026-11-02" and out["policies"]["events"][0]["reference"] == "Allegation 1"
    script = json.dumps(case.script(x)["sections"])
    assert "Stratum worked out from the dates" in script and "nobody has confirmed it" in script
    used = {d.title for d in policies.for_script(case.db, case.id)}
    assert "Discipline Policy - July 2026 (1).txt" in used and not {"Discipline Policy - July 2026.txt", "Discipline Policy - May 2023.txt"} & used
    docs = list(case.db.scalars(select(m.CaseDocument).where(m.CaseDocument.policy_check.is_not(None))))
    assert docs and all(d.applicability == "not_checked" for d in docs)  # It is never written down as a person's word.
    assert "Discipline Policy - July 2026.txt" in {r["title"] for r in out["rows"]}  # Still there to read.


def test_what_a_person_says_counts_first_and_settles_the_others(case):  # noqa: F811
    put(case, "Discipline Policy - July 2026.txt", "Discipline policy. 2.1 Notes must be signed.")
    put(case, "Discipline Policy - May 2023.txt", "Discipline policy. 2.1 Notes may be signed.")
    case.prepared()
    rows, _ = view(case)
    old = rows["Discipline Policy - May 2023.txt"]
    row = next(x for x in case.api.get(f"/matters/{case.id}/register")["rows"] if x["id"] == old["id"])
    case.api.patch(f"/case-documents/{old['id']}", {"applicability": "applies"}, row["version"])
    case.run()
    rows, out = view(case)
    assert rows["Discipline Policy - May 2023.txt"]["state"] == "yours" and rows["Discipline Policy - July 2026.txt"]["state"] == "replaced"
    assert f"You said that {old['reference']} applied" == rows["Discipline Policy - July 2026.txt"]["why"]


def test_a_date_that_a_person_enters_is_used(case):  # noqa: F811
    put(case, "Discipline Policy - July 2026.txt", "Discipline policy. 2.1 Notes must be signed.")
    case.prepared()
    row = next(x for x in case.api.get(f"/matters/{case.id}/register")["rows"] if x["title"].startswith("Discipline"))
    case.api.patch(f"/case-documents/{row['id']}", {"applies_from": "2026-12-01"}, row["version"])
    case.run()
    rows, out = view(case)
    found = rows["Discipline Policy - July 2026.txt"]
    assert found["state"] == "later" and found["from"] == "1 December 2026" and found["from_where"] == "the date you entered"
    assert sum("Ask for the earlier version" in w for w in out["policy_warnings"]) == 1


def test_real_conflicts_are_one_question_each(case):  # noqa: F811
    put(case, "Discipline Policy - July 2026 (1).txt", "Discipline policy. 2.1 Notes must be signed.")
    put(case, "Discipline Policy - July 2026.txt", "Discipline policy. 2.1 Notes must be signed twice.")
    x = case.prepared()
    assert case.hearing(x)["state"] == "incomplete" and any("Decide which one applied" in u for u in case.hearing(x)["run"]["unresolved"])
    _, out = view(case)
    mine = [w for w in out["policy_warnings"] if "versions of the same policy" in w]
    assert len(mine) == 1 and "their text differs" in mine[0] and "Decide which one applied" in mine[0]


def test_the_model_only_points_and_invented_words_change_nothing(case):  # noqa: F811
    """No date in the allegation and none in the policy's name: the model names the finding and the words, and the dates are read from them."""
    a = case.api.get(f"/allegations?matter_id={case.id}")["items"][0]
    case.api.patch(f"/allegations/{a['id']}", {"text": "Released two pallets of stock without a delivery note"}, a["version"])
    put(case, "Site Rules.txt", "Site rules. These rules were agreed by everyone on 4 June 2025 at the mill.")
    case.box.put(f"{CASE}/Gate.txt", b"Gate book. On 9 October 2026 the pallets left. The letter went out on 1 December 2026.")
    case.reader.items += [{"quote": "the pallets left", "kind": "chronology", "date": "2026-10-09"}, {"quote": "The letter went out", "kind": "chronology", "date": "2026-12-01"}]
    case.reader.events, case.reader.starts = ["the pallets left"], ["agreed by everyone on 4 June 2025"]
    case.prepared()
    rows, out = view(case)
    found = rows["Site Rules.txt"]
    assert found["state"] == "applies" and found["from"] == "4 June 2025" and found["citation_id"]
    assert out["policies"]["events_from"] == out["policies"]["events_to"] == "2026-10-09" and out["policies"]["events"][0]["citation_id"] and out["policies"]["by"]
    real = type(case.reader).__call__

    def lies(self, body):
        if "find dates in an HR case" in body["messages"][0]["content"]:
            return {"events": ["F1", "F99"], "policies": [{"ref": found["reference"], "quote": "in force from 1 May 2030"}]}
        return real(self, body)

    type(case.reader).__call__ = lies
    try:
        rows, _ = check(case)
    finally:
        type(case.reader).__call__ = real
    assert rows["Site Rules.txt"]["from"] is None and rows["Site Rules.txt"]["state"] == "assumed"


def test_without_any_model_the_rules_still_work(case, owner):  # noqa: F811
    put(case, "Discipline Policy - July 2026.txt", "Discipline policy. 2.1 Notes must be signed.")
    case.run()
    switch(owner, use_local_ai=False)
    for x in case.api.get(f"/matters/{case.id}/register")["rows"]:
        if x["title"].startswith("Discipline") and x["classification"] != "policy":
            case.api.patch(f"/case-documents/{x['id']}", {"classification": "policy"}, x["version"])
    rows, _ = check(case)
    assert rows["Discipline Policy - July 2026.txt"]["state"] == "applies"


def test_claude_compares_them_without_the_name(case, full, owner):  # noqa: F811
    a = case.api.get(f"/allegations?matter_id={case.id}")["items"][0]
    case.api.patch(f"/allegations/{a['id']}", {"text": "Marsh released two pallets of stock without a note"}, a["version"])
    put(case, "Conduct rules.txt", "Conduct rules. Agreed with Jon Marsh on 4 June 2025.")
    case.reader.starts = ["Agreed with [EMPLOYEE_1] on 4 June 2025"]
    owner.patch(f"/meetings/{(x := case.meeting(m.now() + timedelta(hours=9)))['id']}/hearing", {"chair": "me", "claude": True, "claude_names": ["Jonathan Marsh"]}, case.hearing(x)["version"])
    night(case)
    asked = [p for p in full.parts if "find dates in an HR case" in p]
    assert asked and not any("marsh" in p.lower() for p in asked)
    rows, out = view(case)
    assert rows["Conduct rules.txt"]["from"] == "4 June 2025" and "Claude" in out["policies"]["by"]
    assert case.db.scalar(select(m.AiJob).where(m.AiJob.task == "hearing_policies")) is not None


def test_a_case_that_is_not_there_cannot_be_checked(owner):
    owner.post("/matters/00000000-0000-4000-8000-000000000000/policies/check", {}, expect=404)
