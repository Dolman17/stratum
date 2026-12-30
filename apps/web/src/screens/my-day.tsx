import { Captures } from "./captures";
import { useState } from "react";
import { Link } from "react-router-dom";
import { patch, post } from "@/lib/api";
import { useAct, useGet, useSession } from "@/lib/data";
import { addDays, date, isoDay, label, longDate, plural, time } from "@/lib/format";
import { FormBtn } from "@/ui/form";
import { Act, Btn, Empty, Load, Note, PageHead, Section, Status, Tabs } from "@/ui/kit";
import { Panes } from "@/ui/panes";
import { Due, MatterRef } from "@/ui/records";
import { MEETING_TYPES } from "./meetings";

type Item = { kind: string; id: string; version?: number; title: string; starts_at?: string; ends_at?: string; due_at?: string | null; status?: string; join_url?: string | null; all_day?: boolean; client?: string; matter_id?: string | null; reference?: string | null; priority?: string; overdue?: boolean; basis?: string | null; waiting_for?: string | null; since?: string; link?: string };
type Day = { date: string; agenda: Item[]; priorities: Item[]; waiting: Item[]; drafts: Item[]; commitments: Item[]; new_intake: number; pending_approvals: number; tomorrow?: Item[]; clashes?: Clash[]; to_prepare?: Item[] }  // The last three are missing from an older server.
type WeekItem = { kind: string; id: string; title: string; at: string; all_day?: boolean; continues?: boolean; matter_id?: string | null };
type Clash = { title: string; starts_at: string; ends_at: string | null };

export function MyDay() {
  const [view, setView] = useState<"day" | "week" | "reports">("day");
  const [on, setOn] = useState(isoDay());
  const q = useGet("/my-day", { on });
  const { canWrite } = useSession();
  const act = useAct();
  const finish = (i: Item) => act(() => (i.kind === "task" ? patch("/tasks/{id}", { id: i.id }, { state: "done" }, i.version) : i.kind === "deadline" ? patch("/deadlines/{id}", { id: i.id }, { state: "met" }, i.version) : patch("/commitments/{id}", { id: i.id }, { state: "done" }, i.version)), "Done");
  const Tick = ({ i }: { i: Item }) => <input type="checkbox" className="mt-1 h-4 w-4 shrink-0 accent-[var(--action)]" checked={false} disabled={!canWrite} aria-label={`Done: ${i.title}`} onChange={() => void finish(i)} />;
  const day = q.data as Day | undefined;
  return (
    <Panes contextName="Waiting and drafts" context={view === "day" && day ? <Side day={day} Tick={Tick} /> : undefined}>
      <PageHead title={on === isoDay() ? longDate(`${on}T12:00Z`) : `${longDate(`${on}T12:00Z`)}`} actions={
        <div className="mr-[170px] flex items-center gap-1 min-[1240px]:mr-0">
          <Btn onClick={() => setOn(addDays(on, -1))} aria-label="Previous day">‹</Btn><Btn onClick={() => setOn(isoDay())} disabled={on === isoDay()}>Today</Btn><Btn onClick={() => setOn(addDays(on, 1))} aria-label="Next day">›</Btn>
        </div>} />
      <Tabs name="My Day views" value={view} onChange={setView} tabs={[["day", "Day"], ["week", "Week"], ["reports", "Digests"]]} />
      <div className="p-6">
        {view === "week" ? <Week on={on} pick={(d) => { setOn(d); setView("day"); }} /> : view === "reports" ? <Digests /> : (
          <Load q={q}>
            {() => day && (
              <>
                {(day.new_intake > 0 || day.pending_approvals > 0) && (
                  <p className="mb-6">{day.new_intake > 0 && <Link to="/intake">{plural(day.new_intake, "new message")} to triage</Link>}{day.new_intake > 0 && day.pending_approvals > 0 && " and "}{day.pending_approvals > 0 && <Link to="/approvals">{plural(day.pending_approvals, "approval")} waiting for you</Link>}</p>
                )}
                <Captures />
                <Section title="Agenda">
                  {!!day.clashes?.length && <div className="mb-3"><Note><span className="block font-medium">At the same time, today or tomorrow</span>{day.clashes.map((c, n) => <span key={n} className="block">{c.title}, {date(c.starts_at)} {c.ends_at ? `${time(c.starts_at)}–${time(c.ends_at)}` : `from ${time(c.starts_at)}`}</span>)}</Note></div>}
                  <Agenda items={day.agenda} on={on} none="Nothing is scheduled. Meetings that you plan here and events from your calendars appear in this list." />
                </Section>
                {day.tomorrow && <Section title={on === isoDay() ? "Tomorrow" : longDate(`${addDays(on, 1)}T12:00Z`)}><Agenda items={day.tomorrow} on={addDays(on, 1)} none="Nothing is scheduled." /></Section>}
                {!!day.to_prepare?.length && <Section title="To prepare, next seven days"><ul className="rows">{day.to_prepare.map((x) => (
                  <li key={x.kind + x.id} className="flex flex-wrap items-start justify-between gap-3 py-2.5"><div className="min-w-0"><p className="font-medium">{x.kind === "meeting" ? <Link to={`/meetings/${x.id}`}>{x.title}</Link> : x.title}</p><p className="flex flex-wrap gap-x-4"><span className="text-muted">{date(x.starts_at)}, {time(x.starts_at)}</span><span className="text-warn">{x.basis}</span><MatterRef matter={x} /></p></div>
                    {canWrite && (x.kind === "meeting" ? <Act run={() => post("/meetings/{id}/prepare", { id: x.id })} done="Pack prepared" aria-label={`Prepare pack: ${x.title}`}>Prepare pack</Act> : <PrepareEvent id={x.id} title={x.title} />)}</li>))}</ul></Section>}
                <Section title="Priorities">
                  {day.priorities.length === 0 ? <p className="text-muted">No tasks or deadlines need attention this week.</p> : (
                    <ul className="rows">
                      {day.priorities.map((p) => (
                        <li key={p.kind + p.id} className="flex items-start gap-3 py-2.5"><Tick i={p} />
                          <div className="min-w-0 flex-1"><p>{p.title}</p><p className="flex flex-wrap gap-x-4"><Due at={p.due_at} />{p.kind === "deadline" && <span className="text-warn">Deadline{p.basis && `, ${p.basis}`}</span>}{p.kind === "task" && ["high", "urgent"].includes(p.priority ?? "") && <span className="text-warn">{label(p.priority)} priority</span>}<MatterRef matter={p} /></p></div></li>
                      ))}
                    </ul>
                  )}
                </Section>
              </>
            )}
          </Load>
        )}
      </div>
    </Panes>
  );
}

