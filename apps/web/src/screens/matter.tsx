import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { patch, post, type S } from "@/lib/api";
import { useClients, useGet, useSession } from "@/lib/data";
import { clock, date, dateTime, label } from "@/lib/format";
import { FormBtn, type FieldDef } from "@/ui/form";
import { Act, Empty, Facts, Load, Section, Status, Tabs } from "@/ui/kit";
import { Panes } from "@/ui/panes";
import { Commitments, Deadlines, Due, SUBTYPES, Tasks } from "@/ui/records";
import { EraseBtn } from "@/ui/approval";
import { eventFields, newest, Spine } from "@/ui/source";
import { useState } from "react";
import { runAi, useAiDone } from "@/ui/ai";
import { AdviceTab } from "./advice";
import { Allegations, EvidenceTab, Findings } from "./evidence";
import { AssignmentTab } from "./assignment";
import { DocumentTable, NewDocument } from "./documents";
import { matterFields } from "./matters";
import { MeetingTable, NewMeeting } from "./meetings";
import { SettlementTab } from "./settlement";
import { SourceTable, UploadSource } from "./source";
import { TimeTable, LogTime } from "./time";
import { CaseFolders } from "./case-folders";
import { AskCase, CaseTranscripts, Register, Suggestions } from "./register";

type Tab = "advice" | "assignment" | "settlement" | "chronology" | "evidence" | "allegations" | "meetings" | "tasks" | "documents" | "findings" | "time";

export function Matter() {
  const { id } = useParams();
  const q = useGet("/matters/{id}", { id });
  if (!q.data) return <Load q={q}>{() => null}</Load>;
  return <Workspace key={id} m={q.data} />;
}

function Workspace({ m }: { m: S["MatterOut"] }) {
  const [params, setParams] = useSearchParams();
  const clients = useClients();
  const { canWrite } = useSession();
  const tabs: [Tab, string][] = [
    ...(m.type === "advisory" ? [["advice", "Advice"] as [Tab, string]] : []), ...(m.type === "assignment" ? [["assignment", "Assignment"] as [Tab, string]] : []), ...(m.subtype === "settlement" ? [["settlement", "Settlement"] as [Tab, string]] : []),
    ["chronology", "Chronology"], ["evidence", "Evidence"], ["allegations", "Allegations"], ["meetings", "Meetings"], ["tasks", "Tasks"], ["documents", "Documents"], ["findings", "Findings"], ["time", "Time"],
  ];
  const wanted = params.get("tab") as Tab | null;
  const tab = tabs.some(([t]) => t === wanted) ? wanted! : tabs[0][0];
  const open = canWrite && m.status !== "closed";
  return (
    <Panes contextName="Matter details" context={<Context m={m} open={open} />}>
      <div className="sticky top-0 z-10 bg-canvas">
        <div className="flex flex-wrap items-start justify-between gap-3 px-6 pb-2 pt-5 pr-44 min-[1240px]:pr-6">
          <div className="min-w-0"><h1>{m.title}</h1><p className="flex flex-wrap items-center gap-x-4 text-muted"><span className="font-mono text-[13px]">{m.reference}</span><Link to={`/clients/${m.client_id}`}>{clients.name(m.client_id)}</Link><span>{label(m.subtype)}</span>{m.status !== "open" && <Status value={m.status} />}</p></div>
        </div>
        <div className="mx-6 mb-1 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 border-l-[3px] border-accent bg-surface px-3 py-1.5">
          <p><span className="text-muted">Next action: </span>{m.next_action ?? "none set"} <Due at={m.next_action_due} /></p>
          {open && <FormBtn kind="quiet" text="Change" aria-label="Change next action" title="Next action" action="Save next action" done="Next action saved" initial={m} fields={[{ name: "next_action", label: "What happens next?", required: true }, { name: "next_action_due", label: "Due", type: "datetime" }]} save={(v) => patch("/matters/{id}", { id: m.id }, v, m.version)} />}
        </div>
        <Tabs name="Matter sections" tabs={tabs} value={tab} onChange={(t) => setParams({ tab: t }, { replace: true })} />
      </div>
      <div className="p-6" role="tabpanel" aria-label={tabs.find(([t]) => t === tab)![1]}>
        {tab === "advice" && <AdviceTab m={m} open={open} />}
        {tab === "assignment" && <AssignmentTab m={m} open={open} />}
        {tab === "settlement" && <SettlementTab m={m} open={open} />}
        {tab === "chronology" && <Chronology m={m} open={open} />}
        {tab === "evidence" && <EvidenceTab m={m} open={open} />}
        {tab === "allegations" && <Allegations m={m} open={open} />}
        {tab === "meetings" && <MatterMeetings m={m} open={open} />}
        {tab === "tasks" && <div className="grid gap-x-10 xl:grid-cols-2"><Section title="Tasks"><Tasks clientId={m.client_id!} matterId={m.id} /></Section><div><Section title="Deadlines"><Deadlines matterId={m.id} /></Section><Section title="Commitments"><Commitments clientId={m.client_id!} matterId={m.id} /></Section></div></div>}
        {tab === "documents" && <MatterDocuments m={m} open={open} />}
        {tab === "findings" && <Findings m={m} open={open} />}
        {tab === "time" && <MatterTime m={m} open={open} />}
      </div>
    </Panes>
  );
}

