import { Link } from "react-router-dom";
import { patch, post, type S } from "@/lib/api";
import { useAct, useGet, useSession } from "@/lib/data";
import { date, dateTime, isoDay, label } from "@/lib/format";
import { FormBtn, type FieldDef } from "./form";
import { Act, Empty, Load, Status } from "./kit";

export const JURISDICTIONS = ["england_wales", "scotland", "northern_ireland"] as const;
export const SUBTYPES = { advisory: ["general", "flexible_working", "tupe", "tribunal_support", "retained"], er_case: ["disciplinary", "grievance", "absence", "capability", "probation", "flexible_working", "redundancy", "tupe", "settlement", "mediation", "tribunal_support"], assignment: ["investigation", "hearing", "appeal", "mediation"], retained: ["retained"] } as const;
export type MatterType = keyof typeof SUBTYPES;

export const taskFields: FieldDef[] = [
  { name: "title", label: "What needs doing", required: true }, { name: "due_at", label: "Due", type: "datetime" }, { name: "priority", options: ["low", "normal", "high", "urgent"], required: true },
  { name: "state", options: ["open", "waiting", "done", "cancelled"], required: true }, { name: "waiting_for", label: "Waiting for", when: (v) => v.state === "waiting", required: true }, { name: "reminder_at", label: "Remind me", type: "datetime" }, { name: "details", type: "textarea" },
];
const late = (at?: string | null) => !!at && new Date(at) < new Date();
export const Due = ({ at }: { at?: string | null }) => (at ? <span className={late(at) ? "text-bad" : "text-muted"}>{late(at) ? "Overdue since " : isoDay(at) === isoDay() ? "Due today " : "Due "}{dateTime(at)}</span> : null);

export function Tasks({ clientId, matterId }: { clientId: string; matterId?: string }) {
  const { canWrite } = useSession();
  const scope = { client_id: clientId, matter_id: matterId, limit: 200 };
  const tasks = useGet("/tasks", scope);
  const act = useAct();
  const setState = (t: S["TaskOut"], state: "done" | "open") => act(() => patch("/tasks/{id}", { id: t.id }, { state }, t.version), state === "done" ? "Task done" : "Task reopened");
  return (
    <>
      {canWrite && <FormBtn text="Add task" title="Add a task" action="Add task" done="Task added" creating initial={{ priority: "normal", state: "open" }} fields={taskFields} save={(v) => post("/tasks", undefined, { ...v, client_id: clientId, matter_id: matterId } as never)} />}
      <Load q={tasks} empty={<Empty>No tasks yet. Add the next thing that needs doing.</Empty>}>
        {({ items }) => (
          <ul className="rows mt-2">
            {[...items].sort((a, b) => Number(a.state === "done") - Number(b.state === "done")).map((t) => (
              <li key={t.id} className="flex items-start gap-3 py-2.5">
                <input type="checkbox" className="mt-1 h-4 w-4 accent-[var(--action)]" aria-label={`Done: ${t.title}`} checked={t.state === "done"} disabled={!canWrite} onChange={(e) => void setState(t, e.target.checked ? "done" : "open")} />
                <div className="min-w-0 flex-1"><p className={t.state === "done" || t.state === "cancelled" ? "text-muted line-through" : ""}>{t.title}</p>
                  <p className="flex flex-wrap gap-x-4">{t.state !== "done" && <Due at={t.due_at} />}{t.waiting_for && t.state === "waiting" && <span className="text-warn">Waiting for {t.waiting_for}</span>}{["high", "urgent"].includes(t.priority) && t.state !== "done" && <span className="text-warn">{label(t.priority)} priority</span>}{t.basis && <span className="text-muted">{t.basis}</span>}</p></div>
                {canWrite && <FormBtn archive={["/tasks", t.id, t.version]} kind="quiet" text="Edit" aria-label={`Edit ${t.title}`} title="Edit task" action="Save task" done="Task saved" initial={t} fields={taskFields} save={(v) => patch("/tasks/{id}", { id: t.id }, v, t.version)} />}
              </li>
            ))}
          </ul>
        )}
      </Load>
    </>
  );
}

