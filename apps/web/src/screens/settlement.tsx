import { Link } from "react-router-dom";
import { patch, post, type S } from "@/lib/api";
import { useGet, useSession } from "@/lib/data";
import { date, dateTime, label, money } from "@/lib/format";
import { FormBtn, type FieldDef } from "@/ui/form";
import { Act, Empty, Facts, Load, Note, Section, Status } from "@/ui/kit";
import { JURISDICTIONS } from "@/ui/records";
import type { TabProps } from "./matter";

const people: FieldDef[] = [
  { name: "employee_name", label: "Employee", required: true }, { name: "jurisdiction", options: JURISDICTIONS, required: true }, { name: "confidentiality", label: "Confidentiality terms", type: "textarea", hint: "Include the disclosures that the law protects." },
  { name: "adviser_name", label: "Employee's independent adviser" }, { name: "adviser_firm", label: "Adviser's firm" }, { name: "adviser_insurance_confirmed", label: "The adviser's insurance is confirmed", type: "check" },
];
const term: FieldDef[] = [
  { name: "category", options: ["notice", "holiday", "salary", "bonus", "redundancy", "compensation", "benefit", "legal_fees", "non_financial"], required: true }, { name: "description", required: true }, { name: "amount", label: "Amount (£)", type: "money", hint: "Leave empty for terms with no payment." },
  { name: "basis", options: ["contractual", "statutory", "discretionary"], required: true }, { name: "tax_treatment", label: "Tax treatment", options: ["taxable", "potentially_exempt", "review_required"], required: true }, { name: "status", options: ["proposed", "agreed", "rejected"], required: true },
];
const inputs: FieldDef[] = [
  { name: "termination_date", label: "Employment ends", type: "date", required: true }, { name: "employment_start", label: "Employment started", type: "date" }, { name: "date_of_birth", label: "Date of birth", type: "date", hint: "Needed only for statutory redundancy." },
  { name: "annual_salary", label: "Annual salary (£)", type: "money", required: true }, { name: "weekly_pay", label: "A week's pay (£)", type: "money", hint: "Leave empty to use the salary divided by 52." }, { name: "unworked_notice_weeks", label: "Weeks of notice not worked", type: "number", min: 0, step: "0.5", required: true }, { name: "notice_basis", label: "Notice is", options: ["contractual", "statutory"], required: true },
  { name: "holiday_days_owed", label: "Days of holiday owed", type: "number", min: 0, step: "0.5", required: true }, { name: "working_days_per_year", label: "Working days in a year", type: "number", min: 1, required: true }, { name: "include_statutory_redundancy", label: "Include statutory redundancy pay", type: "check" },
  { name: "penp_basic_pay", label: "Post-employment notice pay: basic pay in the last pay period (£)", type: "money" }, { name: "penp_period_days", label: "Post-employment notice pay: days in that pay period", type: "number", min: 1 }, { name: "penp_unworked_days", label: "Post-employment notice pay: days of notice not worked", type: "number", min: 0 }, { name: "penp_already_taxed", label: "Post-employment notice pay: pay in lieu that is already taxed (£)", type: "money", required: true },
];

export function SettlementTab({ m, open }: TabProps) {
  const list = useGet("/settlements", { matter_id: m.id, limit: 5 });
  return <Load q={list} empty={<Empty action={open && <FormBtn kind="primary" text="Start settlement" title="Start a settlement" action="Start settlement" done="Settlement started" creating initial={{ jurisdiction: m.jurisdiction }} fields={people} save={(v) => post("/settlements", undefined, { ...v, matter_id: m.id } as never)} />}>No settlement is recorded. Start one to list the terms, work out the figures and track the reviews that it needs.</Empty>}>{({ items }) => <>{items.map((s) => <One key={s.id} id={s.id} open={open} />)}</>}</Load>;
}

