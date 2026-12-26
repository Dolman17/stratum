import { useState } from "react";
import { Link } from "react-router-dom";
import { get, patch, post, put, type S } from "@/lib/api";
import { useGet, useSession, useAct } from "@/lib/data";
import { bytes, dateTime, label } from "@/lib/format";
import { FormBtn, type FieldDef } from "@/ui/form";
import { Act, Btn, Dialog, Empty, Facts, Load, Note, Section, Status } from "@/ui/kit";
import { newest, place, SourcePreview, type Locator } from "@/ui/source";
import type { TabProps } from "./matter";

type Link_ = { id: string; version: number; relation: string; quote: string; verification: string; locator: Locator; source_version_id: string; title: string; number: number };
type Cell = { participant_id: string | null; state: string; links: Link_[]; gaps: { id: string; kind: string; description: string }[] };
type Matrix = { participants: { id: string; name: string; role: string }[]; rows: { allegation: { id: string; number: number; text: string; status: string }; cells: Cell[]; one_sided: boolean }[] };
const CELL: Record<string, [string, string]> = { supports: ["found", "Supports"], contradicts: ["warn", "Contradicts"], context: ["open", "Context only"], conflicting: ["conflicting", "Conflicting"], missing: ["missing", "Missing"], not_applicable: ["closed", "Not applicable"], not_assessed: ["open", "Not assessed"] };

export function EvidenceTab({ m, open }: TabProps) {
  const q = useGet("/matters/{id}/evidence-matrix", { id: m.id });
  const [cell, setCell] = useState<{ row: Matrix["rows"][number]; cell: Cell; who: string } | null>(null);
  const x = q.data as Matrix | undefined;
  const people = x?.participants ?? [];
  return (
    <>
      <Section title="Evidence matrix" action={open && x && x.rows.length > 0 && <><LinkEvidence m={m} x={x} /><AddGap m={m} x={x} /></>}>
        <Load q={q}>{() => !x?.rows.length ? <Empty>Add the allegations first. Then link each passage of evidence to the allegation it bears on.</Empty> : (
          <div className="overflow-x-auto"><table className="table">
            <thead><tr><th scope="col" className="min-w-56">Allegation</th>{people.map((p) => <th scope="col" key={p.id} className="min-w-32">{p.name}<span className="block font-normal">{label(p.role)}</span></th>)}<th scope="col" className="min-w-32">Documents and other</th></tr></thead>
            <tbody>{x.rows.map((r) => (
              <tr key={r.allegation.id}><th scope="row" className="!font-normal !text-ink">{r.allegation.number}. {r.allegation.text}{r.one_sided && <span className="mt-1 block"><Status value="uncertain">Evidence points one way only</Status></span>}</th>
                {r.cells.map((c) => { const [tone, word] = CELL[c.state] ?? ["open", label(c.state)]; const who = people.find((p) => p.id === c.participant_id)?.name ?? "Documents and other"; return <td key={c.participant_id ?? "none"}><button className="-mx-2 rounded px-2 py-1 text-left hover:bg-raised" onClick={() => setCell({ row: r, cell: c, who })} aria-label={`${word}. ${who}, allegation ${r.allegation.number}. Show evidence`}><Status value={tone === "warn" ? "uncertain" : tone}>{word}</Status>{c.links.length > 0 && <span className="block text-muted">{c.links.length} {c.links.length === 1 ? "passage" : "passages"}</span>}</button></td>; })}
              </tr>
            ))}</tbody>
          </table></div>
        )}</Load>
      </Section>
      {cell && <CellDialog {...cell} open={open} close={() => setCell(null)} />}
      <Graph m={m} open={open} />
      <Bundles m={m} open={open} />
    </>
  );
}

