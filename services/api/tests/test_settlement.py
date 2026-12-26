"""Settlement arithmetic and controls (gate A11)."""

from datetime import date
from decimal import Decimal

import pytest
from stratum import models as m
from stratum.services.settlement import redundancy_weeks

BASE = {"termination_date": "2026-05-31", "employment_start": "2018-04-01", "date_of_birth": "1980-06-15", "annual_salary": "41600.00", "unworked_notice_weeks": "8", "holiday_days_owed": "4.5"}


@pytest.fixture
def s(owner, world):
    return owner.post("/settlements", {"matter_id": world.case_a["id"], "employee_name": "Mara Quill"})["id"]


def calc(owner, s, **kw):
    return owner.post(f"/settlements/{s}/calculate", {**BASE, **kw})["calculation"]


def test_exact_decimal_and_reproducible(owner, s):
    owner.post("/settlement-terms", {"settlement_id": s, "category": "compensation", "description": "Ex gratia", "basis": "discretionary", "amount": "0.10", "tax_treatment": "potentially_exempt"})
    owner.post("/settlement-terms", {"settlement_id": s, "category": "bonus", "description": "Bonus", "basis": "discretionary", "amount": "0.20", "tax_treatment": "taxable"})
    a, b = calc(owner, s), calc(owner, s)
    amounts = {x["label"]: x["amount"] for x in a["lines"]}
    assert amounts["Notice not worked"] == "6400.00" and amounts["Accrued holiday"] == "720.00"
    assert Decimal(a["total"]) == Decimal("7120.30") and a["input_hash"] == b["input_hash"] and a["lines"] == b["lines"]
    assert a["assumptions"] and any("Tax review" in f for f in a["flags"]) and any("notice pay" in f for f in a["flags"])


def test_post_employment_notice_pay_formula(owner, s):
    a = calc(owner, s, penp_basic_pay="3466.67", penp_unworked_days="56", penp_period_days="31", penp_already_taxed="1000.00")
    assert a["inputs"]["post_employment_notice_pay"] == "5262.37"  # 3466.67 x 56 / 31 = 6262.37


@pytest.mark.parametrize(("start", "end", "born", "weeks", "years"), [
    (date(2020, 1, 1), date(2026, 1, 1), date(1990, 1, 1), "6", 6), (date(2020, 1, 1), date(2025, 12, 31), date(1990, 1, 1), "5", 5),
    (date(1990, 1, 1), date(2026, 1, 1), date(1960, 1, 1), "30.0", 20), (date(2020, 1, 1), date(2026, 1, 1), date(1982, 1, 1), "7.5", 6), (date(2020, 1, 1), date(2024, 1, 1), date(2002, 1, 1), "2.0", 4),
])  # fmt: skip
def test_redundancy_weeks(start, end, born, weeks, years):
    assert redundancy_weeks(start, end, born) == (Decimal(weeks), years)


def test_redundancy_needs_a_sourced_rate(owner, s):
    body = {**BASE, "include_statutory_redundancy": True}
    owner.post(f"/settlements/{s}/calculate", body, expect=409)
    owner.post("/statutory-rates", {"name": "weekly_pay_cap", "jurisdiction": "england_wales", "amount": "700.00", "effective_from": "2026-04-06", "source_url": "https://www.gov.uk/example"})
    out = owner.post(f"/settlements/{s}/calculate", body)["calculation"]
    line = next(x for x in out["lines"] if "redundancy" in x["label"].lower())
    assert Decimal(line["amount"]) == Decimal("700.00") * Decimal("10.0") and any("not been verified" in f for f in out["flags"])


def test_approval_needs_reviews_and_changes_undo_it(owner, s, db):
    t = owner.post("/settlement-terms", {"settlement_id": s, "category": "compensation", "description": "Ex gratia", "basis": "discretionary", "amount": "5000.00", "tax_treatment": "potentially_exempt"})
    calc(owner, s)
    row = owner.get(f"/settlements/{s}")
    gaps = owner.post(f"/settlements/{s}/approve", version=row["version"], expect=422)["field_errors"]
    assert {"negotiation", "adviser", "tax_review", "legal_review"} <= set(gaps)
    owner.patch(f"/settlement-terms/{t['id']}", {"status": "agreed"}, t["version"])
    row = owner.patch(f"/settlements/{s}", {"adviser_name": "Oona Byrne", "adviser_firm": "Byrne Law", "adviser_insurance_confirmed": True}, owner.get(f"/settlements/{s}")["version"])
    calc(owner, s)
    for kind in ("tax", "legal"):
        owner.post(f"/settlements/{s}/review", {"kind": kind, "reviewer": "Named reviewer"}, version=owner.get(f"/settlements/{s}")["version"])
    done = owner.post(f"/settlements/{s}/approve", version=owner.get(f"/settlements/{s}")["version"])
    assert done["settlement"]["status"] == "approved"
    t = owner.get(f"/settlement-terms/{t['id']}")
    owner.patch(f"/settlement-terms/{t['id']}", {"amount": "5500.00"}, t["version"])
    now = owner.get(f"/settlements/{s}")
    assert now["status"] == "draft" and now["approved_at"] is None
    assert db.query(m.OutboundDraft).count() == 0  # Nothing is prepared for sending.


def test_agreement_draft_uses_recorded_terms_only(owner, s):
    owner.post("/settlement-terms", {"settlement_id": s, "category": "non_financial", "description": "Agreed reference", "basis": "discretionary"})
    calc(owner, s)
    row = owner.post(f"/settlements/{s}/document", {})
    doc = owner.get(f"/documents/{row['document_id']}/full")
    assert "Agreed reference" in doc["current"]["text"] and "[TO CONFIRM: independent adviser]" in doc["current"]["text"] and doc["document"]["status"] == "draft"


def test_negotiation_is_append_only(owner, s, db):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    owner.post(f"/settlements/{s}/negotiation", {"party": "employer", "text": "Offer", "amount": "5000.00"})
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE negotiation_entries SET text = 'x'"))