const deadlineFields: FieldDef[] = [
  { name: "title", required: true }, { name: "due_at", label: "Due", type: "datetime", required: true }, { name: "basis", options: ["statutory", "policy", "agreed"], required: true },
  { name: "source", label: "Where the deadline comes from", required: true, hint: "For example the section of an Act, or the clause of a policy." }, { name: "source_url", label: "Link to the source", type: "url" }, { name: "jurisdiction", options: JURISDICTIONS },
  { name: "reminder_at", label: "Remind me", type: "datetime" }, { name: "override_reason", label: "Reason, if this differs from the usual period" },
];
export function Deadlines({ matterId }: { matterId: string }) {
  const { canWrite } = useSession();
  const q = useGet("/deadlines", { matter_id: matterId, limit: 100 });
  return (
    <>
      {canWrite && <FormBtn text="Add deadline" title="Add a deadline" action="Add deadline" done="Deadline added" creating initial={{ basis: "policy" }} fields={deadlineFields} save={(v) => post("/deadlines", undefined, { ...v, matter_id: matterId } as never)} />}
      <Load q={q} empty={<Empty>No deadlines are recorded. Add statutory, policy and agreed dates with the source that sets them.</Empty>}>
        {({ items }) => (
          <ul className="rows mt-2">{items.map((d) => (
            <li key={d.id} className="py-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2"><span className="font-medium">{d.title}</span><Status value={d.state} /></div>
              <p className="flex flex-wrap gap-x-4">{d.state === "open" ? <Due at={d.due_at} /> : <span className="text-muted">{date(d.due_at)}</span>}<span className="text-muted">{label(d.basis)}: {d.source_url ? <a href={d.source_url} target="_blank" rel="noreferrer">{d.source}</a> : d.source}</span>{!d.verified_at && <Status value="unmatched">Date not verified</Status>}</p>
              {canWrite && d.state === "open" && <div className="mt-1 flex gap-1">{!d.verified_at && <Act kind="quiet" run={() => post("/deadlines/{id}/verify", { id: d.id }, undefined, d.version)} done="Deadline verified">Verify date</Act>}<Act kind="quiet" run={() => patch("/deadlines/{id}", { id: d.id }, { state: "met" }, d.version)} done="Deadline met">Mark met</Act><FormBtn archive={["/deadlines", d.id, d.version]} kind="quiet" text="Edit" title="Edit deadline" action="Save deadline" done="Deadline saved" initial={d} fields={deadlineFields} save={(v) => patch("/deadlines/{id}", { id: d.id }, v, d.version)} /></div>}
            </li>
          ))}</ul>
        )}
      </Load>
    </>
  );
}

const commitmentFields: FieldDef[] = [{ name: "text", label: "What was promised", type: "textarea", rows: 2, required: true }, { name: "direction", label: "Who promised it", options: [["ours", "We did"], ["theirs", "They did"]], required: true }, { name: "due_at", label: "By when", type: "datetime" }, { name: "source", label: "Where it was said" }];
export function Commitments({ clientId, matterId }: { clientId: string; matterId?: string }) {
  const { canWrite } = useSession();
  const q = useGet("/commitments", { client_id: clientId, matter_id: matterId, limit: 100 });
  return (
    <>
      {canWrite && <FormBtn text="Add commitment" title="Add a commitment" action="Add commitment" done="Commitment added" creating initial={{ direction: "ours" }} fields={commitmentFields} save={(v) => post("/commitments", undefined, { ...v, client_id: clientId, matter_id: matterId } as never)} />}
      <Load q={q} empty={<Empty>No commitments are recorded. Note what each side has promised, so that nothing is forgotten.</Empty>}>
        {({ items }) => <ul className="rows mt-2">{items.map((c) => (
          <li key={c.id} className="flex flex-wrap items-start justify-between gap-2 py-2.5"><div className="min-w-0 flex-1"><p className={c.state !== "open" ? "text-muted line-through" : ""}>{c.text}</p><p className="flex flex-wrap gap-x-4 text-muted"><span>{c.direction === "ours" ? "We promised" : "They promised"}</span>{c.state === "open" && <Due at={c.due_at} />}{c.source && <span>{c.source}</span>}</p></div>
            {canWrite && c.state === "open" && <span className="flex"><Act kind="quiet" run={() => patch("/commitments/{id}", { id: c.id }, { state: "done" }, c.version)} done="Commitment done">Mark done</Act><FormBtn archive={["/commitments", c.id, c.version]} kind="quiet" text="Edit" title="Edit commitment" action="Save commitment" done="Commitment saved" initial={c} fields={commitmentFields} save={(v) => patch("/commitments/{id}", { id: c.id }, v, c.version)} /></span>}</li>
        ))}</ul>}
      </Load>
    </>
  );
}

export const MatterRef = ({ matter }: { matter: { matter_id?: string | null; reference?: string | null; client?: string | null } }) => (
  <span className="text-muted">{matter.matter_id && <Link to={`/matters/${matter.matter_id}`} className="font-mono text-[13px]">{matter.reference}</Link>}{matter.matter_id && matter.client ? " " : ""}{matter.client}</span>
);
