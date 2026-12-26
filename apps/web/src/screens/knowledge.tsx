import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { patch, post, type S } from "@/lib/api";
import { useClients, useGet, useSession } from "@/lib/data";
import { date, dateTime, isoDay, label } from "@/lib/format";
import { FormBtn, type FieldDef } from "@/ui/form";
import { Act, Btn, Dialog, Empty, Facts, Load, Note, Page, Section, Status, Tabs } from "@/ui/kit";
import { JURISDICTIONS } from "@/ui/records";

type Tab = "sources" | "changes" | "research" | "precedents" | "notes" | "rates";
export function Knowledge() {
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as Tab | null) ?? "sources";
  const over = useGet("/knowledge/overview").data as { pending_changes: number; due: number } | undefined;
  return (
    <Page title="Knowledge" sub="Law, guidance, research and approved precedents. Stratum answers only from text that is stored here.">
      <div className="-mx-6 -mt-6 mb-5"><Tabs name="Knowledge" value={tab} onChange={(t) => setParams({ tab: t }, { replace: true })} tabs={[["sources", "Legal sources"], ["changes", over?.pending_changes ? `Changes (${over.pending_changes})` : "Changes"], ["research", "Research"], ["precedents", "Precedents"], ["notes", "Notes"], ["rates", "Statutory rates"]]} /></div>
      {tab === "sources" && <Sources wanted={params.get("source")} />}
      {tab === "changes" && <Changes />}
      {tab === "research" && <Research />}
      {tab === "precedents" && <Precedents />}
      {tab === "notes" && <Notes />}
      {tab === "rates" && <Rates />}
    </Page>
  );
}

const regions = JURISDICTIONS.map((j) => ({ name: `in:${j}`, label: `Applies in ${label(j)}`, type: "check" as const }));
const pack = (v: Record<string, unknown>) => { const out: Record<string, unknown> = {}, jurisdictions: string[] = []; for (const [k, x] of Object.entries(v)) if (k.startsWith("in:")) { if (x) jurisdictions.push(k.slice(3)); } else out[k] = x; return { ...out, jurisdictions }; };
const sourceFields: FieldDef[] = [
  { name: "title", required: true }, { name: "publisher", required: true }, { name: "authority_type", label: "Authority", required: true, options: [["legislation", "Legislation"], ["case_law", "Case law"], ["statutory_code", "Statutory code"], ["guidance", "Guidance"], ["policy", "Policy"], ["recommendation", "Recommendation"]] }, ...regions, { name: "refresh_days", label: "Check for changes every (days)", type: "number", min: 1 },
];
function Sources({ wanted }: { wanted: string | null }) {
  const { owner, canWrite } = useSession();
  const q = useGet("/legal-sources", { limit: 200 });
  const [open, set] = useState(wanted);
  const chosen = q.data?.items.find((s) => s.id === open);
  return (
    <Section title="Legal sources" action={owner && <FormBtn kind="primary" text="Add source" title="Add a legal source" action="Add source" done="Source added. Fetching its text" creating initial={{ authority_type: "legislation", refresh_days: 30, "in:england_wales": true }} intro="Only official sites are fetched. For anything else, add the source and paste its text." fields={[{ name: "url", label: "Address", type: "url", required: true }, ...sourceFields]} save={(v) => post("/legal-sources", undefined, pack(v) as never)} />}>
      <Load q={q} empty={<Empty>No legal sources yet. Add official legislation, codes and guidance before you rely on research here.</Empty>}>{({ items }) => (
        <div className="overflow-x-auto"><table className="table min-w-[720px]"><thead><tr><th scope="col">Source</th><th scope="col">Authority</th><th scope="col">Applies in</th><th scope="col">Status</th><th scope="col">Last checked</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead><tbody>{items.map((s) => (
          <tr key={s.id}><td><button className="text-left font-medium text-accent hover:underline" onClick={() => set(s.id)}>{s.title}</button><span className="block text-muted">{s.publisher}</span></td><td>{label(s.authority_type)}</td><td>{s.jurisdictions.map((j) => label(j)).join(", ")}</td><td><Status value={s.status}>{{ current: "Current", superseded: "Superseded", unavailable: "Could not be fetched", not_retrieved: "No text stored yet" }[s.status]}</Status>{s.last_error && <span className="block text-bad">{s.last_error}</span>}</td><td className="whitespace-nowrap text-muted">{s.last_checked_at ? date(s.last_checked_at) : "Never"}</td>
            <td><span className="flex justify-end">{canWrite && s.authority_type !== "policy" && <Act kind="quiet" run={() => post("/legal-sources/{id}/refresh", { id: s.id })} done="Checking the source">Check now</Act>}{owner && <FormBtn archive={["/legal-sources", s.id, s.version]} kind="quiet" text="Edit" aria-label={`Edit ${s.title}`} title="Edit source" action="Save source" done="Source saved" initial={{ ...s, ...Object.fromEntries(s.jurisdictions.map((j) => [`in:${j}`, true])) }} fields={sourceFields} save={(v) => patch("/legal-sources/{id}", { id: s.id }, pack(v) as never, s.version)} />}</span></td></tr>
        ))}</tbody></table></div>
      )}</Load>
      {chosen && <LegalText s={chosen} close={() => set(null)} />}
    </Section>
  );
}