const PrepareEvent = ({ id, title }: { id: string; title: string }) => (
  <FormBtn text="Prepare" aria-label={`Prepare: ${title}`} title="Prepare for this event" action="Create meeting" done="Meeting created" initial={{ meeting_type: "general" }} save={(v) => post("/calendar-events/{id}/meeting", { id }, v as never)}
    fields={[{ name: "client_id", label: "Client", type: "client", required: true }, { name: "matter_id", label: "Matter", type: "matter" }, { name: "meeting_type", label: "Type of meeting", options: MEETING_TYPES, required: true }]} />
);

function Agenda({ items, on, none }: { items: Item[]; on: string; none: string }) {
  const { canWrite } = useSession();
  if (!items.length) return <p className="text-muted">{none}</p>;
  return (
    <ol className="rows">{items.map((a) => (
      <li key={a.kind + a.id} className="grid grid-cols-[96px_minmax(0,1fr)_auto] items-start gap-3 py-3">
        <span className="font-mono text-[13px]">{a.all_day ? "All day" : a.ends_at ? `${time(a.starts_at)}–${time(a.ends_at)}` : time(a.starts_at)}</span>
        <div className="min-w-0 break-words"><p className="font-medium"><Link to={a.kind === "meeting" ? `/meetings/${a.id}` : `/calendar?view=day&day=${on}`}>{a.title || "(no title)"}</Link></p><MatterRef matter={a} /></div>
        <span className="flex items-center gap-2">{a.join_url && <a className="btn" href={a.join_url} target="_blank" rel="noreferrer">Join</a>}{a.kind !== "meeting" && canWrite && <PrepareEvent id={a.id} title={a.title} />}</span>
      </li>))}
    </ol>
  );
}

function Side({ day, Tick }: { day: Day; Tick: (p: { i: Item }) => React.ReactNode }) {
  const List = ({ items, none, tick, children }: { items: Item[]; none: string; tick?: boolean; children: (i: Item) => React.ReactNode }) => (items.length ? <ul className="rows">{items.map((i) => <li key={i.kind + i.id} className="flex items-start gap-3 py-2.5">{tick && <Tick i={i} />}<div className="min-w-0">{children(i)}</div></li>)}</ul> : <p className="text-muted">{none}</p>);
  return (
    <div className="px-4 pb-6 pt-2">
      <Section title={<span className="text-sm">Waiting for</span>}><List items={day.waiting} none="You are not waiting for anyone." tick>{(i) => (<><p>{i.title}</p><p className="text-muted">{i.waiting_for && `${i.waiting_for}, `}since {date(i.since)}</p><MatterRef matter={i} /></>)}</List></Section>
      <Section title={<span className="text-sm">Drafts to finish</span>}><List items={day.drafts} none="No drafts are open.">{(i) => (<><Link to={i.link!}>{i.title}</Link><p className="flex flex-wrap gap-x-3"><Status value={i.status} /><MatterRef matter={i} /></p></>)}</List></Section>
      <Section title={<span className="text-sm">What we promised</span>}><List items={day.commitments} none="No promises are open." tick>{(i) => (<><p>{i.title}</p><p className="flex flex-wrap gap-x-3"><Due at={i.due_at} /><MatterRef matter={i} /></p></>)}</List></Section>
    </div>
  );
}

