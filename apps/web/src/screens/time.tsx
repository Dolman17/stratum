import { useState } from "react";
import { Link } from "react-router-dom";
import { download, patch, post, type Params, type S } from "@/lib/api";
import { useAct, useClients, useGet, useSession, useToast } from "@/lib/data";
import { date, duration, isoDay, label, time } from "@/lib/format";
import { Field, FormBtn, type FieldDef } from "@/ui/form";
import { Act, Btn, Empty, Load, Page, Section, Status } from "@/ui/kit";
import { CATEGORIES } from "./shell";

const fields: FieldDef[] = [
  { name: "starts_at", label: "Started", type: "datetime", required: true }, { name: "ends_at", label: "Ended", type: "datetime", required: true }, { name: "category", options: CATEGORIES, required: true }, { name: "description", required: true },
  { name: "chargeable", type: "check" }, { name: "overlap_reason", label: "Reason, if this overlaps other time" },
];
export const LogTime = ({ clientId, matterId, kind }: { clientId?: string; matterId?: string; kind?: "primary" }) => (
  <FormBtn kind={kind} text="Log time" title="Log time" action="Log time" done="Time logged" creating initial={{ client_id: clientId, category: "advice", chargeable: true }} fields={[...(clientId ? [] : [{ name: "client_id", label: "Client", type: "client" as const, required: true }]), ...(matterId ? [] : [{ name: "matter_id", label: "Matter", type: "matter" as const }]), ...fields]} save={(v) => post("/time/entries", undefined, { client_id: clientId, matter_id: matterId, ...v } as never)} />
);

export function TimeTable({ params, empty }: { params: Params; empty: string }) {
  const q = useGet("/time/entries", params);
  const clients = useClients();
  const { canWrite } = useSession();
  return <Load q={q} empty={<Empty>{empty}</Empty>}>{({ items }) => (
    <div className="overflow-x-auto"><table className="table min-w-[680px]"><thead><tr><th scope="col">Date</th><th scope="col">Work</th>{!params.matter_id && <th scope="col">Client</th>}<th scope="col">Charge</th><th scope="col" className="!text-right">Time</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead><tbody>{items.map((e) => (
      <tr key={e.id}><td className="whitespace-nowrap font-mono text-[13px]">{date(e.starts_at)}<span className="block text-muted">{time(e.starts_at)}–{time(e.ends_at)}</span></td><td>{e.description || label(e.category)}<span className="block text-muted">{label(e.category)}{e.overlap_reason && `, overlaps: ${e.overlap_reason}`}</span></td>{!params.matter_id && <td>{e.matter_id ? <Link to={`/matters/${e.matter_id}?tab=time`}>{clients.name(e.client_id)}</Link> : clients.name(e.client_id)}</td>}<td>{e.status !== "approved" ? <Status value={e.status} /> : e.chargeable ? "Chargeable" : "Not chargeable"}</td><td className="whitespace-nowrap text-right font-mono">{duration(e.seconds)}</td>
        <td>{canWrite && e.status === "approved" && <span className="flex justify-end"><FormBtn kind="quiet" text="Edit" aria-label={`Edit time: ${e.description}`} title="Edit time" action="Save time" done="Time saved" initial={e} fields={fields} save={(v) => patch("/time/entries/{id}", { id: e.id }, v, e.version)} /><Act kind="quiet" aria-label={`Remove time: ${e.description}`} run={() => post("/time/entries/{id}/archive", { id: e.id }, undefined, e.version)} done="Time removed">Remove</Act></span>}</td></tr>
    ))}</tbody></table></div>
  )}</Load>;
}

