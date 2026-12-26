import { useState } from "react";
import { Link, NavLink, useNavigate, useParams } from "react-router-dom";
import { patch, post, type S } from "@/lib/api";
import { useGet, useSession } from "@/lib/data";
import { addDays, date, dateTime, isoDay, label } from "@/lib/format";
import { FormBtn, type FieldDef } from "@/ui/form";
import { Act, Empty, Facts, Load, PageHead, Section, Status, Tabs } from "@/ui/kit";
import { Panes } from "@/ui/panes";
import { Commitments, JURISDICTIONS, Tasks } from "@/ui/records";
import { newest } from "@/ui/source";
import { DocumentTable, NewDocument } from "./documents";
import { MatterTable, NewMatter } from "./matters";
import { MeetingTable, NewMeeting } from "./meetings";
import { ReportBody } from "./my-day";
import { SourceTable, UploadSource } from "./source";

const fields: FieldDef[] = [
  { name: "name", required: true }, { name: "status", options: ["prospect", "active", "historical"], required: true }, { name: "jurisdiction", options: JURISDICTIONS, required: true }, { name: "sector" }, { name: "email_domains", label: "Email domains", type: "tags", hint: "Used to suggest which client a message belongs to. For example thornbury.example" },
  { name: "commercial_scope", label: "What you are engaged to do", type: "textarea", rows: 2 }, { name: "structure", label: "How the organisation is set up", type: "textarea", rows: 2 }, { name: "communication_preferences", label: "How they like to be contacted", type: "textarea", rows: 2 }, { name: "recurring_meetings", label: "Regular meetings" }, { name: "notes", type: "textarea" },
  { name: "synthetic", label: "This is a made-up client for testing", type: "check", hint: "Leave this on until governance sign-off is recorded in Settings. Real client data is locked until then." },
];

export function Clients() {
  const { id } = useParams();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const { canWrite } = useSession();
  const go = useNavigate();
  const list = useGet("/clients", { q, status, limit: 200 });
  const c = useGet("/clients/{id}", { id }, { enabled: !!id });
  return (
    <Panes open={!!id} context={id && c.data ? <Briefing c={c.data} /> : undefined} contextName="Briefing" list={
      <>
        <PageHead title="Clients" minor={!!id} actions={canWrite && <FormBtn text="New client" title="New client" action="Create client" creating initial={{ status: "active", jurisdiction: "england_wales", synthetic: true }} fields={fields} save={async (v) => { const n = await post("/clients", undefined, v as never); go(`/clients/${n.id}`); }} />} />
        <div className="grid gap-3 border-b border-line px-4 pb-4"><input className="input" type="search" aria-label="Search clients" placeholder="Search names and sectors" value={q} onChange={(e) => setQ(e.target.value)} />
          <select className="input" aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}><option value="">Every status</option>{["prospect", "active", "historical"].map((s) => <option key={s} value={s}>{label(s)}</option>)}</select></div>
        <Load q={list} empty={<Empty>{q || status ? "No clients match." : "No clients yet. Create the first one to start work."}</Empty>}>{({ items }) => <nav aria-label="Clients">{items.map((x) => <NavLink key={x.id} to={`/clients/${x.id}`} className="list-item"><span className="font-medium">{x.name}</span><span className="block text-muted">{[x.sector, label(x.status)].filter(Boolean).join(", ")}</span></NavLink>)}</nav>}</Load>
      </>
    }>
      {!id ? <Empty>Choose a client to see their work, people, policies and commitments.</Empty> : <Load q={c}>{(x) => <Client key={x.id} c={x} />}</Load>}
    </Panes>
  );
}