function CellDialog({ row, cell, who, open, close }: { row: Matrix["rows"][number]; cell: Cell; who: string; open: boolean; close: () => void }) {
  return (
    <Dialog wide title={`Allegation ${row.allegation.number}: ${who}`} onClose={close}>
      <p className="mb-4 text-muted">{row.allegation.text}</p>
      {cell.gaps.map((g) => <div key={g.id} className="mb-3 flex flex-wrap items-center justify-between gap-2"><Status value={g.kind === "not_applicable" ? "closed" : g.kind}>{label(g.kind)}: {g.description}</Status>{open && <Act run={() => get("/evidence-gaps/{id}", { id: g.id }).then((x) => patch("/evidence-gaps/{id}", { id: g.id }, { state: "resolved" }, x.version)).then(close)} done="Gap resolved">Mark resolved</Act>}</div>)}
      {cell.links.length ? cell.links.map((l) => (
        <div key={l.id} className="mb-4 rounded border border-line p-4">
          <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1"><strong>{label(l.relation)}</strong><Status value={l.verification} />
            {open && ["verified", "disputed"].filter((v) => v !== l.verification).map((v) => <Act key={v} kind="quiet" run={() => get("/evidence-links/{id}", { id: l.id }).then((x) => patch("/evidence-links/{id}", { id: l.id }, { verification: v } as never, x.version)).then(close)} done={`Marked as ${v}`}>Mark {v}</Act>)}
            {open && <Act kind="quiet" run={() => post("/evidence-links/{id}/archive", { id: l.id }, undefined, l.version).then(close)} done="Link removed. The source is unchanged">Remove link</Act>}</div>
          <SourcePreview versionId={l.source_version_id} quote={l.quote} locator={l.locator} />
        </div>
      )) : !cell.gaps.length && <Empty>Nothing has been linked here and no gap is recorded. That means it has not been looked at, not that there is no evidence.</Empty>}
    </Dialog>
  );
}

const allegationField = (x: Matrix): FieldDef => ({ name: "allegation_id", label: "Allegation", required: true, options: x.rows.map((r) => [r.allegation.id, `${r.allegation.number}. ${r.allegation.text.slice(0, 80)}`] as const) });
const personField = (x: Matrix): FieldDef => ({ name: "participant_id", label: "Whose evidence", options: x.participants.map((p) => [p.id, p.name] as const), hint: "Leave as none for a document that is nobody's account." });

function LinkEvidence({ m, x }: { m: S["MatterOut"]; x: Matrix }) {
  const sources = useGet("/sources", { client_id: m.client_id!, matter_id: m.id, limit: 200 }).data?.items ?? [];
  return <FormBtn kind="primary" text="Link evidence" title="Link a passage to an allegation" action="Link evidence" done="Evidence linked" intro="Paste the exact words. Stratum finds them in the source and records the place." creating initial={{ relation: "supports" }}
    fields={[allegationField(x), { name: "source", options: sources.map((s) => [s.id, s.title] as const), required: true }, { name: "quote", label: "Exact words", type: "textarea", required: true, rows: 3 }, { name: "relation", label: "How it bears on the allegation", options: ["supports", "contradicts", "context"], required: true }, personField(x), { name: "note", type: "textarea", rows: 2 }]}
    save={async ({ source, ...v }) => post("/evidence-links", undefined, { ...v, matter_id: m.id, source_version_id: await newest(source) } as never)} />;
}
const AddGap = ({ m, x }: { m: S["MatterOut"]; x: Matrix }) => (
  <FormBtn text="Record gap" title="Record a gap" action="Record gap" done="Gap recorded" creating initial={{ kind: "missing" }} fields={[allegationField(x), personField(x), { name: "kind", options: [["missing", "Missing: we need it and do not have it"], ["conflicting", "Conflicting: accounts differ"], ["not_applicable", "Not applicable: not relevant here"]], required: true }, { name: "description", type: "textarea", rows: 3, required: true }]} save={(v) => post("/evidence-gaps", undefined, { ...v, matter_id: m.id } as never)} />
);

