import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, patch, post, type S } from "@/lib/api";
import { explain, useAct, useGet, useSession, useToast } from "@/lib/data";
import { date, isoDay, label } from "@/lib/format";
import { DraftCard, NewDraft } from "@/ui/approval";
import { FormBtn, type FieldDef } from "@/ui/form";
import { Act, Btn, Dialog, Empty, Facts, Load, Note, Section, Status } from "@/ui/kit";
import { JURISDICTIONS } from "@/ui/records";
import { newest, Seen, SourcePreview, type Locator } from "@/ui/source";
import type { TabProps } from "./matter";

const fields: FieldDef[] = [
  { name: "question", type: "textarea", rows: 3, required: true }, { name: "issue", label: "The underlying issue", type: "textarea", rows: 2 }, { name: "jurisdiction", options: JURISDICTIONS, required: true },
  { name: "as_at", label: "Law and policy as at", type: "date", hint: "The date that the advice must be right for." }, { name: "research", label: "Research notes", type: "textarea", rows: 5 }, { name: "draft", label: "Draft advice", type: "textarea", rows: 12 }, { name: "follow_up_at", label: "Follow up", type: "datetime" },
];
type Citation = { title: string; quote: string; section?: string; url?: string; legal_source_id?: string; legal_version_id?: string; source_version_id?: string; locator?: Locator };

export function AdviceTab({ m, open }: TabProps) {
  const q = useGet("/advice", { matter_id: m.id, limit: 50 });
  return (
    <>
      {open && <div className="mb-5"><FormBtn kind={q.data?.items.length ? undefined : "primary"} text="Add question" title="Add a question" action="Add question" done="Question added" creating initial={{ jurisdiction: m.jurisdiction, as_at: isoDay() }} fields={fields.slice(0, 4)} save={(v) => post("/advice", undefined, { ...v, matter_id: m.id } as never)} /></div>}
      <Load q={q} empty={<Empty>No question is recorded yet. Write down what the client asked, then research and draft the answer.</Empty>}>{({ items }) => <>{items.map((a) => <AdviceView key={a.id} a={a} m={m} open={open} />)}</>}</Load>
    </>
  );
}

