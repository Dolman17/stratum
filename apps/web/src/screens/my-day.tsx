import { Captures } from "./captures";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { patch, post } from "@/lib/api";
import { useAct, useGet, useSession } from "@/lib/data";
import { addDays, date, isoDay, label, longDate, plural, time, duration } from "@/lib/format";
import { FormBtn } from "@/ui/form";
import { Act, Btn, Empty, Load, Note, PageHead, Section, Status, Tabs } from "@/ui/kit";
import { Panes } from "@/ui/panes";
import { Due, MatterRef } from "@/ui/records";
import { HearingState, OpenPanel, type Hearing } from "./hearing";
import { MEETING_TYPES } from "./meetings";

type Item = { kind: string; id: string; version?: number; title: string; starts_at?: string; ends_at?: string; due_at?: string | null; status?: string; join_url?: string | null; all_day?: boolean; busy?: boolean; client?: string; matter_id?: string | null; reference?: string | null; priority?: string; overdue?: boolean; basis?: string | null; waiting_for?: string | null; since?: string; link?: string };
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
  const today = on === isoDay();
  return (
    <Panes contextName="Waiting and drafts" context={view === "day" && day ? <Side day={day} Tick={Tick} /> : undefined}>
      <PageHead title={longDate(`${on}T12:00Z`)} sub={view === "day" && day && <Summary day={day} today={today} />} actions={
        <div className="mr-[170px] flex items-center gap-1 min-[1240px]:mr-0">
          <Btn onClick={() => setOn(addDays(on, -1))} aria-label="Previous day">‹</Btn><Btn onClick={() => setOn(isoDay())} disabled={today}>Today</Btn><Btn onClick={() => setOn(addDays(on, 1))} aria-label="Next day">›</Btn>
        </div>} />
      <Tabs name="My Day views" value={view} onChange={setView} tabs={[["day", "Day"], ["week", "Week"], ["reports", "Digests"]]} />
      <div className="p-6">
        {view === "week" ? <Week on={on} pick={(d) => { setOn(d); setView("day"); }} /> : view === "reports" ? <Digests /> : (
          <Load q={q}>
            {() => day && <Today day={day} on={on} Tick={Tick} />}
          </Load>
        )}
      </div>
    </Panes>
  );
}

type TickBox = (p: { i: Item }) => React.ReactNode;
/** What the day holds, in one sentence. Each number is a stored fact, and what waits for a decision is a link. */
function Summary({ day, today }: { day: Day; today: boolean }) {
  const late = day.priorities.filter((p) => p.overdue).length;
  const links = [day.new_intake > 0 && <Link key="i" to="/intake">{plural(day.new_intake, "new message")} to triage</Link>, day.pending_approvals > 0 && <Link key="a" to="/approvals">{plural(day.pending_approvals, "approval")} waiting for you</Link>].filter(Boolean);
  return (
    <p className="max-w-[70ch] [&_a]:underline">{day.agenda.length ? `${plural(day.agenda.length, "thing")} in the diary` : "A clear diary"}{today && late > 0 && <span className="text-bad">, {late} overdue</span>}.{links.length > 0 && <> {links.map((x, i) => <span key={i}>{i > 0 && " and "}{x}</span>)}.</>}</p>
  );
}