function LegalText({ s, close }: { s: S["LegalSourceOut"]; close: () => void }) {
  const { owner } = useSession();
  const q = useGet("/legal-sources/{id}/versions", { id: s.id });
  const [at, setAt] = useState("");
  return (
    <Dialog wide title={s.title} onClose={close}>
      <p className="mb-4"><a href={s.url} target="_blank" rel="noreferrer">Open at {s.publisher}</a></p>
      {owner && <div className="mb-4"><FormBtn wide text="Paste text" title="Paste the text" action="Store text" done="Text stored as a new version" intro="Copy it from the official source yourself. It is marked as added by hand." fields={[{ name: "text", type: "textarea", rows: 12, required: true }, { name: "effective_from", label: "In force from", type: "date" }, { name: "effective_to", label: "In force until", type: "date" }, { name: "note", label: "Commencement or other note" }]} save={(v) => post("/legal-sources/{id}/import", { id: s.id }, v as never)} /></div>}
      <Load q={q} empty={<Empty>No text is stored yet. {s.last_error ? `The last attempt failed: ${s.last_error}. ` : ""}Research cannot use this source until it has text.</Empty>}>{(rows) => {
        const v = rows.find((x) => x.id === at) ?? rows[0];
        return (<>
          <div className="mb-3 flex flex-wrap items-center gap-3"><select className="input !w-auto" aria-label="Version" value={v.id} onChange={(e) => setAt(e.target.value)}>{rows.map((x) => <option key={x.id} value={x.id}>Version {x.number}, {date(x.retrieved_at)}</option>)}</select><Status value={v.verified_at ? "verified" : "pending"}>{v.verified_at ? `Checked by a person ${date(v.verified_at)}` : "Not yet checked by a person"}</Status>{owner && !v.verified_at && <Act run={() => post("/legal-versions/{id}/verify", { id: v.id })} done="Version marked as checked">I have checked this text</Act>}</div>
          <Facts rows={[["In force", v.effective_from ? `${date(v.effective_from)}${v.effective_to ? ` to ${date(v.effective_to)}` : " onwards"}` : "Not recorded. Check the official source"], ["Commencement", v.commencement_note], ["Obtained", `${v.retrieval === "manual" ? "Pasted by hand" : "Fetched"} ${dateTime(v.retrieved_at)}`]]} />
          <div className="prose mt-4 max-h-[50vh] overflow-y-auto rounded border border-line p-4" tabIndex={0} role="group" aria-label="Legal text">{(v.sections as { section: string; text: string }[]).map((x, i) => <div key={i}>{x.section && <h3>{x.section}</h3>}<p className="whitespace-pre-wrap">{x.text}</p></div>)}</div>
        </>);
      }}</Load>
    </Dialog>
  );
}

