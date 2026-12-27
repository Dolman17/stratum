import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { get, patch, post, put, raw, type ApiError, type S } from "@/lib/api";
import { useAct, useClients, useGet, useSession } from "@/lib/data";
import { date, dateTime, label } from "@/lib/format";
import { ApprovalCard, EraseBtn } from "@/ui/approval";
import { Field, FormBtn } from "@/ui/form";
import { Act, Btn, Dialog, Empty, Load, Note, Section, Status } from "@/ui/kit";

type Gates = { gates: { id: string; label: string; confirmed_at: string | null; note: string | null }[]; signed_off: boolean };
export function Governance() {
  const q = useGet("/ops/governance");
  return <Load q={q}>{(x) => { const g = x as unknown as Gates; return (
    <div className="max-w-4xl"><div className="mb-4"><Note>{g.signed_off ? "Every item is signed off. Real client data may be entered." : "Until every item is signed off, only made-up clients can be created. These are your decisions, and Stratum does not check the law for you."}</Note></div>
      <ul className="rows">{g.gates.map((i) => <li key={i.id} className="flex flex-wrap items-start justify-between gap-2 py-3"><span><strong className="font-medium">{i.label}</strong>{i.note && <span className="block text-muted">{i.note}</span>}<span className="block"><Status value={i.confirmed_at ? "confirmed" : "missing"}>{i.confirmed_at ? `Signed off ${date(i.confirmed_at)}` : "Not signed off"}</Status></span></span>
        <FormBtn text={i.confirmed_at ? "Change" : "Sign off"} aria-label={`${i.confirmed_at ? "Change" : "Sign off"}: ${i.label}`} title={i.label} action="Save sign-off" done="Saved" initial={{ confirmed: !!i.confirmed_at, note: i.note }} fields={[{ name: "confirmed", label: "This is in place", type: "check" }, { name: "note", label: "Evidence, and where it is kept", type: "textarea", required: true }]} save={(v) => put("/ops/governance/{gate}", { gate: i.id }, v as never)} /></li>)}</ul></div>
  ); }}</Load>;
}