export type TabProps = { m: S["MatterOut"]; open: boolean };

function Chronology({ m, open }: TabProps) {
  const reading = useAiDone("The local model is reading the sources. See the AI workbench");
  const [history, setHistory] = useState(false);
  const [before, setBefore] = useState("");
  const q = useGet("/chronology", { matter_id: m.id, history: history || undefined, before: before ? `${before}T23:59:59Z` : undefined });
  const sources = useGet("/sources", { matter_id: m.id, client_id: m.client_id!, limit: 200 }).data?.items ?? [];
  return (
    <>
      <div className="mb-6 flex flex-wrap items-center gap-4">
        {open && <FormBtn kind="primary" text="Add entry" title="Add to the chronology" action="Add entry" done="Entry added" creating initial={{ precision: "day", event_type: "event" }} fields={eventFields(sources)} save={async ({ source_id, ...v }) => post("/chronology", undefined, { ...v, matter_id: m.id, locator: {}, source_version_id: source_id ? await newest(source_id) : undefined } as never)} />}
        <Act run={() => runAi({ client_id: m.client_id, matter_id: m.id, task: "chronology", mode: "investigator", instruction: "List every dated event in the sources.", use_search: true })} done={reading} disabled={!open || !sources.length}>Suggest entries from sources</Act>
        <label className="flex items-center gap-2"><input type="checkbox" className="accent-[var(--action)]" checked={history} onChange={(e) => setHistory(e.target.checked)} />Show replaced entries</label>
        <label className="flex items-center gap-2">Up to<input type="date" className="input !w-40" value={before} onChange={(e) => setBefore(e.target.value)} /></label>
      </div>
      <Load q={q} empty={<Empty>Nothing in the chronology yet. Add the first event, and cite the document that shows it.</Empty>}>{(items) => <Spine items={items} sources={sources} editable={open} />}</Load>
    </>
  );
}

type Quote = { id: string; relation: string; quote: string; start_ms?: number | null };
function MatterMeetings({ m, open }: TabProps) {
  const matrix = useGet("/matters/{id}/meeting-matrix", { id: m.id });
  const x = matrix.data as { meetings: { id: string; title: string; starts_at: string }[]; rows: { allegation: { id: string; number: number; text: string }; cells: Record<string, Quote[]> }[] } | undefined;
  return (
    <>
      <Section title="Meetings" action={open && <NewMeeting clientId={m.client_id!} matterId={m.id} />}><MeetingTable params={{ matter_id: m.id, limit: 100 }} empty="No meetings are linked to this matter yet." /></Section>
      {x && x.rows.length > 0 && x.meetings.length > 0 && (
        <Section title="What people said, by meeting">
          <div className="overflow-x-auto"><table className="table"><thead><tr><th scope="col">Allegation</th>{x.meetings.map((y) => <th scope="col" key={y.id}><Link to={`/meetings/${y.id}`}>{y.title}</Link><span className="block font-normal">{date(y.starts_at)}</span></th>)}</tr></thead>
            <tbody>{x.rows.map((r) => <tr key={r.allegation.id}><th scope="row" className="!font-normal !text-ink">{r.allegation.number}. {r.allegation.text}</th>{x.meetings.map((y) => <td key={y.id}><Covered cell={r.cells[y.id]} /></td>)}</tr>)}</tbody></table></div>
        </Section>
      )}
    </>
  );
}
function Covered({ cell }: { cell?: Quote[] }) {
  if (!cell?.length) return <span className="text-muted">Nothing linked</span>;
  return <ul className="space-y-2">{cell.map((q) => <li key={q.id}><Status value={q.relation === "contradicts" ? "conflicting" : "found"}>{label(q.relation)}</Status><span className="block">“{q.quote}”{q.start_ms !== null && q.start_ms !== undefined && <span className="font-mono text-xs text-muted"> {clock(q.start_ms)}</span>}</span></li>)}</ul>;
}