function Changes() {
  const { owner } = useSession();
  const [status, setStatus] = useState("pending");
  const q = useGet("/legal-changes", { status });
  const sources = useGet("/legal-sources", { limit: 200 }).data?.items ?? [];
  return (
    <>
      <div className="mb-4"><select className="input !w-auto" aria-label="Show changes" value={status} onChange={(e) => setStatus(e.target.value)}><option value="pending">Waiting for review</option><option value="reviewed">Reviewed</option><option value="dismissed">Dismissed</option></select></div>
      <Load q={q} empty={<Empty>{status === "pending" ? "No changes are waiting. When a stored source changes, the difference appears here with the advice and templates it may affect." : "None."}</Empty>}>{(rows) => <div className="flex flex-col gap-5">{rows.map((c) => (
        <article key={c.id} className="panel p-5"><div className="mb-3 flex flex-wrap justify-between gap-2"><h3>{sources.find((s) => s.id === c.legal_source_id)?.title ?? "Legal source"}</h3><span className="text-muted">{dateTime(c.created_at)}</span></div>
          <pre className="mb-4 max-h-80 overflow-auto rounded border border-line p-3 font-mono text-xs leading-5" tabIndex={0} role="region" aria-label="What changed">{c.diff.split("\n").map((l, i) => <span key={i} className={`block whitespace-pre-wrap ${l.startsWith("+") ? "bg-[var(--select)]" : l.startsWith("-") ? "text-bad" : "text-muted"}`}>{l || " "}</span>)}</pre>
          <h3 className="mb-1">May affect</h3>{c.impact.length ? <ul className="mb-4 list-disc pl-5">{(c.impact as { kind: string; id: string; title: string }[]).map((i) => <li key={i.id}>{label(i.kind)}: {i.title}</li>)}</ul> : <p className="mb-4 text-muted">No saved advice or template cites this source.</p>}
          {c.status === "pending" ? owner && <div className="flex gap-2"><FormBtn kind="primary" text="Record review" title="Record your review" action="Record review" done="Review recorded" fields={[{ name: "note", label: "What this means for your work", type: "textarea", required: true }]} save={(v) => post("/legal-changes/{id}/review", { id: c.id }, { status: "reviewed", note: v.note }, c.version)} /><FormBtn text="Dismiss" title="Dismiss this change" action="Dismiss change" done="Change dismissed" fields={[{ name: "note", label: "Why it does not matter", type: "textarea", required: true }]} save={(v) => post("/legal-changes/{id}/review", { id: c.id }, { status: "dismissed", note: v.note }, c.version)} /></div> : <p>{c.review_note}</p>}
        </article>
      ))}</div>}</Load>
    </>
  );
}