type Item = { kind: string; id: string; title: string; rule: string; reason: string | null };
type Preview = { remove: Item[]; keep: Item[] };
const CATS = [["recording", "Recordings"], ["transcript", "Transcripts"], ["email", "Emails"], ["document", "Documents"], ["closed_matter", "Closed matters"], ["temp_export", "Draft exports"]] as const;
export function Retention() {
  const clients = useClients();
  const act = useAct();
  const rules = useGet("/retention-rules", { limit: 100 });
  const holds = useGet("/legal-holds", { limit: 100 });
  const [ask, setAsk] = useState(false);
  const preview = useGet("/ops/retention/preview", undefined, { enabled: ask });
  const purges = useGet("/ops/purges");
  const [approval, setApproval] = useState<S["ApprovalDetail"] | null>(null);
  const edit = [{ name: "days", label: "Keep for (days)", type: "number" as const, min: 1, required: true }, { name: "basis", label: "Why this long", type: "textarea" as const, rows: 2, required: true }, { name: "enabled", label: "Use this rule", type: "check" as const }];
  return (
    <div className="max-w-4xl">
      <Section title="How long records are kept" action={<FormBtn text="Add rule" title="Retention rule" action="Save rule" done="Rule saved" creating fields={[{ name: "category", label: "Records", options: CATS, required: true }, { name: "client_id", label: "Only for this client", type: "client" }, ...edit]} save={(v) => post("/retention-rules", undefined, v as never)} />}>
        <p className="mb-3 text-muted">Rules never delete anything by themselves. They only list what is due.</p>
        <Load q={rules} empty={<Empty>No rules yet, so nothing is ever due for removal.</Empty>}>{({ items }) => <ul className="rows">{items.map((r) => <li key={r.id} className="flex flex-wrap items-start justify-between gap-2 py-2"><span>{CATS.find((c) => c[0] === r.category)?.[1]}, {r.days} days{r.client_id && `, ${clients.name(r.client_id)}`}<span className="block text-muted">{r.basis}</span>{!r.enabled && <Status value="paused">Not in use</Status>}</span><span className="flex"><FormBtn kind="quiet" text="Edit" title="Edit rule" action="Save rule" done="Rule saved" initial={r} fields={edit} save={(v) => patch("/retention-rules/{id}", { id: r.id }, v, r.version)} /><Act kind="quiet" run={() => post("/retention-rules/{id}/archive", { id: r.id }, undefined, r.version)} done="Rule removed">Remove</Act></span></li>)}</ul>}</Load>
      </Section>
      <Section title="Legal holds" action={<FormBtn text="Add hold" title="Legal hold" action="Add hold" done="Hold added. These records cannot be removed" creating fields={[{ name: "client_id", label: "Client", type: "client", required: true }, { name: "matter_id", label: "Only this matter", type: "matter" }, { name: "reason", type: "textarea", required: true }]} save={(v) => post("/legal-holds", undefined, v as never)} />}>
        <Load q={holds} empty={<p className="text-muted">No holds. Add one when a claim is likely, so that nothing relevant is removed.</p>}>{({ items }) => <ul className="rows">{items.map((h) => <li key={h.id} className="flex flex-wrap items-start justify-between gap-2 py-2"><span>{clients.name(h.client_id)}{h.matter_id ? ", one matter" : ", everything"}<span className="block text-muted">{h.reason}</span>{h.released_at && <span className="block text-muted">Ended {date(h.released_at)}: {h.release_reason}</span>}</span>{!h.released_at && <FormBtn text="End hold" title="End this hold" action="End hold" done="Hold ended" fields={[{ name: "reason", type: "textarea", required: true }]} save={(v) => post("/legal-holds/{id}/release", { id: h.id }, v as never)} />}</li>)}</ul>}</Load>
      </Section>
      <Section title="Due for removal" action={<Btn onClick={() => (ask ? void preview.refetch() : setAsk(true))}>Check what is due</Btn>}>
        {!ask ? <p className="text-muted">Checking lists the records. It removes nothing.</p> : <Load q={preview}>{(x) => { const p = x as unknown as Preview; return (<>
          <h3 className="mb-1">Would be removed ({p.remove.length})</h3>{p.remove.length ? <ul className="rows mb-4">{p.remove.map((i) => <li key={i.id} className="py-1.5">{i.title}</li>)}</ul> : <p className="mb-4 text-muted">Nothing is due.</p>}
          <h3 className="mb-1">Kept despite its age ({p.keep.length})</h3>{p.keep.length ? <ul className="rows mb-4">{p.keep.map((i) => <li key={i.id} className="py-1.5">{i.title} <span className="text-muted">{i.reason}</span></li>)}</ul> : <p className="mb-4 text-muted">None.</p>}
          {p.remove.length > 0 && <Btn kind="danger" onClick={async () => { await act(async () => setApproval(await post("/ops/retention/request"))); }}>Ask to remove these</Btn>}
        </>); }}</Load>}
        {approval && <Dialog wide title="Approve removal" onClose={() => setApproval(null)}><ApprovalCard approval={approval} close={() => setApproval(null)} /></Dialog>}
      </Section>
      {!!purges.data?.length && <Section title="Past removals"><ul className="rows">{purges.data.map((p) => <li key={p.id} className="flex justify-between py-1.5"><span>{dateTime(p.created_at)}</span><Status value={p.status} /></li>)}</ul></Section>}
      <SubjectAccess />
    </div>
  );
}