function One({ id, open }: { id: string; open: boolean }) {
  const { owner } = useSession();
  const q = useGet("/settlements/{id}/full", { id });
  const terms = useGet("/settlement-terms", { settlement_id: id, limit: 100 });
  const past = useGet("/settlements/{id}/calculations", { id });
  return (
    <Load q={q}>{({ settlement: s, calculation: c, problems }) => {
      const gaps = Object.values(problems) as string[];
      return (
        <div className="max-w-[1080px]">
          <div className="mb-6"><Note>These are working figures, not tax or legal advice. A qualified person must review them, and the employee needs independent advice before signing.</Note></div>
          <Section title={`Settlement with ${s.employee_name}`} action={<><Status value={s.status} />{open && <FormBtn text="Edit parties" title="Parties and adviser" action="Save parties" done="Parties saved" initial={s} fields={people} save={(v) => patch("/settlements/{id}", { id }, v, s.version)} />}</>}>
            <Facts rows={[["Jurisdiction", label(s.jurisdiction)], ["Independent adviser", [s.adviser_name, s.adviser_firm].filter(Boolean).join(", ") || "Not recorded"], ["Adviser's insurance", s.adviser_insurance_confirmed ? "Confirmed" : "Not confirmed"], ["Confidentiality", s.confidentiality], ["Tax review", s.tax_reviewed_at ? `${s.tax_reviewer}, ${date(s.tax_reviewed_at)}` : "Not done"], ["Legal review", s.legal_reviewed_at ? `${s.legal_reviewer}, ${date(s.legal_reviewed_at)}` : "Not done"]]} />
          </Section>
          <Section title="Terms" action={open && <FormBtn text="Add term" title="Add a term" action="Add term" done="Term added" creating initial={{ basis: "contractual", tax_treatment: "review_required", status: "proposed", category: "notice" }} fields={term} save={(v) => post("/settlement-terms", undefined, { ...v, settlement_id: id } as never)} />}>
            <Load q={terms} empty={<Empty>No terms yet. Add each payment and each promise separately.</Empty>}>{({ items }) => (
              <div className="overflow-x-auto"><table className="table"><thead><tr><th scope="col">Term</th><th scope="col">Basis</th><th scope="col">Tax</th><th scope="col">Status</th><th scope="col" className="!text-right">Amount</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead><tbody>{items.map((t) => (
                <tr key={t.id}><td>{t.description}<span className="block text-muted">{label(t.category)}</span></td><td>{label(t.basis)}</td><td>{t.tax_treatment === "review_required" ? <Status value="review_required">Review needed</Status> : label(t.tax_treatment)}</td><td><Status value={t.status} /></td><td className="text-right font-mono">{money(t.amount) || "None"}</td>
                  <td>{open && <span className="flex"><FormBtn kind="quiet" text="Edit" aria-label={`Edit ${t.description}`} title="Edit term" action="Save term" done="Term saved" initial={t} fields={term} save={(v) => patch("/settlement-terms/{id}", { id: t.id }, v, t.version)} /><Act kind="quiet" run={() => post("/settlement-terms/{id}/archive", { id: t.id }, undefined, t.version)} done="Term removed" aria-label={`Remove ${t.description}`}>Remove</Act></span>}</td></tr>
              ))}</tbody></table></div>
            )}</Load>
          </Section>
          <Section title="Calculation" action={open && <FormBtn wide kind={c ? undefined : "primary"} text={c ? "Calculate again" : "Calculate"} title="Figures for the calculation" action="Calculate" done="Calculated" initial={{ holiday_days_owed: 0, working_days_per_year: 260, unworked_notice_weeks: 0, notice_basis: "contractual", penp_already_taxed: "0", ...s.inputs }} fields={inputs} save={(v) => post("/settlements/{id}/calculate", { id }, v as never)} />}>
            {!c ? <p className="text-muted">Enter the pay, dates and notice to work out the figures.</p> : (
              <>
                {"calculation" in problems && <div className="mb-3"><Note>{problems.calculation as string}</Note></div>}
                <div className="overflow-x-auto"><table className="table"><thead><tr><th scope="col">Payment</th><th scope="col">How it was worked out</th><th scope="col">Basis</th><th scope="col">Tax</th><th scope="col" className="!text-right">Amount</th></tr></thead>
                  <tbody>{(c.lines as { label: string; basis: string; amount: string; tax_treatment: string; formula: string }[]).map((l, i) => <tr key={i}><td>{l.label}</td><td className="text-muted">{l.formula}</td><td>{label(l.basis)}</td><td>{label(l.tax_treatment)}</td><td className="text-right font-mono">{money(l.amount)}</td></tr>)}
                    <tr><th scope="row" colSpan={4} className="!text-ink">Total before deductions</th><td className="text-right font-mono font-semibold">{money(c.total)}</td></tr></tbody></table></div>
                <div className="mt-5 grid gap-6 lg:grid-cols-2"><div><h3 className="mb-1">Check these</h3><ul className="list-disc space-y-1 pl-5">{c.flags.map((f) => <li key={f}>{f}</li>)}</ul></div><div><h3 className="mb-1">Assumptions</h3><ul className="list-disc space-y-1 pl-5 text-muted">{c.assumptions.map((f) => <li key={f}>{f}</li>)}</ul></div></div>
                {(past.data?.length ?? 0) > 1 && <details className="mt-4"><summary className="cursor-pointer text-accent">Earlier calculations</summary><ul className="mt-2">{past.data!.slice(1).map((x) => <li key={x.id}>{dateTime(x.created_at)}: {money(x.total)}</li>)}</ul></details>}
              </>
            )}
          </Section>
          <Negotiation id={id} open={open} />
          <Section title="Before it can be approved">
            {gaps.length ? <ul className="mb-4 space-y-1">{gaps.map((g) => <li key={g}><Status value="missing">{g}</Status></li>)}</ul> : <p className="mb-4"><Status value="ready">{s.status === "approved" ? `Approved ${dateTime(s.approved_at)}` : "Everything is recorded"}</Status></p>}
            <div className="flex flex-wrap gap-2">
              {owner && open && c && (["tax", "legal"] as const).map((kind) => <FormBtn key={kind} text={`Record ${kind} review`} title={`Record the ${kind} review`} action="Record review" done="Review recorded" intro="Name the qualified person who reviewed the present figures and terms. Any later change clears this." fields={[{ name: "reviewer", label: "Reviewer and firm", required: true }]} save={(v) => post("/settlements/{id}/review", { id }, { kind, reviewer: v.reviewer }, s.version)} />)}
              {open && <Act run={() => post("/settlements/{id}/document", { id })} done="Working draft created">{s.document_id ? "Update working draft" : "Create working draft"}</Act>}
              {s.document_id && <Link className="btn" to={`/documents/${s.document_id}`}>Open working draft</Link>}
              {owner && open && s.status !== "approved" && <Act kind="primary" disabled={gaps.length > 0} run={() => post("/settlements/{id}/approve", { id }, undefined, s.version)} done="Settlement approved">Approve settlement</Act>}
            </div>
          </Section>
        </div>
      );
    }}</Load>
  );
}

