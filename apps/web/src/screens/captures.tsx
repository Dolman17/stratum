import { useState } from "react";
import { patch, post, type S } from "@/lib/api";
import { useAct, useClients, useGet, useSession } from "@/lib/data";
import { dateTime, fromInput, isDate, label } from "@/lib/format";
import { useAiDone } from "@/ui/ai";
import { FormBtn } from "@/ui/form";
import { Act, Btn, Load, Section, Status } from "@/ui/kit";

type Suggestion = { type: string; text: string; who?: string | null; date?: string | null };
type Row = Suggestion & { on: boolean };
const KINDS = ["task", "commitment", "chronology"];

/** Quick notes that have not been dealt with. Nothing becomes a record until the person ticks it. */
export function Captures() {
  const q = useGet("/captures", { limit: 100 });
  const open = q.data?.items.filter((c) => c.status !== "applied" && c.status !== "dismissed") ?? [];
  if (!open.length) return null;
  return <Section title="Quick notes to sort"><Load q={q}>{() => <ul className="rows">{open.map((c) => <Note key={`${c.id}${c.status}`} c={c} />)}</ul>}</Load></Section>;
}

function Note({ c }: { c: S["stratum__crud__CaptureOut"] }) {
  const reading = useAiDone("The local model is reading the note");
  const { canWrite } = useSession();
  const clients = useClients();
  const act = useAct();
  const [rows, setRows] = useState<Row[]>(() => (c.suggestions as Suggestion[]).filter((s) => KINDS.includes(s.type)).map((s) => ({ ...s, date: isDate(s.date) ? s.date : null, on: false })));
  const change = (i: number, next: Partial<Row>) => setRows((all) => all.map((r, n) => (n === i ? { ...r, ...next } : r)));
  const chosen = rows.filter((r) => r.on);
  return (
    <li className="py-3">
      <p className="max-w-[72ch] whitespace-pre-wrap">{c.text || "Voice note"}</p>
      <p className="mb-2 text-muted">{dateTime(c.created_at)}, {c.client_id ? clients.name(c.client_id) : "no client chosen"} {c.status === "transcribing" && <Status value="running">Writing out the recording</Status>}</p>
      {rows.length > 0 && <fieldset className="mb-3 flex flex-col gap-2"><legend className="mb-1 text-muted">Tick what to keep. Edit it first if needed.</legend>{rows.map((r, i) => (
        <div key={i} className="grid items-center gap-2 sm:grid-cols-[auto_140px_1fr_170px]">
          <input type="checkbox" className="h-4 w-4 accent-[var(--action)]" aria-label={`Keep: ${r.text}`} checked={r.on} onChange={(e) => change(i, { on: e.target.checked })} />
          <select className="input" aria-label="Save as" value={r.type} onChange={(e) => change(i, { type: e.target.value })}>{KINDS.map((k) => <option key={k} value={k}>{label(k)}</option>)}</select>
          <input className="input" aria-label="Text" value={r.text} onChange={(e) => change(i, { text: e.target.value })} />
          <input className="input" type="date" aria-label="Date" value={r.date?.slice(0, 10) ?? ""} onChange={(e) => change(i, { date: e.target.value || null })} />
        </div>
      ))}</fieldset>}
      {canWrite && c.status !== "transcribing" && <div className="flex flex-wrap gap-2">
        {rows.length > 0 && <Btn kind="primary" disabled={!chosen.length} onClick={() => act(() => post("/captures/{id}/apply", { id: c.id }, { choices: chosen.map((r) => ({ type: r.type, text: r.text, date: r.date ? fromInput(`${r.date.slice(0, 10)}T09:00`) : null })) } as never), "Saved")}>Save ticked</Btn>}
        <Btn onClick={() => setRows([...rows, { type: "task", text: c.text.slice(0, 300), on: true }])}>Turn into a record</Btn>
        {!rows.length && <Act run={() => post("/captures/{id}/suggest", { id: c.id })} done={reading}>Suggest actions</Act>}
        <FormBtn archive={["/captures", c.id, c.version]} text="Edit" title="Edit note" action="Save note" done="Note saved" initial={c} fields={[{ name: "text", label: "Note", type: "textarea", required: true }, { name: "client_id", label: "Client", type: "client" }, { name: "matter_id", label: "Matter", type: "matter" }]} save={(v) => patch("/captures/{id}", { id: c.id }, v as never, c.version)} />
        <Act kind="quiet" run={() => post("/captures/{id}/dismiss", { id: c.id })} done="Note dismissed">Dismiss</Act>
      </div>}
    </li>
  );
}