type Group = { name: string; chargeable: number; non_chargeable: number };
type Report = { total_seconds: number; chargeable_seconds: number; non_chargeable_seconds: number; by_client: Group[]; by_matter: Group[]; by_category: Group[]; by_date: Group[] };
export function Time() {
  const { canWrite } = useSession();
  const today = isoDay();
  const [p, set] = useState({ start: `${today.slice(0, 7)}-01`, end: today, client_id: "" });
  const [by, setBy] = useState<"by_client" | "by_matter" | "by_category" | "by_date">("by_client");
  const report = useGet("/time/report", p);
  const act = useAct();
  const toast = useToast();
  const waiting = useGet("/time/entries", { status: "suggested", limit: 100 });
  const save = (format: string) => act(() => download("/time/export", { ...p, format }, `time.${format}`), "Exported");
  return (
    <Page title="Time" actions={canWrite && <><Act run={async () => { const n = await post("/time/suggestions"); toast(n.length ? `${n.length} suggested ${n.length === 1 ? "entry" : "entries"} to check` : "No unrecorded meetings were found"); }}>Suggest from meetings</Act><LogTime kind="primary" /></>}>
      {!!waiting.data?.items.length && <Section title="Suggested, waiting for you"><p className="mb-2 text-muted">These count only after you approve them.</p><ul className="rows">{waiting.data.items.map((e: S["TimeEntryOut"]) => <li key={e.id} className="flex flex-wrap items-center justify-between gap-2 py-2"><span>{e.description}<span className="block text-muted">{date(e.starts_at)}, {time(e.starts_at)}–{time(e.ends_at)}, {duration(e.seconds)}</span></span><span className="flex gap-2"><FormBtn text="Approve" title="Approve time" action="Approve time" done="Time approved" fields={[{ name: "overlap_reason", label: "Reason, if this overlaps other time" }]} save={(v) => post("/time/entries/{id}/decide", { id: e.id }, { approve: true, overlap_reason: v.overlap_reason })} /><Act kind="quiet" run={() => post("/time/entries/{id}/decide", { id: e.id }, { approve: false })} done="Suggestion rejected">Reject</Act></span></li>)}</ul></Section>}
      <Section title="Summary" action={<><Btn onClick={() => save("csv")}>Export CSV</Btn><Btn onClick={() => save("xlsx")}>Export Excel</Btn></>}>
        <div className="mb-4 grid max-w-4xl gap-3 sm:grid-cols-4">
          <Field def={{ name: "start", label: "From", type: "date", required: true }} value={p.start} onChange={(v) => v && set({ ...p, start: v as string })} /><Field def={{ name: "end", label: "To", type: "date", required: true }} value={p.end} onChange={(v) => v && set({ ...p, end: v as string })} />
          <Field def={{ name: "client_id", label: "Client", type: "client", none: "Every client" }} value={p.client_id} onChange={(v) => set({ ...p, client_id: v as string })} /><Field def={{ name: "by", label: "Group by", required: true, options: [["by_client", "Client"], ["by_matter", "Matter"], ["by_category", "Kind of work"], ["by_date", "Date"]] }} value={by} onChange={(v) => setBy(v as typeof by)} />
        </div>
        <Load q={report}>{(x) => { const r = x as Report; return r.total_seconds === 0 ? <Empty>No approved time in this period.</Empty> : (
          <table className="table max-w-3xl"><thead><tr><th scope="col">{{ by_client: "Client", by_matter: "Matter", by_category: "Kind of work", by_date: "Date" }[by]}</th><th scope="col" className="!text-right">Chargeable</th><th scope="col" className="!text-right">Not chargeable</th><th scope="col" className="!text-right">Total</th></tr></thead>
            <tbody>{r[by].map((g) => <tr key={g.name}><td>{by === "by_date" ? date(g.name) : by === "by_category" ? label(g.name) : g.name}</td><td className="text-right font-mono">{duration(g.chargeable)}</td><td className="text-right font-mono">{duration(g.non_chargeable)}</td><td className="text-right font-mono">{duration(g.chargeable + g.non_chargeable)}</td></tr>)}
              <tr className="font-semibold"><th scope="row" className="!font-semibold !text-ink">All</th><td className="text-right font-mono">{duration(r.chargeable_seconds)}</td><td className="text-right font-mono">{duration(r.non_chargeable_seconds)}</td><td className="text-right font-mono">{duration(r.total_seconds)}</td></tr></tbody></table>
        ); }}</Load>
      </Section>
      <Section title="Entries"><TimeTable params={{ client_id: p.client_id, limit: 100 }} empty="No time is recorded yet. Start the timer at the top of the screen, or log time by hand." /></Section>
    </Page>
  );
}