function Negotiation({ id, open }: { id: string; open: boolean }) {
  const q = useGet("/settlements/{id}/negotiation", { id });
  return (
    <Section title="Negotiation" action={open && <FormBtn text="Record exchange" title="Record an exchange" action="Record exchange" done="Exchange recorded" creating initial={{ party: "employer", without_prejudice: true }} fields={[{ name: "party", label: "Who", options: ["employer", "employee", "adviser"], required: true }, { name: "text", label: "What was said or offered", type: "textarea", required: true }, { name: "amount", label: "Amount (£)", type: "money" }, { name: "occurred_at", label: "When", type: "datetime" }, { name: "without_prejudice", label: "Without prejudice", type: "check" }]} save={(v) => post("/settlements/{id}/negotiation", { id }, v as never)} />}>
      <Load q={q} empty={<p className="text-muted">No offers or replies are recorded.</p>}>{(rows: S["NegotiationEntryOut"][]) => <ol className="rows">{rows.map((n) => <li key={n.id} className="grid grid-cols-[130px_minmax(0,1fr)_auto] gap-3 py-2.5"><time className="font-mono text-[13px] text-muted">{dateTime(n.occurred_at)}</time><span><strong>{label(n.party)}: </strong>{n.text}{n.without_prejudice && <span className="block text-muted">Without prejudice</span>}</span><span className="font-mono">{money(n.amount)}</span></li>)}</ol>}</Load>
    </Section>
  );
}