function Today({ day, on, Tick }: { day: Day; on: string; Tick: TickBox }) {
  const { canWrite } = useSession();
  const hearings = useGet("/hearings").data;
  const today = on === isoDay();
  return (
    <div className="@container">
      {today && <NextUp day={day} on={on} hearings={hearings?.hearings ?? []} />}
      <Captures />
      <div className="grid gap-x-10 @[720px]:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
        <div className="min-w-0">
          <Section title="Agenda">
            {!!day.clashes?.length && <div className="mb-3"><Note><span className="block font-medium">At the same time, today or tomorrow</span>{day.clashes.map((c, n) => <span key={n} className="block">{c.title}, {date(c.starts_at)} {c.ends_at ? `${time(c.starts_at)}–${time(c.ends_at)}` : `from ${time(c.starts_at)}`}</span>)}</Note></div>}
            {!today && <Strip items={day.agenda} on={on} />}
            <Agenda items={day.agenda} on={on} none="Nothing is scheduled. Meetings that you plan here and events from your calendars appear in this list." />
          </Section>
          {day.tomorrow && <Section title={today ? "Tomorrow" : longDate(`${addDays(on, 1)}T12:00Z`)}><Agenda items={day.tomorrow} on={addDays(on, 1)} none="Nothing is scheduled." /></Section>}
        </div>
        <div className="min-w-0">
          <Priorities items={day.priorities} on={on} Tick={Tick} />
          <Coming hearings={hearings?.hearings ?? []} waiting={hearings?.to_confirm?.length ?? 0} />
          {!!day.to_prepare?.length && <Section title="To prepare, next seven days"><ul className="rows">{day.to_prepare.map((x) => (
            <li key={x.kind + x.id} className="flex flex-wrap items-start justify-between gap-3 py-2.5"><div className="min-w-0"><p className="font-medium">{x.kind === "meeting" ? <Link to={`/meetings/${x.id}`}>{x.title}</Link> : x.title}</p><p className="flex flex-wrap gap-x-4 text-[13px]"><span className="text-muted">{date(x.starts_at)}, {time(x.starts_at)}</span><span className="text-warn">{x.basis}</span><MatterRef matter={x} /></p></div>
              {canWrite && (x.kind === "meeting" ? <Act run={() => post("/meetings/{id}/prepare", { id: x.id })} done="Pack prepared" aria-label={`Prepare pack: ${x.title}`}>Prepare pack</Act> : <PrepareEvent id={x.id} title={x.title} />)}</li>))}</ul></Section>}
        </div>
      </div>
    </div>
  );
}

const ends = (i: Item) => Date.parse(i.ends_at ?? "") || Date.parse(i.starts_at!) + 1_800_000;
/** The one thing that comes next, with what is needed to walk into it. */
function NextUp({ day, on, hearings }: { day: Day; on: string; hearings: Hearing[] }) {
  const [now, tick] = useState(() => Date.now());
  useEffect(() => { const t = setInterval(() => tick(Date.now()), 30_000); return () => clearInterval(t); }, []);
  const next = day.agenda.find((i) => !i.all_day && i.status !== "completed" && ends(i) > now);
  if (!next) {
    const first = day.tomorrow?.find((i) => !i.all_day);
    return <section aria-label="Next" className="next-up mb-8"><p className="font-serif text-lg font-semibold">{day.agenda.some((i) => !i.all_day) ? "That was the last of today’s diary" : "No appointments today"}</p>{first && <p className="text-muted">Tomorrow starts at {time(first.starts_at)} with {first.title || "an event without a title"}.</p>}<Strip items={day.agenda} on={on} /></section>;
  }
  const start = Date.parse(next.starts_at!);
  const hearing = next.kind === "meeting" ? hearings.find((h) => h.meeting_id === next.id) : undefined;
  const bare = day.to_prepare?.find((x) => x.kind === next.kind && x.id === next.id);
  return (
    <section aria-label="Next" className="next-up mb-8"><div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-4">
      <div className="min-w-0 flex-1 basis-72">
        <p className="font-medium text-accent">{start <= now ? `Now, until ${time(new Date(ends(next)).toISOString())}` : `In ${duration(Math.ceil((start - now) / 60_000) * 60).replace(" 00 min", "")}, at ${time(next.starts_at)}`}</p>
        <p className="mt-0.5 break-words font-serif text-[22px] font-semibold leading-7">{next.title || "(no title)"}</p>
        <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1"><MatterRef matter={next} />{hearing ? <HearingState h={hearing} /> : bare && <span className="text-warn">Nothing is prepared for this yet</span>}</div>
      </div>
      <div className="flex flex-wrap gap-2">
        {next.join_url && <a className="btn btn-primary" href={next.join_url} target="_blank" rel="noreferrer">Join the call</a>}
        {hearing && hearing.state !== "not_set_up" && <OpenPanel id={next.id} />}
        {next.kind === "meeting" && <Link className="btn" to={`/meetings/${next.id}`}>Open meeting</Link>}
      </div></div>
      <Strip items={day.agenda} on={on} />
    </section>
  );
}