type Tab = "work" | "people" | "policies" | "documents" | "tasks" | "reports";
function Client({ c }: { c: S["ClientOut"] }) {
  const [tab, setTab] = useState<Tab>("work");
  const { canWrite, owner } = useSession();
  return (
    <>
      <div className="px-6 pt-4 min-[900px]:hidden"><Link to="/clients">Back to all clients</Link></div>
      <PageHead title={c.name} sub={<span className="flex flex-wrap gap-x-4"><span>{label(c.status)}</span>{c.sector && <span>{c.sector}</span>}<span>{label(c.jurisdiction)}</span>{c.synthetic && <span>Test data</span>}</span>} />
      {canWrite && <div className="px-6 pb-3"><FormBtn archive={["/clients", c.id, c.version]} text="Edit client" title="Edit client" action="Save client" done="Client saved" initial={c} fields={fields} save={(v) => patch("/clients/{id}", { id: c.id }, v, c.version)} /></div>}
      <Tabs name="Client sections" value={tab} onChange={setTab} tabs={[["work", "Work"], ["people", "People"], ["policies", "Policies"], ["documents", "Documents"], ["tasks", "Tasks and commitments"], ["reports", "Reports"]]} />
      <div className="p-6" role="tabpanel" aria-label={label(tab)}>
        {tab === "work" && <Work c={c} />}
        {tab === "people" && <People c={c} />}
        {tab === "policies" && <Policies c={c} />}
        {tab === "documents" && <><Section title="Documents" action={canWrite && <NewDocument clientId={c.id} />}><DocumentTable params={{ client_id: c.id, limit: 100 }} empty="No documents yet." /></Section><Section title="Sources" action={canWrite && <UploadSource clientId={c.id} />}><SourceTable params={{ client_id: c.id, limit: 100 }} empty="No sources yet." /></Section>{owner && <Folders c={c} />}</>}
        {tab === "tasks" && <div className="grid gap-x-10 xl:grid-cols-2"><Section title="Tasks"><Tasks clientId={c.id} /></Section><Section title="Commitments"><Commitments clientId={c.id} /></Section></div>}
        {tab === "reports" && <Reports c={c} />}
      </div>
    </>
  );
}
type P = { c: S["ClientOut"] };

function Work({ c }: P) {
  const { canWrite } = useSession();
  const q = useGet("/matters", { client_id: c.id, limit: 200 });
  return (
    <>
      <Section title="Matters" action={canWrite && <><NewMatter type="advisory" clientId={c.id} /><NewMatter type="er_case" clientId={c.id} /><NewMatter type="assignment" clientId={c.id} /><NewMatter type="retained" clientId={c.id} /></>}><Load q={q} empty={<Empty>No matters yet. Start with an advice query or a case.</Empty>}>{({ items }) => <MatterTable items={[...items].sort((a, b) => Number(a.status === "closed") - Number(b.status === "closed"))} />}</Load></Section>
      <Section title="Meetings" action={canWrite && <NewMeeting clientId={c.id} />}><MeetingTable params={{ client_id: c.id, limit: 50 }} empty="No meetings yet." /></Section>
    </>
  );
}