function AdviceView({ a, m, open }: { a: S["AdviceOut"] } & TabProps) {
  const { owner } = useSession();
  const act = useAct();
  const toast = useToast();
  const [confirm, ask] = useState(false);
  const [flags, setFlags] = useState<string[] | null>(null);
  const policies = useGet("/advice/{id}/policies", { id: a.id }).data as { title: string; version: number; effective_from: string; approved: boolean; source_version_id: string }[] | undefined;
  const drafts = useGet("/drafts", { matter_id: m.id, limit: 50 }).data?.items.filter((d) => d.advice_id === a.id) ?? [];
  const cites = a.citations as Citation[];
  const approve = async (acknowledge_unsupported: boolean) => {
    try { await post("/advice/{id}/approve", { id: a.id }, { acknowledge_unsupported }, a.version); await act(async () => {}, "Advice approved"); ask(false); }
    catch (e) { if (e instanceof ApiError && e.code === "unsupported") ask(true); else toast(explain(e), true); }
  };
  return (
    <article className="mb-10">
      <header className="mb-4 flex flex-wrap items-start justify-between gap-3"><div className="max-w-[72ch]"><h2>{a.question}</h2>{a.issue && <p className="text-muted">{a.issue}</p>}</div><Status value={a.status} /></header>
      {a.needs_review && <div className="mb-4"><Note>A legal source or policy that this advice relies on has changed. Check it before you use it again.</Note></div>}
      <div className="grid gap-x-10 gap-y-6 xl:grid-cols-[minmax(0,1.5fr)_minmax(280px,1fr)]">
        <div>
          <Section title={a.approved_text ? "Approved advice" : "Draft advice"} action={open && ["question", "research", "draft"].includes(a.status) && <FormBtn archive={["/advice", a.id, a.version]} wide text="Edit" title="Edit advice" action="Save advice" done="Advice saved" initial={a} fields={fields} save={(v) => patch("/advice/{id}", { id: a.id }, v, a.version)} />}>
            {(a.approved_text ?? a.draft) ? <div className="prose max-w-[72ch] whitespace-pre-wrap">{a.approved_text ?? a.draft}</div> : <p className="text-muted">Nothing drafted yet.</p>}
            <p className="mt-3"><Seen at={a.approved_at} by="Approved" /> <Seen at={a.delivered_at} by="Delivered" /></p>
          </Section>
          <Section title="Sources relied on" action={open && ["question", "research", "draft"].includes(a.status) && <AddCitation a={a} m={m} />}>
            {cites.length ? <ul className="rows">{cites.map((c, i) => <CitationRow key={i} c={c} remove={open && a.status !== "approved" && !a.approved_text ? () => patch("/advice/{id}", { id: a.id }, { citations: cites.filter((_, n) => n !== i) }, a.version) : undefined} />)}</ul> : <Status value="disputed">Unsupported. No source is cited yet</Status>}
          </Section>
          <div className="flex flex-wrap gap-2">
            {a.status === "draft" && owner && <Btn kind="primary" onClick={() => approve(false)}>Approve advice</Btn>}
            {a.approved_text && <NewDraft text="Email this advice" scope={{ client_id: m.client_id!, matter_id: m.id, advice_id: a.id }} initial={{ subject: m.title, body: a.approved_text }} />}
            {a.status === "approved" && <Act run={() => post("/advice/{id}/status", { id: a.id }, { status: "delivered" }, a.version)} done="Recorded as delivered">Record delivery by other means</Act>}
            {a.status === "delivered" && <Act run={() => post("/advice/{id}/status", { id: a.id }, { status: "follow_up" }, a.version)} done="Moved to follow-up">Move to follow-up</Act>}
            {["approved", "delivered", "follow_up"].includes(a.status) && <Act run={() => post("/advice/{id}/status", { id: a.id }, { status: "closed" }, a.version)} done="Advice closed">Close advice</Act>}
            {["approved", "delivered", "follow_up"].includes(a.status) && open && <FormBtn wide text="Revise" title="Revise this advice" action="Save as new draft" done="Draft saved. It needs approval again" intro="Revising returns the advice to draft. The earlier approval stays in the audit trail." initial={a} fields={fields} save={(v) => patch("/advice/{id}", { id: a.id }, v, a.version)} />}
          </div>
          {drafts.length > 0 && <div className="mt-6 flex flex-col gap-4">{drafts.map((d) => <DraftCard key={d.id} draft={d} />)}</div>}
        </div>
        <aside aria-label="Basis of the advice">
          <Section title="Basis"><Facts rows={[["Jurisdiction", label(a.jurisdiction)], ["As at", date(a.as_at)], ["Follow up", date(a.follow_up_at)], ["Research", a.research]]} /></Section>
          <Section title="Policies in force on that date">{policies?.length ? <ul className="rows">{policies.map((p) => <PolicyRow key={p.source_version_id} p={p} />)}</ul> : <p className="text-muted">No client policy covers this date. Add policies on the client's page.</p>}</Section>
          {a.approved_text && (
            <Section title="Reuse as precedent">
              {a.precedent_status === "none" ? <FormBtn wide text="Propose precedent" title="Propose an anonymised precedent" action="Check and propose" intro="Remove names, places and anything that points to the client. Stratum checks for known names, but you must read it yourself." initial={{ text: a.approved_text }} fields={[{ name: "text", label: "Anonymised text", type: "textarea", rows: 12, required: true }]} save={async (v) => setFlags((await post("/advice/{id}/precedent", { id: a.id }, { text: v.text })).flags)} />
                : <><Status value={a.precedent_status} /><p className="my-2 whitespace-pre-wrap text-muted">{a.precedent_text}</p>{a.precedent_status === "proposed" && owner && <div className="flex gap-2"><Act run={() => post("/advice/{id}/precedent/decide", { id: a.id }, { approve: true })} done="Precedent approved">Approve precedent</Act><Act kind="quiet" run={() => post("/advice/{id}/precedent/decide", { id: a.id }, { approve: false })} done="Precedent rejected">Reject</Act></div>}</>}
              {flags && flags.length > 0 && <div className="mt-3"><Note bad>These may still identify someone: {flags.join(", ")}</Note></div>}
            </Section>
          )}
        </aside>
      </div>
      {confirm && <Dialog title="Approve advice without a source?" onClose={() => ask(false)}><p className="mb-5">This advice cites no source. If you approve it, it stays labelled as unsupported.</p><div className="flex justify-end gap-2"><Btn onClick={() => ask(false)}>Cancel</Btn><Btn kind="primary" onClick={() => approve(true)}>Approve as unsupported</Btn></div></Dialog>}
    </article>
  );
}

function PolicyRow({ p }: { p: { title: string; version: number; effective_from: string; approved: boolean; source_version_id: string } }) {
  const [open, set] = useState(false);
  return <li className="py-2"><button className="text-left text-accent hover:underline" aria-expanded={open} onClick={() => set(!open)}>{p.title}, version {p.version}</button><p className="text-muted">From {date(p.effective_from)}{!p.approved && ", not yet approved"}</p>{open && <div className="mt-2 rounded border border-line p-3"><SourcePreview versionId={p.source_version_id} /></div>}</li>;
}

export function CitationRow({ c, remove }: { c: Citation; remove?: () => Promise<unknown> }) {
  const [open, set] = useState(false);
  return (
    <li className="py-2.5">
      <div className="flex flex-wrap items-start justify-between gap-2"><span>{c.legal_source_id ? <Link to={`/knowledge?source=${c.legal_source_id}`}>{c.title}</Link> : <button className="text-accent hover:underline" aria-expanded={open} onClick={() => set(!open)}>{c.title}</button>}{c.section && <span className="text-muted">, {c.section}</span>}</span>{remove && <Act kind="quiet" run={remove} done="Citation removed" aria-label={`Remove citation of ${c.title}`}>Remove</Act>}</div>
      {c.quote && <blockquote className="mt-1 max-w-[70ch] border-l-[3px] border-line pl-3 font-serif text-[15px]">“{c.quote}”</blockquote>}
      {open && c.source_version_id && <div className="mt-2 rounded border border-line p-3"><SourcePreview versionId={c.source_version_id} quote={c.quote} locator={c.locator} /></div>}
    </li>
  );
}

function AddCitation({ a, m }: { a: S["AdviceOut"]; m: S["MatterOut"] }) {
  const mine = useGet("/sources", { client_id: m.client_id!, matter_id: m.id, limit: 200 }).data?.items ?? [];
  const legal = useGet("/legal-sources", { limit: 200 }).data?.items.filter((s) => s.status !== "not_retrieved") ?? [];
  return (
    <FormBtn text="Cite a source" title="Cite a source" action="Add citation" done="Citation added" intro="Stratum checks that the quotation is in the stored source." initial={{ kind: legal.length ? "legal" : "own" }}
      fields={[
        { name: "kind", label: "Kind of source", options: [["legal", "Law, code or guidance"], ["own", "Client document"]], required: true },
        { name: "legal", label: "Legal source", options: legal.map((s) => [s.id, s.title] as const), required: true, when: (v) => v.kind === "legal", hint: legal.length ? undefined : "No legal text is stored yet. Add it under Knowledge." }, { name: "section", label: "Section or paragraph", when: (v) => v.kind === "legal" },
        { name: "source", label: "Document", options: mine.map((s) => [s.id, s.title] as const), required: true, when: (v) => v.kind === "own" }, { name: "quote", label: "Exact words relied on", type: "textarea", rows: 3, required: true },
      ]}
      save={async (v) => {
        const { get } = await import("@/lib/api");
        const cite = v.kind === "legal" ? { legal_version_id: (await get("/legal-sources/{id}/versions", { id: v.legal })).reduce((x, y) => (x.number > y.number ? x : y)).id, section: v.section, quote: v.quote } : { source_version_id: await newest(v.source), quote: v.quote };
        return patch("/advice/{id}", { id: a.id }, { citations: [...a.citations, cite] }, a.version);
      }} />
  );
}