const minutes = (at: string) => { const [h, m] = time(at).split(":"); return +h * 60 + +m; };
/** The shape of the day in London time. The list below it says the same in words, so this is not read out. */
export function Strip({ items, on }: { items: Item[]; on: string }) {
  const [now, tick] = useState(() => Date.now());
  useEffect(() => { const t = setInterval(() => tick(Date.now()), 60_000); return () => clearInterval(t); }, []);
  const timed = items.filter((i) => !i.all_day).map((i) => {
    const end = i.ends_at ?? new Date(ends(i)).toISOString();
    const from = isoDay(i.starts_at!) < on ? 0 : minutes(i.starts_at!);
    return { i, from, to: Math.max(from + 15, isoDay(end) > on ? 1440 : minutes(end)) };
  }).sort((a, b) => a.from - b.from);
  if (!timed.length) return null;
  const first = Math.floor(Math.min(9 * 60, ...timed.map((x) => x.from)) / 60), last = Math.ceil(Math.max(17 * 60, ...timed.map((x) => x.to)) / 60);
  const at = (m: number) => ((m - first * 60) / ((last - first) * 60)) * 100;
  const rows: number[] = [];  // Where each row is taken until. Things at the same time go into rows of their own.
  const placed = timed.map((x) => { let row = rows.findIndex((end) => end <= x.from); if (row < 0) row = rows.length; rows[row] = x.to; return { ...x, row }; });
  const here = isoDay(new Date(now)) === on ? at(minutes(new Date(now).toISOString())) : -1;
  const step = last - first > 12 ? 3 : 2;
  return (
    <div className="day-strip mt-5" style={{ height: 20 + rows.length * 32 }} aria-hidden>
      {Array.from({ length: last - first }, (_, n) => first + n).filter((h) => (h - first) % step === 0).map((h) => <span key={h} className="day-hour" style={{ left: `${at(h * 60)}%` }}>{String(h).padStart(2, "0")}</span>)}
      {placed.map((x) => <span key={x.i.kind + x.i.id} className="day-block" title={x.i.title} data-soft={x.i.busy === false || undefined} data-clash={x.i.busy !== false && placed.some((y) => y !== x && y.i.busy !== false && y.from < x.to && x.from < y.to) || undefined} style={{ top: 20 + x.row * 32, left: `${at(x.from)}%`, width: `${at(x.to) - at(x.from)}%` }}>{x.i.title}</span>)}
      {here >= 0 && here <= 100 && <span className="day-now" style={{ left: `${here}%` }} />}
    </div>
  );
}

/** Deadlines and tasks by when they bite. What has no date comes last. */
function Priorities({ items, on, Tick }: { items: Item[]; on: string; Tick: TickBox }) {
  const when = (p: Item) => (p.overdue ? "Overdue" : !p.due_at ? "Without a date" : isoDay(p.due_at) <= on ? "Today" : "Coming up");
  const groups = ["Overdue", "Today", "Coming up", "Without a date"].map((name) => [name, items.filter((p) => when(p) === name)] as const).filter(([, rows]) => rows.length);
  return (
    <Section title="Priorities">
      {!items.length && <p className="text-muted">No tasks or deadlines need attention this week.</p>}
      {groups.map(([name, rows]) => (
        <div key={name} className="mb-4"><h3 className={name === "Overdue" ? "text-bad" : "text-muted"}>{name} <span className="font-normal">({rows.length})</span></h3>
          <ul className="rows">{rows.map((p) => (
            <li key={p.kind + p.id} className="flex items-start gap-3 py-2.5"><Tick i={p} />
              <div className="min-w-0 flex-1"><p className="font-medium">{p.title}</p><p className="flex flex-wrap gap-x-4 text-[13px]"><Due at={p.due_at} />{p.kind === "deadline" && <span className="text-warn">Deadline{p.basis && `, ${p.basis}`}</span>}{p.kind === "task" && ["high", "urgent"].includes(p.priority ?? "") && <span className="text-warn">{label(p.priority)} priority</span>}<MatterRef matter={p} /></p></div></li>
          ))}</ul></div>
      ))}
    </Section>
  );
}

