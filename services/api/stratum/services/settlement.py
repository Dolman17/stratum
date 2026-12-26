"""Reproducible settlement arithmetic. It applies stated inputs and never asserts tax or legal certainty."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from dateutil.relativedelta import relativedelta
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..context import Ctx
from ..crypto import canonical_hash
from ..errors import conflict, invalid

VERSION = "1.0"
PENNY = Decimal("0.01")
Money = Field(ge=0, max_digits=12, decimal_places=2)


def pence(x: Decimal) -> Decimal:
    return x.quantize(PENNY, ROUND_HALF_UP)


class Inputs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    termination_date: date
    employment_start: date | None = None
    date_of_birth: date | None = None
    annual_salary: Decimal = Money
    weekly_pay: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    holiday_days_owed: Decimal = Field(Decimal(0), ge=0, le=100, max_digits=6, decimal_places=2)
    working_days_per_year: Decimal = Field(Decimal(260), gt=0, le=366)
    unworked_notice_weeks: Decimal = Field(Decimal(0), ge=0, le=104, max_digits=6, decimal_places=2)
    notice_basis: str = Field("contractual", pattern="^(contractual|statutory)$")
    include_statutory_redundancy: bool = False
    # Post-employment notice pay: (basic pay in the last period x unworked days / days in that period) - amounts already taxed.
    penp_basic_pay: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    penp_unworked_days: Decimal | None = Field(None, ge=0, le=800)
    penp_period_days: Decimal | None = Field(None, gt=0, le=366)
    penp_already_taxed: Decimal = Field(Decimal(0), ge=0, max_digits=12, decimal_places=2)

    @model_validator(mode="after")
    def _dates(self) -> Inputs:
        if self.employment_start and self.employment_start >= self.termination_date:
            raise ValueError("Employment must start before it ends")
        return self


def redundancy_weeks(start: date, end: date, born: date) -> tuple[Decimal, int]:
    """Weeks for complete years counted back from the end date: 1.5 from age 41, 1 from 22, otherwise 0.5; at most 20 years."""
    years = min(20, relativedelta(end, start).years)
    weeks = Decimal(0)
    for n in range(years):
        age_at_year_start = relativedelta(end - relativedelta(years=n + 1), born).years
        weeks += Decimal("1.5") if age_at_year_start >= 41 else Decimal(1) if age_at_year_start >= 22 else Decimal("0.5")
    return weeks, years


def rate(db: Session, name: str, jurisdiction: str, on: date) -> m.StatutoryRate | None:
    R = m.StatutoryRate
    return db.scalar(select(R).where(R.name == name, R.jurisdiction == jurisdiction, R.effective_from <= on, (R.effective_to.is_(None)) | (R.effective_to >= on), R.archived_at.is_(None)).order_by(R.effective_from.desc()).limit(1))


def calculate(db: Session, s: m.Settlement, inputs: Inputs, terms: list[m.SettlementTerm]) -> dict[str, Any]:
    lines: list[dict[str, Any]] = []
    assumptions = ["Amounts are gross, before tax and National Insurance.", "Each line is rounded to the nearest penny, halves up."]
    flags: list[str] = []

    def line(label: str, basis: str, amount: Decimal, tax: str, formula: str, term_id: Any = None) -> None:
        lines.append({"label": label, "basis": basis, "amount": str(pence(amount)), "tax_treatment": tax, "formula": formula, "term_id": str(term_id) if term_id else None})

    weekly = inputs.weekly_pay if inputs.weekly_pay is not None else pence(inputs.annual_salary / Decimal(52))
    if inputs.weekly_pay is None:
        assumptions.append(f"A week's pay is annual salary divided by 52 (£{weekly}). Overtime, commission and allowances are not included.")
    if inputs.unworked_notice_weeks:
        line("Notice not worked", inputs.notice_basis, weekly * inputs.unworked_notice_weeks, "taxable", f"£{weekly} x {inputs.unworked_notice_weeks} weeks")
        assumptions.append("Notice length was entered by hand. Check it against the contract and the statutory minimum.")
    if inputs.holiday_days_owed:
        daily = inputs.annual_salary / inputs.working_days_per_year
        line("Accrued holiday", "statutory", daily * inputs.holiday_days_owed, "taxable", f"£{inputs.annual_salary} / {inputs.working_days_per_year} x {inputs.holiday_days_owed} days")
        assumptions.append(f"A day's holiday pay is annual salary divided by {inputs.working_days_per_year} working days.")
    if inputs.include_statutory_redundancy:
        if not (inputs.employment_start and inputs.date_of_birth):
            raise invalid("Statutory redundancy needs a start date and date of birth", employment_start="Required", date_of_birth="Required")
        weeks, years = redundancy_weeks(inputs.employment_start, inputs.termination_date, inputs.date_of_birth)
        cap = rate(db, "weekly_pay_cap", s.jurisdiction, inputs.termination_date)
        if cap is None:
            raise conflict("rate_missing", "Add the statutory weekly pay cap for this date and jurisdiction in Settings, with its source")
        if cap.verified_at is None:
            flags.append("The statutory weekly pay cap has not been verified.")
        if years < 2:
            flags.append("Service is under two complete years. Statutory redundancy pay usually needs two; check entitlement.")
        used = min(weekly, cap.amount)
        line("Statutory redundancy pay", "statutory", used * weeks if years >= 2 else Decimal(0), "potentially_exempt", f"£{used} x {weeks} weeks for {years} complete years (cap £{cap.amount}, {cap.source_url})")
        assumptions.append("Redundancy uses complete years of service to the termination date entered. The statutory relevant date can differ.")
    for t in terms:
        if t.status != "rejected" and t.amount is not None:
            line(t.description[:200], t.basis, t.amount, t.tax_treatment, "Entered term", t.id)
            if t.tax_treatment == "review_required":
                flags.append(f"Tax treatment has not been decided for “{t.description[:80]}”.")
    penp = None
    if inputs.penp_basic_pay is not None and inputs.penp_unworked_days is not None and inputs.penp_period_days is not None:
        penp = max(Decimal(0), pence(inputs.penp_basic_pay * inputs.penp_unworked_days / inputs.penp_period_days) - inputs.penp_already_taxed)
        assumptions.append("Post-employment notice pay uses the figures entered. The correct pay period and day count need tax review.")
        if penp:
            flags.append(f"£{penp} may be taxable as post-employment notice pay. Get this checked.")
    elif inputs.unworked_notice_weeks:
        flags.append("Post-employment notice pay has not been worked out. Enter the figures or get tax advice.")
    total = sum((Decimal(x["amount"]) for x in lines), Decimal(0))
    exempt = sum((Decimal(x["amount"]) for x in lines if x["tax_treatment"] == "potentially_exempt"), Decimal(0))
    threshold = rate(db, "tax_free_termination_threshold", s.jurisdiction, inputs.termination_date)
    if exempt and threshold is None:
        flags.append("No termination payment tax threshold is recorded for this date, so it was not checked.")
    elif exempt and threshold is not None:
        if threshold.verified_at is None:
            flags.append("The termination payment tax threshold has not been verified.")
        if exempt > threshold.amount:
            flags.append(f"Payments marked potentially exempt total £{exempt}, above the recorded threshold of £{threshold.amount}.")
    flags += ["Tax review is required.", "Independent legal advice to the employee is required for a valid agreement."]
    return {
        "lines": lines, "assumptions": assumptions, "flags": list(dict.fromkeys(flags)), "total": pence(total), "post_employment_notice_pay": str(penp) if penp is not None else None,
        "by_basis": {b: str(sum((Decimal(x["amount"]) for x in lines if x["basis"] == b), Decimal(0))) for b in ("contractual", "statutory", "discretionary")},
    }  # fmt: skip


def terms_of(db: Session, s: m.Settlement) -> list[m.SettlementTerm]:
    return list(db.scalars(select(m.SettlementTerm).where(m.SettlementTerm.settlement_id == s.id, m.SettlementTerm.archived_at.is_(None)).order_by(m.SettlementTerm.created_at)))


def state_hash(db: Session, s: m.Settlement) -> str:
    """Identifies exactly what a calculation was based on."""
    return canonical_hash({"v": VERSION, "inputs": s.inputs, "jurisdiction": s.jurisdiction,
                           "terms": [[str(t.id), t.description, t.basis, str(t.amount), t.tax_treatment, t.status] for t in terms_of(db, s)]})  # fmt: skip


def run(ctx: Ctx, s: m.Settlement, inputs: Inputs) -> m.SettlementCalculation:
    s.inputs = inputs.model_dump(mode="json")
    result = calculate(ctx.db, s, inputs, terms_of(ctx.db, s))
    stored = {**s.inputs, "post_employment_notice_pay": result["post_employment_notice_pay"], "by_basis": result["by_basis"]}
    row = m.SettlementCalculation(client_id=s.client_id, settlement_id=s.id, calculation_version=VERSION, inputs=stored, lines=result["lines"], assumptions=result["assumptions"],
                                  flags=result["flags"], total=result["total"], input_hash=state_hash(ctx.db, s))  # fmt: skip
    ctx.db.add(row)
    reopen(s)
    s.status = "calculated"
    ctx.db.flush()
    return row


def reopen(s: m.Settlement) -> None:
    """Any change to figures or terms ends earlier reviews and approval."""
    s.tax_reviewed_at = s.tax_reviewer = s.legal_reviewed_at = s.legal_reviewer = s.approved_at = None
    s.status = "draft"


def latest(db: Session, s: m.Settlement) -> m.SettlementCalculation | None:
    return db.scalar(select(m.SettlementCalculation).where(m.SettlementCalculation.settlement_id == s.id).order_by(m.SettlementCalculation.created_at.desc()).limit(1))


def problems(db: Session, s: m.Settlement) -> dict[str, str]:
    out: dict[str, str] = {}
    calc, terms = latest(db, s), terms_of(db, s)
    if not terms:
        out["terms"] = "Add the settlement terms"
    if any(t.status == "proposed" for t in terms):
        out["negotiation"] = "Some terms are still proposed. Mark each one agreed or rejected"
    if any(t.tax_treatment == "review_required" and t.amount and t.status != "rejected" for t in terms):
        out["tax_treatment"] = "Decide the tax treatment of every payment"
    if calc is None or calc.input_hash != state_hash(db, s):
        out["calculation"] = "Calculate again: the figures or terms have changed"
    if not (s.adviser_name and s.adviser_firm):
        out["adviser"] = "Record the employee's independent adviser"
    if not s.adviser_insurance_confirmed:
        out["adviser_insurance"] = "Confirm the adviser's insurance"
    if not s.tax_reviewed_at:
        out["tax_review"] = "Record the tax review"
    if not s.legal_reviewed_at:
        out["legal_review"] = "Record the legal review"
    return out


def agreement(db: Session, s: m.Settlement) -> dict[str, Any]:
    """Draft agreement text assembled from recorded terms only."""
    calc = latest(db, s)
    out: list[dict[str, Any]] = []

    def heading(t: str) -> None:
        out.append({"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": t}]})

    def para(t: str) -> None:
        out.append({"type": "paragraph", "content": [{"type": "text", "text": t}]})

    client = db.get(m.Client, s.client_id)
    assert client is not None
    out.append({"type": "heading", "attrs": {"level": 1}, "content": [{"type": "text", "text": "Settlement agreement: working draft"}]})
    para("Subject to contract and without prejudice. This draft needs tax review, legal review and independent advice before anyone signs it.")
    heading("Parties")
    para(f"Employer: {client.name}")
    para(f"Employee: {s.employee_name}")
    heading("Termination")
    para(f"Employment ends on {date.fromisoformat(s.inputs['termination_date']).strftime('%-d %B %Y')}." if s.inputs.get("termination_date") else "[TO CONFIRM: termination date]")
    heading("Payments")
    for x in calc.lines if calc else []:
        note = {"taxable": "subject to tax and National Insurance", "potentially_exempt": "tax treatment to be confirmed by tax review", "review_required": "[TO CONFIRM: tax treatment]"}[x["tax_treatment"]]
        para(f"{x['label']}: £{Decimal(x['amount']):,.2f} ({x['basis']}), {note}.")
    if calc:
        para(f"Total before deductions: £{calc.total:,.2f}.")
    heading("Other terms")
    others = [t for t in terms_of(db, s) if t.amount is None and t.status != "rejected"]
    for t in others:
        para(f"{t.description} ({t.basis}, {t.status})")
    if not others:
        para("No other terms are recorded.")
    heading("Confidentiality")
    para(s.confidentiality or "[TO CONFIRM: confidentiality terms, including legally protected disclosures]")
    heading("Independent advice")
    para(f"The employee's independent adviser is {s.adviser_name} of {s.adviser_firm}." if s.adviser_name and s.adviser_firm else "[TO CONFIRM: independent adviser]")
    return {"type": "doc", "content": out}