type Found = { id: string; kind: string; source: string; page: number | null; text: string; linked: boolean; matter_id: string | null; meeting_id: string | null };
type Gap = { id: string; title: string; version?: number; failed?: boolean };
type Gaps = { files: Gap[]; recordings: Gap[]; matters: Gap[] };
function SubjectAccess() {
  const [found, setFound] = useState<{ rows: Found[]; gaps: Gaps } | null>(null);
  const search = async (v: Record<string, unknown>) => {
    const [rows, gaps] = await Promise.all([post("/ops/subject-access", undefined, v as never), post("/ops/subject-access/gaps", undefined, v as never)]);
    setFound({ rows: rows as unknown as Found[], gaps: gaps as unknown as Gaps });
  };
  const list = (title: string, why: string, items: Gap[], to: string) => items.length > 0 && (
    <div className="mb-4"><h4 className="font-medium">{title} ({items.length})</h4><p className="text-muted">{why}</p><ul className="list-disc pl-5">{items.map((x) => <li key={`${x.id}${x.version ?? ""}`}><Link to={`${to}/${x.id}`}>{x.title}</Link>{x.failed && " (could not be read)"}</li>)}</ul></div>
  );
  return (
    <Section title="Subject access requests" action={<FormBtn text="Find a person's data" title="Find a person's data" action="Find records" fields={[{ name: "client_id", label: "Client", type: "client", required: true }, { name: "names", label: "Names to look for", type: "tags", required: true, hint: "Include initials in capitals, nicknames, former names and email addresses. Separate with commas." }]} save={search} />}>
      {found === null ? <p className="max-w-[72ch] text-muted">Lists every record of one client that names the person or is linked to them. Other people's names are masked, but you must check the result before you disclose it.</p> : (<>
        <h3 className="mb-1">Records found ({found.rows.length})</h3>
        {found.rows.length === 0 ? <Empty>No record names that person.</Empty> : <ul className="rows mb-5">{found.rows.map((r) => { const to = r.meeting_id ? `/meetings/${r.meeting_id}` : r.matter_id ? `/matters/${r.matter_id}` : null; return <li key={`${r.kind}${r.id}${r.source}`} className="py-3"><strong className="font-medium">{r.source}{r.page && `, page ${r.page}`}</strong>{r.linked && <span className="text-muted"> (linked to them, without their name)</span>}<p className="prose !text-[15px] whitespace-pre-wrap">{r.text}</p>{to && <Link to={to}>{r.meeting_id ? "Open the meeting" : "Open the matter"}</Link>}</li>; })}</ul>}
        <h3 className="mb-1">Check these yourself</h3>
        {found.gaps.files.length + found.gaps.recordings.length + found.gaps.matters.length === 0 && <p className="mb-4 text-muted">Every file was read and every recording has a transcript.</p>}
        {list("Matters they are part of", "Read these in full. Records may describe the person without naming them.", found.gaps.matters, "/matters")}
        {list("Files that were not searched", "Stratum could not read these, or has not read them yet.", found.gaps.files, "/sources")}
        {list("Recordings without a transcript", "Listen to these, or transcribe them and search again.", found.gaps.recordings, "/meetings")}
        <p className="max-w-[72ch] text-muted">Also search your Gmail and Dropbox. Stratum holds only what it has brought in.</p>
      </>)}
    </Section>
  );
}

export function Audit() {
  const [event, setEvent] = useState("");
  const [client, setClient] = useState("");
  const [before, setBefore] = useState<number | undefined>();
  const clients = useClients();
  const q = useGet("/ops/audit", { event, client_id: client, before, limit: 100 });
  const [check, setCheck] = useState<{ valid: boolean; checked: number; broken_at: number | null } | null>(null);
  const act = useAct();
  return (<>
    <div className="mb-3 grid max-w-3xl items-end gap-3 sm:grid-cols-[1fr_1fr_auto]"><Field def={{ name: "event", label: "Event starts with", placeholder: "document" }} value={event} onChange={(v) => { setEvent(v as string); setBefore(undefined); }} /><Field def={{ name: "client_id", label: "Client", type: "client", none: "Every client" }} value={client} onChange={(v) => { setClient(v as string); setBefore(undefined); }} /><Btn onClick={() => act(async () => setCheck((await get("/ops/audit/verify")) as never))}>Check the log</Btn></div>
    {check && <p className="mb-3"><Status value={check.valid ? "verified" : "failed"}>{check.valid ? `All ${check.checked} entries are intact and in order` : `The log was changed at entry ${check.broken_at}. Restore a backup and investigate`}</Status></p>}
    <Load q={q} empty={<Empty>No events match.</Empty>}>{({ items }) => <><div className="overflow-x-auto"><table className="table min-w-[640px]"><thead><tr><th scope="col">No.</th><th scope="col">When</th><th scope="col">Event</th><th scope="col">Client</th><th scope="col">Details</th></tr></thead><tbody>{items.map((e) => <tr key={e.seq}><td className="font-mono">{e.seq}</td><td className="whitespace-nowrap">{dateTime(e.at)}</td><td>{label(e.event.replace(/\./g, " "))}</td><td>{e.client_id && clients.name(e.client_id)}</td><td className="max-w-md break-words text-muted">{Object.entries(e.details).map(([k, v]) => `${label(k)}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`).join("; ")}</td></tr>)}</tbody></table></div>
      <div className="mt-3 flex gap-2">{before !== undefined && <Btn onClick={() => setBefore(undefined)}>Newest</Btn>}{items.length === 100 && <Btn onClick={() => setBefore(items[items.length - 1].seq)}>Older</Btn>}</div></>}</Load>
  </>);
}