function Week({ on, pick }: { on: string; pick: (d: string) => void }) {
  const q = useGet("/my-day/week", { on });
  return <Load q={q}>{(w) => (
    <div className="grid gap-px overflow-hidden rounded-lg border border-line bg-line md:grid-cols-7">
      {(w as { days: { date: string; items: WeekItem[] }[] }).days.map((d) => (
        <section key={d.date} className="min-h-40 min-w-0 bg-surface p-3" aria-label={longDate(`${d.date}T12:00Z`)}>
          <button className={`mb-2 text-left hover:underline ${d.date === isoDay() ? "font-semibold text-accent" : ""}`} onClick={() => pick(d.date)}>{longDate(`${d.date}T12:00Z`)}</button>
          <ul className="space-y-2">{d.items.map((i) => <li key={i.kind + i.id} className="break-words text-[13px]"><span className="font-mono text-muted">{i.kind === "task" ? "Task" : i.all_day ? "All day" : i.continues ? "Continues" : i.kind === "deadline" ? `Deadline ${time(i.at)}` : time(i.at)}</span> {i.kind === "meeting" ? <Link to={`/meetings/${i.id}`}>{i.title}</Link> : i.matter_id ? <Link to={`/matters/${i.matter_id}`}>{i.title}</Link> : i.title}</li>)}</ul>
        </section>
      ))}
    </div>
  )}</Load>;
}

function Digests() {
  const q = useGet("/my-day/reports", { limit: 20 });
  return <Load q={q} empty={<Empty>No digests yet. Turn on the morning digest and weekly review under Settings, Schedules.</Empty>}>{(rows) => <div className="flex flex-col gap-3">{rows.map((r) => (
    <details key={r.id} className="panel p-4"><summary className="cursor-pointer font-medium">{label(r.kind)}, {date(r.period_start)}{r.period_end !== r.period_start && ` to ${date(r.period_end)}`}</summary><div className="mt-3"><ReportBody content={r.content} /></div></details>
  ))}</div>}</Load>;
}

/** Any generated report, as headings, lists and facts. */
export function ReportBody({ content }: { content: unknown }) {
  if (content === null || content === undefined || content === "") return <span className="text-muted">None recorded</span>;
  if (Array.isArray(content)) return content.length ? <ul className="list-disc space-y-1 pl-5">{content.map((x, i) => <li key={i}>{typeof x === "object" ? <Line item={x as Record<string, unknown>} /> : String(x)}</li>)}</ul> : <span className="text-muted">None recorded</span>;
  if (typeof content === "object") return <div className="flex flex-col gap-4">{Object.entries(content).map(([k, v]) => <div key={k}><h3 className="mb-1">{label(k.replace(/_seconds$/, "_time"))}</h3>{k.endsWith("_seconds") ? `${(Number(v) / 3600).toFixed(2)} hours` : <ReportBody content={v} />}</div>)}</div>;
  return <span className="whitespace-pre-line">{show(content)}</span>;
}
const show = (v: unknown) => (typeof v === "boolean" ? (v ? "Yes" : "No") : typeof v === "string" && /^\d{4}-\d\d-\d\d(T|$)/.test(v) ? (v.length > 10 ? `${date(v)}, ${time(v)}` : date(v)) : String(v));
function Line({ item }: { item: Record<string, unknown> }) {
  const main = item.title ?? item.text ?? item.name ?? item.question;
  const rest = Object.entries(item).filter(([k, v]) => v !== main && v !== null && v !== "" && typeof v !== "object" && !/(^|_)(id|version|link|kind)$/.test(k));
  return <>{main !== undefined && <span>{String(main)}</span>}{rest.length > 0 && <span className="text-muted"> ({rest.map(([k, v]) => `${label(k).toLowerCase()}: ${show(v)}`).join("; ")})</span>}</>;
}
export const RefreshNow = ({ clientId }: { clientId: string }) => <Act run={() => post("/clients/{id}/briefing", { id: clientId })} done="Briefing updated">Update briefing</Act>;