type Found = { legal_chunk_id: string; legal_source_id: string; title: string; publisher: string; authority_type: string; section: string; text: string; url: string; effective_from: string | null; retrieved_at: string; flags: string[] };
function Research() {
  const { canWrite } = useSession();
  const clients = useClients();
  const go = useNavigate();
  const q = useGet("/research", { limit: 50 });
  const f: FieldDef[] = [{ name: "question", type: "textarea", rows: 3, required: true }, { name: "jurisdiction", options: JURISDICTIONS, required: true }, { name: "as_at", label: "Law as at", type: "date", required: true }];
  return (
    <Section title="Research" action={canWrite && <FormBtn kind="primary" text="New question" title="New research question" action="Search the law" creating initial={{ jurisdiction: "england_wales", as_at: isoDay() }} fields={[...f, { name: "client_id", label: "Client", type: "client" }, { name: "matter_id", label: "Matter", type: "matter" }]} save={async (v) => { const r = await post("/research", undefined, v as never); await post("/research/{id}/search", { id: r.id }); }} />}>
      <Load q={q} empty={<Empty>No research yet. Ask a question to search the stored law and guidance for the right jurisdiction and date.</Empty>}>{({ items }) => <div className="flex flex-col gap-4">{items.map((r) => {
        const x = r.results as { items?: Found[]; warnings?: string[]; left_out?: { title: string; reason: string }[]; policies?: { title: string; version: number }[] };
        return (
          <details key={r.id} className="panel p-5"><summary className="cursor-pointer"><strong>{r.question}</strong><span className="ml-3 text-muted">{label(r.jurisdiction)}, as at {date(r.as_at)}{r.client_id && `, ${clients.name(r.client_id)}`}</span> <Status value={r.status} /></summary>
            <div className="mt-4 flex flex-col gap-3">
              {x.warnings?.map((w) => <Note key={w}>{w}</Note>)}
              <ul className="rows">{x.items?.map((i) => <li key={i.legal_chunk_id} className="py-3"><p><strong>{label(i.authority_type)}: </strong><a href={i.url} target="_blank" rel="noreferrer">{i.title}</a>{i.section && `, ${i.section}`}</p><p className="prose !text-[15px] max-w-[75ch] whitespace-pre-wrap">{i.text}</p><p className="text-muted">{i.publisher}. {i.effective_from ? `In force from ${date(i.effective_from)}. ` : ""}Text obtained {date(i.retrieved_at)}.</p>{i.flags.map((w) => <p key={w}><Status value="needs_review"><span className="whitespace-normal">{w}</span></Status></p>)}</li>)}</ul>
              {!!x.policies?.length && <p>Client policies in force: {x.policies.map((p) => `${p.title} (version ${p.version})`).join(", ")}</p>}
              {!!x.left_out?.length && <details><summary className="cursor-pointer text-accent">Sources left out ({x.left_out.length})</summary><ul className="mt-1 list-disc pl-5">{x.left_out.map((l) => <li key={l.title}>{l.title}: {l.reason}</li>)}</ul></details>}
              <Facts rows={[["Your conclusion", r.conclusion], ["Still unresolved", r.unresolved], ["Reviewed", dateTime(r.reviewed_at)]]} />
              {canWrite && <div className="flex flex-wrap gap-2">
                <FormBtn text="Write conclusion" title="Conclusion" action="Save conclusion" done="Conclusion saved" initial={r} fields={[{ name: "conclusion", type: "textarea", rows: 6 }, { name: "unresolved", label: "Still unresolved", type: "textarea", rows: 3 }]} save={(v) => patch("/research/{id}", { id: r.id }, v, r.version)} />
                <Act run={() => post("/research/{id}/search", { id: r.id })} done="Searched again">Search again</Act>
                <FormBtn kind="quiet" text="Change question" archive={["/research", r.id, r.version]} title="Change the question" action="Save question" done="Question saved. Search again" initial={r} fields={f} save={(v) => patch("/research/{id}", { id: r.id }, v, r.version)} />
                {r.status === "searched" && <Act run={() => post("/research/{id}/review", { id: r.id }, undefined, r.version)} done="Marked as reviewed">Mark reviewed</Act>}
                {!!x.items?.length && <Btn onClick={() => go(`/ai?mode=legal_researcher&law=${x.items!.map((i) => i.legal_chunk_id).join(",")}${r.client_id ? `&client=${r.client_id}` : ""}${r.matter_id ? `&matter=${r.matter_id}` : ""}&ask=${encodeURIComponent(r.question)}`)}>Ask AI about these</Btn>}
              </div>}
            </div>
          </details>
        );
      })}</div>}</Load>
    </Section>
  );
}

function Precedents() {
  const [term, set] = useState("");
  const q = useGet("/precedents", { q: term, limit: 50 });
  return (<>
    <input type="search" className="input mb-4 max-w-md" aria-label="Search precedents" placeholder="Search precedents" value={term} onChange={(e) => set(e.target.value)} />
    <Load q={q} empty={<Empty>{term ? "No precedent matches." : "No precedents yet. Propose one from approved advice. It joins this list after it is anonymised and approved."}</Empty>}>{(rows) => <div className="flex max-w-4xl flex-col gap-4">{rows.map((p, i) => <article key={i} className="panel p-5"><p className="mb-2 flex flex-wrap gap-x-4 text-muted"><span>{label(p.jurisdiction)}</span>{p.as_at && <span>As at {date(p.as_at)}</span>}{p.needs_review && <Status value="needs_review">The law has changed since. Check before reuse</Status>}</p><p className="prose whitespace-pre-wrap">{p.precedent_text}</p></article>)}</div>}</Load>
  </>);
}