function Graph({ m, open }: TabProps) {
  const q = useGet("/matters/{id}/evidence-graph", { id: m.id });
  const g = q.data as { nodes: { id: string; kind: string; label: string }[]; edges: { id: string; from: string; to: string; relation: string; version?: number; derived: boolean }[] } | undefined;
  const [at, setAt] = useState("");
  if (!g?.nodes.length) return null;
  const name = (id: string) => g.nodes.find((n) => n.id === id);
  const focus = at || g.nodes[0].id;
  const near = g.edges.filter((e) => e.from === focus || e.to === focus);
  const options = g.nodes.map((n) => [n.id, `${label(n.kind)}: ${n.label.slice(0, 80)}`] as const);
  const incoming = near.filter((e) => e.to === focus), outgoing = near.filter((e) => e.from === focus);
  const Node = ({ e, id }: { e: (typeof near)[number]; id: string }) => (
    <li className="flex items-start gap-2 py-1.5"><div className="min-w-0 flex-1"><span className="text-muted">{label(e.relation)}</span><button className="block text-left text-accent hover:underline" onClick={() => setAt(id)}>{label(name(id)?.kind)}: {name(id)?.label}</button></div>{!e.derived && open && <Act kind="quiet" run={() => post("/evidence-edges/{id}/archive", { id: e.id }, undefined, e.version)} done="Connection removed">Remove</Act>}</li>
  );
  return (
    <Section title="Connections" action={open && <FormBtn text="Add connection" title="Connect two records" action="Add connection" done="Connection added" creating initial={{ relation: "relates_to" }} fields={[{ name: "from", required: true, options }, { name: "relation", required: true, options: ["supports", "contradicts", "mentions", "authored", "precedes", "relates_to"] }, { name: "to", required: true, options }, { name: "note", type: "textarea", rows: 2 }]} save={({ from, to, ...v }) => { const [fk, fi] = from.split(":"), [tk, ti] = to.split(":"); return post("/evidence-edges", undefined, { ...v, matter_id: m.id, from_kind: fk, from_id: fi, to_kind: tk, to_id: ti } as never); }} />}>
      <div className="grid items-start gap-4 lg:grid-cols-3">
        <div><h3 className="mb-1">Points to it</h3>{incoming.length ? <ul className="rows">{incoming.map((e) => <Node key={e.id} e={e} id={e.from} />)}</ul> : <p className="text-muted">Nothing</p>}</div>
        <div className="panel border-accent p-4"><label className="mb-1 block font-medium" htmlFor="graph-at">Record</label><select id="graph-at" className="input" value={focus} onChange={(e) => setAt(e.target.value)}>{options.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select><p className="mt-3">{name(focus)?.label}</p></div>
        <div><h3 className="mb-1">It points to</h3>{outgoing.length ? <ul className="rows">{outgoing.map((e) => <Node key={e.id} e={e} id={e.to} />)}</ul> : <p className="text-muted">Nothing</p>}</div>
      </div>
    </Section>
  );
}

function Bundles({ m, open }: TabProps) {
  const q = useGet("/bundles", { matter_id: m.id });
  const sources = useGet("/sources", { client_id: m.client_id!, matter_id: m.id, limit: 200 }).data?.items.filter((s) => s.kind !== "bundle") ?? [];
  const [building, build] = useState(false);
  return (
    <Section title="Bundles" action={open && sources.length > 0 && <Btn onClick={() => build(true)}>Build bundle</Btn>}>
      <Load q={q} empty={<Empty>No bundles yet. A bundle puts chosen sources into one indexed PDF with continuous page numbers.</Empty>}>{(rows) => <ul className="rows">{rows.map((b) => (
        <li key={b.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5"><div><p className="font-medium">{b.title}</p><p className="text-muted">{b.items.length} items, {dateTime(b.created_at)}{typeof b.manifest.pages === "number" && `, ${b.manifest.pages} pages`}</p>{b.error && <p className="text-bad">{b.error}</p>}</div><span className="flex items-center gap-3"><Status value={b.status} />{b.output_version_id && <OpenVersion id={b.output_version_id} />}</span></li>
      ))}</ul>}</Load>
      {building && <BundleDialog m={m} sources={sources} close={() => build(false)} />}
    </Section>
  );
}
function OpenVersion({ id }: { id: string }) {
  const v = useGet("/source-versions/{id}", { id }).data;
  return v ? <Link className="btn" to={`/sources/${v.source.id}`}>Open ({bytes(v.version.size)})</Link> : null;
}

function BundleDialog({ m, sources, close }: { m: S["MatterOut"]; sources: S["SourceOut"][]; close: () => void }) {
  const [title, setTitle] = useState(`${m.title}: bundle`);
  const [picked, pick] = useState<S["SourceOut"][]>([]);
  const act = useAct();
  const shift = (i: number, by: number) => pick((p) => { const n = [...p]; const [x] = n.splice(i, 1); n.splice(i + by, 0, x); return n; });
  return (
    <Dialog wide title="Build bundle" onClose={close}>
      <label className="mb-1 block font-medium" htmlFor="b-title">Title</label><input id="b-title" className="input mb-5" value={title} onChange={(e) => setTitle(e.target.value)} />
      <div className="grid gap-6 md:grid-cols-2">
        <div><h3 className="mb-1">Sources</h3><ul className="rows">{sources.filter((s) => !picked.some((p) => p.id === s.id)).map((s) => <li key={s.id} className="flex items-center justify-between gap-2 py-1.5"><span>{s.title}</span><Btn kind="quiet" aria-label={`Add ${s.title}`} onClick={() => pick([...picked, s])}>Add</Btn></li>)}</ul></div>
        <div><h3 className="mb-1">Bundle order</h3>{picked.length ? <ol className="rows">{picked.map((s, i) => <li key={s.id} className="flex items-center gap-1 py-1.5"><span className="flex-1">{i + 1}. {s.title}</span><Btn kind="icon" aria-label={`Move ${s.title} up`} disabled={i === 0} onClick={() => shift(i, -1)}>↑</Btn><Btn kind="icon" aria-label={`Move ${s.title} down`} disabled={i === picked.length - 1} onClick={() => shift(i, 1)}>↓</Btn><Btn kind="icon" aria-label={`Remove ${s.title}`} onClick={() => pick(picked.filter((x) => x !== s))}>×</Btn></li>)}</ol> : <p className="text-muted">Add sources in the order you want them.</p>}</div>
      </div>
      <div className="mt-6 flex justify-end gap-2"><Btn onClick={close}>Cancel</Btn><Btn kind="primary" disabled={!picked.length || !title.trim()} onClick={async () => { if (await act(async () => post("/bundles", undefined, { matter_id: m.id, title, items: await Promise.all(picked.map(async (s) => ({ source_version_id: await newest(s.id), title: s.title }))) }), "Building the bundle")) close(); }}>Build bundle</Btn></div>
    </Dialog>
  );
}

export function Allegations({ m, open }: TabProps) {
  const q = useGet("/allegations", { matter_id: m.id, limit: 100 });
  const fields: FieldDef[] = [{ name: "text", label: "Allegation", type: "textarea", required: true, hint: "State what is alleged, when and by whom, in neutral words." }, { name: "policy_reference", label: "Policy or rule it may breach" }];
  return (
    <Section title="Allegations" action={open && <FormBtn kind="primary" text="Add allegation" title="Add an allegation" action="Add allegation" done="Allegation added" creating fields={fields} save={(v) => post("/allegations", undefined, { ...v, matter_id: m.id } as never)} />}>
      <Load q={q} empty={<Empty>No allegations are recorded. Add each one separately so that it can be tested against its own evidence.</Empty>}>{({ items }) => <ol className="rows">{items.map((a) => (
        <li key={a.id} className="flex items-start gap-4 py-4"><span className="font-mono text-muted">{a.number}</span><div className="min-w-0 flex-1"><p className="max-w-[72ch]">{a.text}</p><p className="mt-1 flex flex-wrap gap-x-4"><Status value={a.status} />{a.policy_reference && <span className="text-muted">{a.policy_reference}</span>}</p></div>
          {open && <FormBtn archive={["/allegations", a.id, a.version]} kind="quiet" text="Edit" aria-label={`Edit allegation ${a.number}`} title={`Edit allegation ${a.number}`} action="Save allegation" done="Allegation saved" initial={a} fields={[...fields, { name: "status", options: ["open", "under_review", "found", "withdrawn"], required: true }]} save={(v) => patch("/allegations/{id}", { id: a.id }, v, a.version)} />}</li>
      ))}</ol>}</Load>
    </Section>
  );
}

const OUTCOMES = ["substantiated", "partially_substantiated", "not_substantiated", "inconclusive"] as const;
export function Findings({ m, open }: TabProps) {
  const { owner } = useSession();
  const q = useGet("/findings", { matter_id: m.id, limit: 100 });
  const allegations = useGet("/allegations", { matter_id: m.id, limit: 100 }).data?.items ?? [];
  const fields: FieldDef[] = [
    { name: "finding_type", label: "Type", required: true, options: [["finding", "Finding of fact"], ["hearing_decision", "Hearing decision"], ["appeal_decision", "Appeal decision"]] },
    { name: "allegation_id", label: "Allegation", options: allegations.map((a) => [a.id, `${a.number}. ${a.text.slice(0, 80)}`] as const), required: true, when: (v) => v.finding_type === "finding" },
    { name: "outcome", options: OUTCOMES, required: true, when: (v) => v.finding_type === "finding" }, { name: "decision", label: "Decision, in the chair's words", required: true, when: (v) => v.finding_type !== "finding" },
    { name: "rationale", label: "Reasoning", type: "textarea", rows: 7, required: true }, { name: "contrary_evidence", label: "Evidence that points the other way", type: "textarea", hint: "Say how you weighed it, or state that none was found." }, { name: "limitations", type: "textarea", rows: 3, hint: "What you could not establish. State if there are none." },
    { name: "mitigation", type: "textarea", rows: 3, when: (v) => v.finding_type !== "finding" }, { name: "appeal_information", label: "How to appeal", type: "textarea", rows: 3, when: (v) => v.finding_type !== "finding" },
  ];
  const pack = ({ decision, ...v }: Record<string, unknown>) => ({ ...v, ...(decision ? { outcome: decision } : {}) });
  return (
    <>
      <div className="mb-5"><Note>A person makes every finding and decision here. AI output cannot be saved as a finding.</Note></div>
      <Section title="Findings and decisions" action={open && <FormBtn wide kind="primary" text="Write finding" title="Write a finding" action="Save draft" done="Draft finding saved" creating initial={{ finding_type: "finding" }} fields={fields} save={(v) => post("/findings", undefined, { ...pack(v), matter_id: m.id } as never)} />}>
        <Load q={q} empty={<Empty>No findings yet. Write one for each allegation when the evidence is in.</Empty>}>{({ items }) => <div className="flex flex-col gap-5">{items.map((f) => {
          const a = allegations.find((x) => x.id === f.allegation_id);
          return (
            <article key={f.id} className="panel p-5">
              <div className="mb-3 flex flex-wrap items-start justify-between gap-2"><h3>{f.finding_type === "finding" ? `${a ? `Allegation ${a.number}: ` : ""}${label(f.outcome).toLowerCase()}` : `${label(f.finding_type)}: ${f.outcome}`}</h3><Status value={f.status} /></div>
              {a && <p className="mb-3 text-muted">{a.text}</p>}
              <div className="prose max-w-[72ch] whitespace-pre-wrap">{f.rationale}</div>
              <div className="mt-4"><Facts rows={[["Contrary evidence", f.contrary_evidence || <Status key="c" value="missing">Not addressed yet</Status>], ["Limitations", f.limitations || <Status key="l" value="missing">Not stated yet</Status>], ["Mitigation", f.mitigation], ["Appeal", f.appeal_information], ["Decided", dateTime(f.decided_at)]]} /></div>
              {f.finding_type === "finding" && f.allegation_id && <Relied f={f} m={m} open={open && f.status === "draft"} />}
              {open && <div className="mt-4 flex flex-wrap gap-2">
                {f.status === "draft" && <FormBtn archive={["/findings", f.id, f.version]} wide text="Edit" title="Edit finding" action="Save draft" done="Draft saved" initial={{ ...f, decision: f.finding_type === "finding" ? "" : f.outcome }} fields={fields.slice(1).map((x) => ({ ...x }))} save={(v) => patch("/findings/{id}", { id: f.id }, pack(v) as never, f.version)} />}
                {f.status === "draft" && owner && <Act kind="primary" run={() => post("/findings/{id}/finalise", { id: f.id }, undefined, f.version)} done="Recorded as final" confirm={{ title: "Record this as final?", text: "You confirm that this is your own conclusion, and that you have weighed the evidence on both sides. A final record cannot be edited. You can revise it, which keeps this version.", action: "Record as final" }}>Record as final</Act>}
                {f.status === "final" && <Act run={() => post("/findings/{id}/revise", { id: f.id }, undefined, f.version)} done="New draft created from this finding">Revise</Act>}
              </div>}
            </article>
          );
        })}</div>}</Load>
      </Section>
    </>
  );
}

function Relied({ f, m, open }: { f: S["FindingOut"]; m: S["MatterOut"]; open: boolean }) {
  const links = useGet("/evidence-links", { matter_id: m.id, allegation_id: f.allegation_id, limit: 200 });
  const chosen = useGet("/findings/{id}/evidence", { id: f.id });
  const act = useAct();
  const ids = chosen.data?.evidence_link_ids ?? [];
  return (
    <fieldset className="mt-4"><legend className="mb-1 font-medium">Evidence relied on</legend>
      <Load q={links} empty={<p className="text-muted">No evidence is linked to this allegation yet.</p>}>{({ items }) => <ul className="rows">{items.map((l) => (
        <li key={l.id} className="py-1.5"><label className="flex items-start gap-3"><input type="checkbox" className="mt-1 accent-[var(--action)]" disabled={!open || !chosen.data} checked={ids.includes(l.id)} onChange={(e) => void act(() => put("/findings/{id}/evidence", { id: f.id }, { evidence_link_ids: e.target.checked ? [...ids, l.id] : ids.filter((x) => x !== l.id) }))} /><span><span className={l.relation === "contradicts" ? "text-warn" : "text-muted"}>{label(l.relation)}: </span>“{l.quote}” <span className="text-muted">{place(l.locator)}</span></span></label></li>
      ))}</ul>}</Load>
    </fieldset>
  );
}