function MatterDocuments({ m, open }: TabProps) {
  return (
    <>
      <CaseFolders clientId={m.client_id!} matterId={m.id} open={open} />
      <Register matterId={m.id} open={open} />
      <Suggestions matterId={m.id} open={open} />
      <AskCase matterId={m.id} open={open} />
      <CaseTranscripts matterId={m.id} open={open} />
      <Section title="Documents you are writing" action={open && <NewDocument clientId={m.client_id!} matterId={m.id} />}><DocumentTable params={{ matter_id: m.id, limit: 100 }} empty="No documents yet. Start one from an approved template." /></Section>
      <Section title="Sources" action={open && <UploadSource clientId={m.client_id!} matterId={m.id} />}><SourceTable params={{ matter_id: m.id, client_id: m.client_id!, limit: 200 }} empty="No sources yet. Upload the original files. They are never changed." /></Section>
    </>
  );
}
const MatterTime = ({ m, open }: TabProps) => <Section title="Time on this matter" action={open && <LogTime clientId={m.client_id!} matterId={m.id} />}><TimeTable params={{ matter_id: m.id, limit: 100 }} empty="No time is recorded on this matter." /></Section>;

const personFields: FieldDef[] = [
  { name: "name", required: true }, { name: "role", options: ["subject", "complainant", "witness", "manager", "investigator", "hearing_chair", "appeal_chair", "companion", "note_taker", "adviser", "other"], required: true },
  { name: "pseudonym", label: "Name to use in reports", hint: "For example Witness A." }, { name: "adjustments", label: "Adjustments they need", type: "textarea", rows: 2 }, { name: "notes", type: "textarea", rows: 2 },
];