const contactFields: FieldDef[] = [{ name: "name", required: true }, { name: "role_title", label: "Job title" }, { name: "email", type: "email" }, { name: "phone" }, { name: "is_primary", label: "Main contact", type: "check" }, { name: "notes", type: "textarea", rows: 2 }];
function People({ c }: P) {
  const { canWrite } = useSession();
  const q = useGet("/contacts", { client_id: c.id, limit: 200 });
  const rel = useGet("/relationships", { client_id: c.id, limit: 200 });
  const people = q.data?.items ?? [];
  const name = (id: string) => people.find((p) => p.id === id)?.name ?? "Former contact";
  const choices = people.map((p) => [p.id, p.name] as const);
  return (
    <>
      <Section title="Contacts" action={canWrite && <FormBtn text="Add contact" title="Add a contact" action="Add contact" done="Contact added" creating fields={contactFields} save={(v) => post("/contacts", undefined, { ...v, client_id: c.id } as never)} />}>
        <Load q={q} empty={<Empty>No contacts yet. Their email addresses let Stratum match incoming messages.</Empty>}>{({ items }) => <ul className="rows">{items.map((p) => <li key={p.id} className="flex flex-wrap items-start justify-between gap-2 py-2.5"><div><p className="font-medium">{p.name}{p.is_primary && <span className="font-normal text-muted"> (main contact)</span>}</p><p className="text-muted">{[p.role_title, p.email, p.phone].filter(Boolean).join(", ")}</p>{p.notes && <p>{p.notes}</p>}</div>{canWrite && <span className="flex"><FormBtn kind="quiet" text="Edit" aria-label={`Edit ${p.name}`} title="Edit contact" action="Save contact" done="Contact saved" initial={p} fields={contactFields} save={(v) => patch("/contacts/{id}", { id: p.id }, v, p.version)} /><Act kind="quiet" aria-label={`Archive ${p.name}`} run={() => post("/contacts/{id}/archive", { id: p.id }, undefined, p.version)} done="Contact archived">Archive</Act></span>}</li>)}</ul>}</Load>
      </Section>
      {people.length > 1 && <Section title="Who works with whom" action={canWrite && <FormBtn text="Add relationship" title="Add a relationship" action="Add relationship" done="Relationship added" creating initial={{ kind: "reports_to" }} fields={[{ name: "contact_id", label: "Person", options: choices, required: true }, { name: "kind", label: "Relationship", options: ["reports_to", "deputises_for", "advises", "other"], required: true }, { name: "related_contact_id", label: "To", options: choices, required: true }, { name: "notes" }]} save={(v) => post("/relationships", undefined, { ...v, client_id: c.id } as never)} />}>
        <Load q={rel} empty={<p className="text-muted">None recorded.</p>}>{({ items }) => <ul className="rows">{items.map((r) => <li key={r.id} className="flex items-center justify-between gap-2 py-1.5"><span>{name(r.contact_id)} {label(r.kind).toLowerCase()} {name(r.related_contact_id)}{r.notes && <span className="text-muted">, {r.notes}</span>}</span>{canWrite && <Act kind="quiet" run={() => post("/relationships/{id}/archive", { id: r.id }, undefined, r.version)} done="Relationship removed">Remove</Act>}</li>)}</ul>}</Load>
      </Section>}
    </>
  );
}

function Policies({ c }: P) {
  const { canWrite } = useSession();
  const q = useGet("/policies", { client_id: c.id, limit: 100 });
  return (
    <Section title="Policies" action={canWrite && <><UploadSource clientId={c.id} kind="policy" text="Upload policy file" /><FormBtn text="Add policy" title="Add a policy" action="Add policy" done="Policy added. Now add its first version" creating initial={{ kind: "policy" }} fields={[{ name: "title", required: true }]} save={(v) => post("/policies", undefined, { ...v, client_id: c.id } as never)} /></>}>
      <Load q={q} empty={<Empty>No policies yet. Upload the file, then add the policy with the date it took effect. Advice uses the version in force on the day.</Empty>}>{({ items }) => <div>{items.map((p) => <Policy key={p.id} p={p} c={c} />)}</div>}</Load>
    </Section>
  );
}
function Policy({ p, c }: P & { p: S["ClientPolicyOut"] }) {
  const { canWrite, owner } = useSession();
  const q = useGet("/policy-versions", { policy_id: p.id, limit: 50 });
  const files = useGet("/sources", { client_id: c.id, limit: 200 }).data?.items ?? [];
  return (
    <div className="mb-6"><div className="flex items-center justify-between gap-2"><h3>{p.title}</h3>{canWrite && <span className="ml-auto"><FormBtn kind="quiet" text="Edit" aria-label={`Edit ${p.title}`} title="Edit policy" action="Save policy" done="Policy saved" archive={["/policies", p.id, p.version]} initial={p} fields={[{ name: "title", required: true }]} save={(v) => patch("/policies/{id}", { id: p.id }, v, p.version)} /></span>}{canWrite && <FormBtn kind="quiet" text="Add version" title={`New version of ${p.title}`} action="Add version" done="Version added" creating initial={{ effective_from: isoDay() }} fields={[{ name: "source", label: "Policy file", options: files.map((f) => [f.id, f.title] as const), required: true }, { name: "effective_from", label: "In force from", type: "date", required: true }, { name: "effective_to", label: "In force until", type: "date" }]} save={async ({ source, ...v }) => post("/policy-versions", undefined, { ...v, policy_id: p.id, client_id: c.id, source_version_id: await newest(source) } as never)} />}</div>
      <Load q={q} empty={<p className="text-muted">No versions yet.</p>}>{({ items }) => <ul className="rows">{items.map((v) => <li key={v.id} className="flex flex-wrap items-center justify-between gap-2 py-2"><span>Version {v.number}<span className="text-muted">, in force from {date(v.effective_from)}{v.effective_to && ` to ${date(v.effective_to)}`}</span></span><span className="flex items-center gap-3"><Status value={v.approved_at ? "approved" : "pending"}>{v.approved_at ? "Approved" : "Not approved"}</Status>{owner && !v.approved_at && <Act run={() => post("/policy-versions/{id}/approve", { id: v.id }, undefined, v.version)} done="Policy version approved">Approve</Act>}</span></li>)}</ul>}</Load></div>
  );
}