function Notes() {
  const { canWrite } = useSession();
  const clients = useClients();
  const [term, set] = useState("");
  const q = useGet("/notes", { q: term, limit: 100 });
  const f: FieldDef[] = [{ name: "title", required: true }, { name: "body", label: "Note", type: "textarea", rows: 8 }, { name: "tags", type: "tags", hint: "Separate with commas." }];
  return (
    <Section title="Notes" action={canWrite && <FormBtn text="Write note" title="Write a note" action="Save note" done="Note saved" creating fields={[...f, { name: "client_id", label: "Client", type: "client", hint: "Leave empty for general knowledge that names no client." }]} save={(v) => post("/notes", undefined, v as never)} />}>
      <input type="search" className="input mb-4 max-w-md" aria-label="Search notes" placeholder="Search notes" value={term} onChange={(e) => set(e.target.value)} />
      <Load q={q} empty={<Empty>{term ? "No notes match." : "No notes yet."}</Empty>}>{({ items }) => <ul className="rows max-w-4xl">{items.map((n) => <li key={n.id} className="py-4"><div className="flex items-start justify-between gap-2"><h3>{n.title}</h3>{canWrite && <span className="flex"><FormBtn kind="quiet" text="Edit" aria-label={`Edit ${n.title}`} title="Edit note" action="Save note" done="Note saved" initial={n} fields={f} save={(v) => patch("/notes/{id}", { id: n.id }, v, n.version)} /><Act kind="quiet" run={() => post("/notes/{id}/archive", { id: n.id }, undefined, n.version)} done="Note archived">Archive</Act></span>}</div><p className="max-w-[75ch] whitespace-pre-wrap">{n.body}</p><p className="mt-1 text-muted">{[n.client_id && clients.name(n.client_id), ...n.tags].filter(Boolean).join(", ")}</p>{n.matter_id && <Link to={`/matters/${n.matter_id}`}>Open matter</Link>}</li>)}</ul>}</Load>
    </Section>
  );
}

function Rates() {
  const { owner } = useSession();
  const q = useGet("/statutory-rates", { limit: 100 });
  const f: FieldDef[] = [{ name: "name", label: "Rate", required: true, options: [["weekly_pay_cap", "Statutory cap on a week's pay"], ["tax_free_termination_threshold", "Termination payment tax threshold"]] }, { name: "jurisdiction", options: JURISDICTIONS, required: true }, { name: "amount", label: "Amount (£)", type: "money", required: true }, { name: "effective_from", label: "In force from", type: "date", required: true }, { name: "effective_to", label: "In force until", type: "date" }, { name: "source_url", label: "Official source", type: "url", required: true }];
  return (
    <Section title="Statutory rates" action={owner && <FormBtn text="Add rate" title="Add a rate" action="Add rate" done="Rate added" creating initial={{ jurisdiction: "england_wales" }} fields={f} save={(v) => post("/statutory-rates", undefined, v as never)} />}>
      <p className="mb-4 max-w-[72ch] text-muted">Settlement figures use these amounts for the date that employment ends. Stratum ships with none: enter each one from the official source, then verify it.</p>
      <Load q={q} empty={<Empty>No rates are recorded. Statutory redundancy cannot be worked out without the weekly pay cap.</Empty>}>{({ items }) => <div className="overflow-x-auto"><table className="table min-w-[640px]"><thead><tr><th scope="col">Rate</th><th scope="col">Applies in</th><th scope="col">In force</th><th scope="col" className="!text-right">Amount</th><th scope="col">Checked</th></tr></thead><tbody>{items.map((r) => <tr key={r.id}><td><a href={r.source_url} target="_blank" rel="noreferrer">{f[0].options!.find((o) => o[0] === r.name)?.[1]}</a></td><td>{label(r.jurisdiction)}</td><td>{date(r.effective_from)}{r.effective_to ? ` to ${date(r.effective_to)}` : " onwards"}</td><td className="text-right font-mono">£{r.amount}</td><td>{r.verified_at ? <Status value="verified" /> : owner ? <Act run={() => post("/statutory-rates/{id}/verify", { id: r.id }, undefined, r.version)} done="Rate verified">Verify</Act> : <Status value="pending">Not verified</Status>}</td></tr>)}</tbody></table></div>}</Load>
    </Section>
  );
}