function Context({ m, open }: TabProps) {
  const { canWrite, owner } = useSession();
  const people = useGet("/participants", { matter_id: m.id, limit: 100 });
  const stages = useGet("/matters/{id}/stages", { id: m.id });
  const navigate = useNavigate();
  const small = (t: string) => <span className="text-sm">{t}</span>;
  return (
    <div className="px-4 pb-6 pt-2">
      <Section title={small("Stage")}>
        <Load q={stages}>{(s) => {
          const at = s.stages.indexOf(s.current);
          return (
            <>
              <ol className="mb-3">{s.stages.map((x, i) => <li key={x} aria-current={i === at ? "step" : undefined} className={`border-l-2 py-1 pl-3 ${i === at ? "border-accent font-medium" : i < at ? "border-[var(--jade)] text-muted" : "border-line text-muted"}`}>{label(x)}{i < at && <span className="sr-only"> (passed)</span>}{i === at && <span className="font-normal text-muted"> now</span>}</li>)}</ol>
              {open && <div className="flex flex-wrap gap-2">
                {s.stages[at + 1] && <Act run={() => post("/matters/{id}/stage", { id: m.id }, { stage: s.stages[at + 1] }, m.version)} done={`Moved to ${label(s.stages[at + 1]).toLowerCase()}`}>Move to {label(s.stages[at + 1]).toLowerCase()}</Act>}
                <FormBtn kind="quiet" text="Other stage" title="Move to another stage" action="Move stage" done="Stage changed" fields={[{ name: "stage", options: s.stages.filter((x) => x !== s.current), required: true }, { name: "reason", required: true, label: "Why?" }]} save={(v) => post("/matters/{id}/stage", { id: m.id }, v as never, m.version)} />
              </div>}
              {s.history.length > 0 && <details className="mt-3"><summary className="cursor-pointer text-accent">Stage history</summary><ul className="mt-2 space-y-2">{s.history.map((h) => <li key={h.id}><span className="text-muted">{dateTime(h.created_at)}: </span>{label(h.change)} {h.from_value && `from ${label(h.from_value).toLowerCase()} `}{h.to_value && `to ${label(h.to_value).toLowerCase()}`}{h.reason && <span className="block text-muted">{h.reason}</span>}</li>)}</ul></details>}
            </>
          );
        }}</Load>
      </Section>
      <Section title={small("People")} action={open && <FormBtn kind="quiet" text="Add person" title="Add a person" action="Add person" done="Person added" creating initial={{ role: "witness" }} fields={personFields} save={(v) => post("/participants", undefined, { ...v, matter_id: m.id } as never)} />}>
        <Load q={people} empty={<p className="text-muted">Nobody is recorded yet.</p>}>{({ items }) => <ul className="rows">{items.map((p) => <li key={p.id} className="flex items-start justify-between gap-2 py-1.5"><span>{p.name}<span className="block text-muted">{label(p.role)}{p.pseudonym && `, shown as ${p.pseudonym}`}</span>{p.adjustments && <span className="block text-warn">Adjustments: {p.adjustments}</span>}</span>{open && <FormBtn archive={["/participants", p.id, p.version]} kind="quiet" text="Edit" aria-label={`Edit ${p.name}`} title="Edit person" action="Save person" done="Person saved" initial={p} fields={personFields} save={(v) => patch("/participants/{id}", { id: p.id }, v, p.version)} />}</li>)}</ul>}</Load>
      </Section>
      <Section title={small("About")}>
        <Facts rows={[["Summary", m.summary], ["Jurisdiction", label(m.jurisdiction)], ["Opened", date(m.opened_at)], !!m.closed_at && ["Closed", date(m.closed_at)], !!m.converted_from && ["Converted from", label(m.converted_from)], ["Handover", m.handover_notes]]} />
        {canWrite && (
          <div className="mt-4 flex flex-wrap gap-2">
            {open ? (<>
              <FormBtn archive={["/matters", m.id, m.version]} text="Edit" title="Edit matter" action="Save matter" done="Matter saved" initial={m} fields={[...matterFields(m.type).filter((f) => !["client_id", "subtype", "next_action", "next_action_due"].includes(f.name)), { name: "status", options: ["open", "on_hold"], required: true }]} save={(v) => patch("/matters/{id}", { id: m.id }, v, m.version)} />
              {m.type === "advisory" && <FormBtn text="Convert to case" title="Convert to an ER case" action="Convert to case" done="Converted to a case" intro="The advice, chronology, documents and time stay with the matter." fields={[{ name: "subtype", label: "Kind of case", options: SUBTYPES.er_case, required: true }, { name: "reason", label: "Why?" }]} save={(v) => post("/matters/{id}/convert", { id: m.id }, v as never, m.version)} />}
              <FormBtn text="Hand over" title="Hand over this matter" action="Hand over" done="Handover recorded" initial={{ notes: m.handover_notes }} fields={[{ name: "notes", label: "What the next person needs to know", type: "textarea", required: true, rows: 6 }]} save={(v) => post("/matters/{id}/handover", { id: m.id }, { notes: v.notes, owner_id: m.owner_id } as never, m.version)} />
              <FormBtn text="Close" title="Close this matter" action="Close matter" done="Matter closed" fields={[{ name: "reason", label: "Outcome or reason", type: "textarea", required: true }, { name: "acknowledge_open", label: "Close it even if tasks or deadlines are still open", type: "check" }]} save={(v) => post("/matters/{id}/close", { id: m.id }, v as never, m.version)} />
            </>) : m.status === "closed" && <FormBtn text="Reopen" title="Reopen this matter" action="Reopen matter" done="Matter reopened" fields={[{ name: "reason", required: true, type: "textarea" }]} save={(v) => post("/matters/{id}/reopen", { id: m.id }, v as never, m.version)} />}
            <Link className="btn" to={`/ai?matter=${m.id}&client=${m.client_id}`}>Ask AI</Link>
          </div>
        )}
        {owner && <Hold m={m} />}
        {owner && m.status === "closed" && <div className="mt-3"><EraseBtn kind="matters" id={m.id} name={m.title} onDone={() => navigate(m.type === "advisory" ? "/advisory" : m.type === "assignment" ? "/assignments" : "/cases")} /></div>}
      </Section>
    </div>
  );
}

function Hold({ m }: { m: S["MatterOut"] }) {
  const q = useGet("/legal-holds", { matter_id: m.id, limit: 20 });
  const active = q.data?.items.find((h) => !h.released_at);
  if (!active) return <div className="mt-3"><FormBtn kind="quiet" text="Place legal hold" title="Place a legal hold" action="Place hold" done="Legal hold placed" intro="Nothing in this matter can be purged while a hold is in place." creating fields={[{ name: "reason", required: true, type: "textarea" }]} save={(v) => post("/legal-holds", undefined, { ...v, client_id: m.client_id, matter_id: m.id } as never)} /></div>;
  return <div className="mt-3"><Status value="on_hold">Legal hold since {date(active.created_at)}</Status><p className="text-muted">{active.reason}</p><FormBtn kind="quiet" text="Release hold" title="Release the legal hold" action="Release hold" done="Legal hold released" fields={[{ name: "reason", required: true, type: "textarea" }]} save={(v) => post("/legal-holds/{id}/release", { id: active.id }, v as never)} /></div>;
}
