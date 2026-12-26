import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { post, type S } from "@/lib/api";
import { useClients, useGet, useSession } from "@/lib/data";
import { date, label } from "@/lib/format";
import { Field, FormBtn, type FieldDef } from "@/ui/form";
import { Empty, Load, Page, Status } from "@/ui/kit";
import { Due, JURISDICTIONS, SUBTYPES, type MatterType } from "@/ui/records";

export const ASSIGNMENT_ROLES = ["investigator", "hearing_chair", "appeal_chair", "mediator"] as const;
export const matterFields = (type: MatterType): FieldDef[] => [
  { name: "client_id", label: "Client", type: "client", required: true }, { name: "title", required: true }, { name: "subtype", label: "Subject area", options: SUBTYPES[type], required: true },
  ...(type === "assignment" ? [{ name: "role", label: "Your role", options: ASSIGNMENT_ROLES, required: true }] : []),
  { name: "jurisdiction", options: JURISDICTIONS, required: true }, { name: "summary", type: "textarea", rows: 3 }, { name: "next_action", label: "Next action" }, { name: "next_action_due", label: "Next action due", type: "datetime" },
];
export const NewMatter = ({ type, clientId, kind }: { type: MatterType; clientId?: string; kind?: "primary" }) => {
  const go = useNavigate();
  const names = { advisory: "advice query", er_case: "case", assignment: "assignment", retained: "retained work" };
  return <FormBtn kind={kind} text={`New ${names[type]}`} title={`New ${names[type]}`} action={`Create ${names[type]}`} creating initial={{ client_id: clientId, subtype: SUBTYPES[type][0], jurisdiction: "england_wales" }} fields={matterFields(type)} save={async (v) => { const m = await post("/matters", undefined, { ...v, type } as never); go(`/matters/${m.id}`); }} />;
};
const SCREENS = {
  "/advisory": { title: "Advisory", type: "advisory", empty: "No advice queries yet. Record a client's question to research it, draft an answer and keep the approved advice." },
  "/cases": { title: "ER cases", type: "er_case", empty: "No ER cases yet. Open one to build its chronology, evidence and findings." },
  "/assignments": { title: "Assignments", type: "assignment", empty: "No assignments yet. Use one when you are appointed to investigate, chair or mediate. The conflict check comes first." },
} as const;

export function Matters() {
  const at = SCREENS[useLocation().pathname as keyof typeof SCREENS] ?? SCREENS["/cases"];
  const { canWrite } = useSession();
  const clients = useClients();
  const [f, set] = useState<{ q: string; client_id: string; status: string; subtype: string }>({ q: "", client_id: "", status: "open", subtype: "" });
  const [cursors, setCursors] = useState<string[]>([]);
  const q = useGet("/matters", { type: at.type, ...f, limit: 50, cursor: cursors.at(-1) });
  const change = (k: string) => (v: unknown) => { set((x) => ({ ...x, [k]: v })); setCursors([]); };
  return (
    <Page title={at.title} actions={canWrite && <NewMatter type={at.type} kind="primary" />}>
      <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field def={{ name: "q", label: "Search titles and references", required: true }} value={f.q} onChange={change("q")} />
        <div><label className="mb-1 block font-medium" htmlFor="f-client">Client</label><select id="f-client" className="input" value={f.client_id} onChange={(e) => change("client_id")(e.target.value)}><option value="">Every client</option>{clients.items.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></div>
        <div><label className="mb-1 block font-medium" htmlFor="f-sub">Subject area</label><select id="f-sub" className="input" value={f.subtype} onChange={(e) => change("subtype")(e.target.value)}><option value="">Every subject</option>{SUBTYPES[at.type].map((s) => <option key={s} value={s}>{label(s)}</option>)}</select></div>
        <div><label className="mb-1 block font-medium" htmlFor="f-status">Status</label><select id="f-status" className="input" value={f.status} onChange={(e) => change("status")(e.target.value)}><option value="">Every status</option>{["open", "on_hold", "closed"].map((s) => <option key={s} value={s}>{label(s)}</option>)}</select></div>
      </div>
      <Load q={q} empty={<Empty>{f.q || f.client_id || f.subtype || f.status === "closed" ? "Nothing matches these filters." : at.empty}</Empty>}>
        {(page) => (<><MatterTable items={page.items} name={clients.name} /><div className="mt-4 flex gap-2">{cursors.length > 0 && <button className="btn" onClick={() => setCursors((c) => c.slice(0, -1))}>Previous</button>}{page.next_cursor && <button className="btn" onClick={() => setCursors((c) => [...c, page.next_cursor!])}>Next</button>}</div></>)}
      </Load>
    </Page>
  );
}

export const MatterTable = ({ items, name }: { items: S["MatterOut"][]; name?: (id?: string | null) => string }) => (
  <div className="overflow-x-auto"><table className="table min-w-[720px]">
    <thead><tr><th scope="col">Reference</th><th scope="col">Matter</th>{name && <th scope="col">Client</th>}<th scope="col">Stage</th><th scope="col">Next action</th><th scope="col">Opened</th></tr></thead>
    <tbody>{items.map((m) => (
      <tr key={m.id}><td className="whitespace-nowrap font-mono text-[13px]">{m.reference}</td><td><Link to={`/matters/${m.id}`} className="font-medium">{m.title}</Link><span className="block text-muted">{label(m.subtype)}{m.role && `, ${label(m.role).toLowerCase()}`}</span></td>{name && <td>{name(m.client_id)}</td>}
        <td>{m.status === "open" ? label(m.stage) : <Status value={m.status} />}</td><td>{m.next_action ?? <span className="text-warn">None set</span>}{m.next_action_due && <span className="block"><Due at={m.next_action_due} /></span>}</td><td className="whitespace-nowrap text-muted">{date(m.opened_at)}</td></tr>
    ))}</tbody>
  </table></div>
);