/** Hearings of the next two weeks and how far each script is. */
function Coming({ hearings, waiting }: { hearings: Hearing[]; waiting: number }) {
  const now = Date.now();
  const soon = hearings.filter((h) => !["cancelled", "duplicate", "finished"].includes(h.state) && (["started", "adjourned"].includes(h.state) || (Date.parse(h.starts_at) > now - 7_200_000 && Date.parse(h.starts_at) < now + 14 * 86_400_000)));
  if (!soon.length && !waiting) return null;
  return (
    <Section title="Hearings, next two weeks">
      {waiting > 0 && <p className="mb-1"><Link to="/meetings">{plural(waiting, "meeting")} may be a hearing. Say whether you chair {waiting === 1 ? "it" : "them"}</Link></p>}
      <ul className="rows">{soon.map((h) => (
        <li key={h.meeting_id} className="py-2.5"><p className="font-medium"><Link to={`/meetings/${h.meeting_id}`}>{h.title}</Link></p><p className="flex flex-wrap gap-x-4 text-[13px]"><span className="text-muted">{date(h.starts_at)}, {time(h.starts_at)}</span><HearingState h={h} />{h.proposals > 0 && <Link to={`/meetings/${h.meeting_id}?tab=script`}>{plural(h.proposals, "suggested change")}</Link>}</p></li>
      ))}</ul>
    </Section>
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
      <li key={a.kind + a.id} className="grid grid-cols-[88px_minmax(0,1fr)_auto] items-start gap-3 py-2.5">
        <span className="tabular-nums text-muted">{a.all_day ? "All day" : a.ends_at ? `${time(a.starts_at)}–${time(a.ends_at)}` : time(a.starts_at)}</span>
        <div className="min-w-0 break-words"><p className="font-medium"><Link to={a.kind === "meeting" ? `/meetings/${a.id}` : `/calendar?view=day&day=${on}`}>{a.title || "(no title)"}</Link></p><MatterRef matter={a} /></div>
        <span className="flex items-center gap-2">{a.join_url && <a className="btn" href={a.join_url} target="_blank" rel="noreferrer">Join</a>}{a.kind !== "meeting" && canWrite && <PrepareEvent id={a.id} title={a.title} />}</span>
      </li>))}
    </ol>
  );
}

function Side({ day, Tick }: { day: Day; Tick: (p: { i: Item }) => React.ReactNode }) {
  const h = "text-sm";
  const List = ({ items, none, tick, children }: { items: Item[]; none: string; tick?: boolean; children: (i: Item) => React.ReactNode }) => (items.length ? <ul className="rows">{items.map((i) => <li key={i.kind + i.id} className="flex items-start gap-3 py-2.5">{tick && <Tick i={i} />}<div className="min-w-0">{children(i)}</div></li>)}</ul> : <p className="text-muted">{none}</p>);
  return (
    <div className="px-4 pb-6 pt-2">
      <Section title={<span className={h}>Waiting for</span>}><List items={day.waiting} none="You are not waiting for anyone." tick>{(i) => (<><p>{i.title}</p><p className="text-muted">{i.waiting_for && `${i.waiting_for}, `}since {date(i.since)}</p><MatterRef matter={i} /></>)}</List></Section>
      <Section title={<span className={h}>Drafts to finish</span>}><List items={day.drafts} none="No drafts are open.">{(i) => (<><p className="font-medium"><Link to={i.link!}>{i.title}</Link></p><p className="flex flex-wrap gap-x-3"><Status value={i.status} /><MatterRef matter={i} /></p></>)}</List></Section>
      <Section title={<span className={h}>What we promised</span>}><List items={day.commitments} none="No promises are open." tick>{(i) => (<><p>{i.title}</p><p className="flex flex-wrap gap-x-3"><Due at={i.due_at} /><MatterRef matter={i} /></p></>)}</List></Section>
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