function Folders({ c }: P) {
  const q = useGet("/folder-roots", { client_id: c.id, limit: 20 });
  const f: FieldDef[] = [{ name: "path", label: "Dropbox folder", required: true, placeholder: "/Clients/Thornbury" }, { name: "writeback_allowed", label: "Allow approved documents to be saved here", type: "check" }];
  return <Section title="Dropbox folders" action={<FormBtn text="Add folder" title="Add a Dropbox folder" action="Add folder" done="Folder added" creating intro="Stratum reads only the folders listed here, and files everything in them under this client." fields={f} save={(v) => post("/folder-roots", undefined, { ...v, client_id: c.id } as never)} />}>
    <Load q={q} empty={<p className="text-muted">No folder is linked, so nothing is read from Dropbox for this client.</p>}>{({ items }) => <ul className="rows">{items.map((r) => <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-2"><span><span className="font-mono text-[13px]">{r.path}</span><span className="block text-muted">{r.writeback_allowed ? "Approved documents can be saved here" : "Read only"}</span></span><span className="flex"><FormBtn kind="quiet" text="Edit" title="Edit folder" action="Save folder" initial={r} fields={f} save={(v) => patch("/folder-roots/{id}", { id: r.id }, v, r.version)} /><Act kind="quiet" run={() => post("/folder-roots/{id}/archive", { id: r.id }, undefined, r.version)} done="Folder unlinked">Unlink</Act></span></li>)}</ul>}</Load>
  </Section>;
}

function Reports({ c }: P) {
  const { canWrite } = useSession();
  const q = useGet("/clients/{id}/reports", { id: c.id });
  const end = isoDay();
  return <Section title="Activity reports" action={canWrite && <FormBtn text="Create report" title="Activity report" action="Create report" done="Report created" initial={{ period_start: addDays(end, -30), period_end: end }} fields={[{ name: "period_start", label: "From", type: "date", required: true }, { name: "period_end", label: "To", type: "date", required: true }]} save={(v) => post("/clients/{id}/activity-report", { id: c.id }, v as never)} />}>
    <Load q={q} empty={<Empty>No reports yet. An activity report lists the matters, meetings, advice and time in a period.</Empty>}>{(rows) => <div className="flex flex-col gap-3">{rows.map((r) => <details key={r.id} className="panel p-4"><summary className="cursor-pointer font-medium">{label(r.kind)}, {date(r.period_start)}{r.period_end !== r.period_start && ` to ${date(r.period_end)}`}</summary><div className="mt-3"><ReportBody content={r.content} /></div></details>)}</div>}</Load>
  </Section>;
}

function Briefing({ c }: P) {
  const { canWrite } = useSession();
  const q = useGet("/clients/{id}/reports", { id: c.id });
  const last = q.data?.find((r) => r.kind === "client_briefing");
  return (
    <div className="px-4 pb-6 pt-2">
      <Facts rows={[["Engaged for", c.commercial_scope], ["Contact", c.communication_preferences], ["Regular meetings", c.recurring_meetings], ["Structure", c.structure], ["Domains", c.email_domains.join(", ")], ["Notes", c.notes]]} />
      {canWrite && <Act className="my-4" run={() => post("/clients/{id}/briefing", { id: c.id })} done="Briefing ready">{last ? "Update briefing" : "Create briefing"}</Act>}
      {last && <><p className="mb-3 text-muted">Prepared {dateTime(last.created_at)} from records on file.</p><ReportBody content={Object.fromEntries(Object.entries(last.content).filter(([k]) => k !== "client"))} /></>}
    </div>
  );
}