const KINDS = [["clients", "Clients"], ["matters", "Matters"], ["meetings", "Meetings"], ["documents", "Documents"], ["tasks", "Tasks"], ["deadlines", "Deadlines"], ["commitments", "Commitments"], ["contacts", "Contacts"], ["participants", "People in matters"], ["allegations", "Allegations"], ["findings", "Findings"], ["evidence-links", "Evidence links"], ["evidence-gaps", "Evidence gaps"], ["questions", "Meeting questions"], ["advice", "Advice"], ["intake", "Messages"], ["drafts", "Email drafts"], ["notes", "Notes"], ["research", "Research"], ["policies", "Policies"], ["templates", "Templates"], ["legal-sources", "Legal sources"], ["time/entries", "Time entries"], ["captures", "Quick notes"], ["workflows", "Stages"], ["ai/models", "AI models"], ["retention-rules", "Retention rules"]] as const;
type Old = { id: string; version: number; archived_at: string; client_id?: string | null; [k: string]: unknown };

const named = (r: Old) => String(r.title ?? r.name ?? r.subject ?? r.question ?? r.text ?? r.description ?? r.quote ?? r.body ?? label(String(r.subtype ?? r.category ?? "Record"))).slice(0, 160);
// Settings and shared material are not case records. A matter is removed from its own page once it is closed.
const KEPT = new Set(["clients", "matters", "policies", "templates", "legal-sources", "workflows", "ai/models", "retention-rules"]);
const ERASABLE = new Set<string>(KINDS.map(([k]) => k).filter((k) => !KEPT.has(k)));

/** Archiving hides a record and keeps it. This page brings one back. */
export function Archived() {
  const [kind, setKind] = useState<string>("matters");
  const clients = useClients();
  const { canWrite, owner } = useSession();
  const q = useQuery<Old[], ApiError>({ queryKey: ["archived", kind], queryFn: async ({ signal }) => ((await (await raw("GET", `/${kind}`, { params: { archived: true, limit: 200 }, signal })).json()) as { items: Old[] }).items });
  return (<>
    <p className="mb-4 max-w-[72ch] text-muted">Archived records are hidden from lists and searches, but nothing is deleted until you approve its permanent removal.</p>
    <div className="mb-4 max-w-64"><Field def={{ name: "kind", label: "Show", options: KINDS, required: true }} value={kind} onChange={(v) => setKind(v as string)} /></div>
    <Load q={q} empty={<Empty>Nothing of this kind is archived.</Empty>}>{(rows) => <ul className="rows max-w-4xl">{rows.map((r) => <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-2"><span>{named(r)}<span className="block text-muted">{r.client_id && `${clients.name(r.client_id)}, `}archived {dateTime(r.archived_at)}</span></span><span className="flex flex-wrap gap-2">{canWrite && <Act run={() => raw("POST", `/${kind}/{id}/archive`, { params: { id: r.id, restore: true }, version: r.version })} done="Restored">Restore</Act>}{owner && ERASABLE.has(kind) && <EraseBtn kind={kind} id={r.id} name={named(r)} />}</span></li>)}</ul>}</Load>
  </>);
}
