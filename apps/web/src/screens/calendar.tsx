import { Circle, Diamond, Square, TriangleAlert } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { post, type S } from "@/lib/api";
import { blocks, daysOf, fullDay, heading, on, period, shortDay, step, VIEWS, type Item, type View } from "@/lib/calendar";
import { useGet, useSession } from "@/lib/data";
import { isoDay, label, plural, time, toInput } from "@/lib/format";
import { Act, Btn, Empty, Load, PageHead, Section, Status, Tabs } from "@/ui/kit";
import { useWide } from "@/ui/panes";
import { EventDialog, NewEvent, SOURCE, when } from "./calendar-event";
import { NewMeeting } from "./meetings";

const SHAPE = { google: Circle, microsoft: Square, stratum: Diamond } as const;
/** Each provider has its own shape as well as its own colour. The name is always in the list above the calendar and in the event's label. */
function Mark({ source }: { source: Item["source"] }) {
  const Icon = SHAPE[source];
  return <Icon size={9} className="shrink-0" fill="currentColor" style={{ color: `var(--from-${source})` }} aria-hidden />;
}
const key = (x: Item) => x.calendar_id ?? x.source;
const spoken = (x: Item) => [x.title, when(x), x.calendar ? `${x.calendar}, ${SOURCE[x.source]}` : SOURCE[x.source], x.kind === "meeting" && "meeting record", x.status === "tentative" && "not confirmed", x.availability === "free" && "shows you as free", x.repeats && "repeats", x.attention && "its copy needs your decision"].filter(Boolean).join(", ");
/** What is seen is short. What is read aloud says everything, and begins with the same title. */
const Word = ({ x }: { x: Item }) => <>{x.attention && <TriangleAlert size={12} className="shrink-0 text-bad" aria-hidden />}<span className="min-w-0 truncate" aria-hidden>{x.title}</span><span className="sr-only">{spoken(x)}</span></>;
type Open = (x: Item) => void;

export function Calendar() {
  const [params, setParams] = useSearchParams();
  const { owner, canWrite } = useSession();
  const roomy = useWide(760);
  const today = isoDay();
  const asked = params.get("view") ?? localStorage.getItem("calendar.view");
  const view: View = VIEWS.find((v) => v === asked) ?? (roomy ? "week" : "agenda");
  const given = params.get("day") ?? "";
  const day = /^\d{4}-\d{2}-\d{2}$/.test(given) && !Number.isNaN(Date.parse(given)) ? given : today;
  const go = (to: { view?: View; day?: string }) => {
    if (to.view) localStorage.setItem("calendar.view", to.view);
    setParams({ view: to.view ?? view, day: to.day ?? day });
  };
  const days = daysOf(view, day);
  const q = useGet("/calendar/items", period(days), { keep: true });
  const calendars = useGet("/calendar-writing/calendars", undefined, { enabled: owner }).data ?? [];
  const [hidden, hide] = useState<ReadonlySet<string>>(new Set());
  const [opened, open] = useState<Item | null>(null);
  const [adding, add] = useState(false);
  const sources = useMemo(() => [...new Map((q.data ?? []).map((x) => [key(x), x])).values()].sort((a, b) => a.source.localeCompare(b.source) || (a.calendar ?? "").localeCompare(b.calendar ?? "")), [q.data]);
  const shown = (q.data ?? []).filter((x) => !hidden.has(key(x)));
  const pick = (d: string) => go({ view: "day", day: d });
  const by = { month: "month", week: "week", day: "day", agenda: "30 days" }[view];
  return (
    <>
      <PageHead title="Calendar" sub={<span aria-live="polite">{heading(view, day)}</span>} actions={<>
        <Btn onClick={() => go({ day: step(view, day, -1) })} aria-label={`Previous ${by}`}>‹</Btn><Btn onClick={() => go({ day: today })} disabled={day === today}>Today</Btn><Btn onClick={() => go({ day: step(view, day, 1) })} aria-label={`Next ${by}`}>›</Btn>
        <input type="date" className="input !w-[150px]" aria-label="Go to a day" value={day} onChange={(e) => e.target.value && go({ day: e.target.value })} />
        {canWrite && <NewMeeting />}
        {!!calendars.length && <Btn kind="primary" onClick={() => add(true)}>New event</Btn>}
      </>} />
      <Tabs name="Calendar views" value={view} onChange={(v) => go({ view: v })} tabs={VIEWS.map((v) => [v, label(v)] as const)} />
      <div className="p-6 max-sm:px-3" role="tabpanel" aria-label={label(view)}>
        {owner && <Unfinished />}
        {sources.length > 0 && (
          <div className="mb-3 flex flex-wrap items-center gap-2" role="group" aria-label="Calendars to show">{sources.map((x) => { const k = key(x); return (
            <button key={k} className="btn !min-h-7 aria-[pressed=false]:line-through aria-[pressed=false]:opacity-70" aria-pressed={!hidden.has(k)} onClick={() => hide((all) => { const next = new Set(all); if (!next.delete(k)) next.add(k); return next; })}><Mark source={x.source} />{x.calendar ? `${x.calendar} (${SOURCE[x.source]})` : x.source === "stratum" ? "Meetings kept only in Stratum" : SOURCE[x.source]}</button>); })}</div>
        )}
        <Load q={q}>{(all) => (
          <>
            {!all.length && <Empty>Nothing in this period.{owner && <> Choose which calendars Stratum reads in <Link className="text-accent underline" to="/settings/integrations">Connections</Link>.</>}</Empty>}
            {view === "month" ? <Month days={days} month={day.slice(0, 7)} items={shown} open={open} pick={pick} /> : view === "agenda" ? <Agenda days={days} items={shown} open={open} /> : <Clock days={days} items={shown} open={open} pick={view === "week" ? pick : undefined} />}
          </>
        )}</Load>
      </div>
      {opened && <EventDialog item={opened} onClose={() => open(null)} />}
      {adding && <NewEvent calendars={calendars} day={days.includes(today) && view !== "day" ? today : day} onClose={() => add(false)} />}
    </>
  );
}

// --- Approved changes that went wrong ---------------------------------------------------------------------------
const DO: Record<string, string> = { create: "Create", change: "Change", delete: "Delete" };
function Unfinished() {
  const rows = useGet("/calendar-changes").data;
  const names = useGet("/calendars", undefined, { enabled: !!rows?.length }).data;
  if (!rows?.length) return null;
  const line = (c: S["ChangeOut"]) => (
    <li key={c.id} className="flex flex-wrap items-start justify-between gap-2 py-2">
      <span className="min-w-0"><span className="font-medium">{DO[c.action] ?? label(c.action)} {c.title ? `“${c.title}”` : "an event"}</span> <span className="text-muted">in {names?.find((n) => n.id === c.calendar_id)?.name ?? "a calendar"}</span>
        <span className="block"><Status value={c.state}>{c.state === "uncertain" ? "Not confirmed. It may have worked" : "Not done"}</Status></span>{c.error && <span className="block text-muted">{c.error}</span>}</span>
      {c.state === "uncertain" ? <Act run={() => post("/calendar-changes/{id}/check", { id: c.id })} done="Checking with the provider">Check again</Act> : <Act run={() => post("/calendar-changes/{id}/dismiss", { id: c.id })} done="Taken off the list">Take off the list</Act>}
    </li>
  );
  return <Section title="Changes that need your attention"><ul className="rows">{rows.map(line)}</ul></Section>;
}

// --- Views ------------------------------------------------------------------------------------------------------
const Chip = ({ x, open, at }: { x: Item; open: Open; at?: boolean }) => (
  <button className="event w-full" data-soft={x.status === "tentative" || x.availability === "free" || undefined} style={{ borderLeftColor: `var(--from-${x.source})` }} title={x.title} onClick={() => open(x)}>
    <Mark source={x.source} />{at && !x.all_day && <span className="font-mono text-[11px]" aria-hidden>{time(x.starts_at)}</span>}<Word x={x} />
  </button>
);

function Month({ days, month, items, open, pick }: { days: string[]; month: string; items: Item[]; open: Open; pick: (d: string) => void }) {
  const roomy = useWide(760);
  const today = isoDay();
  return (
    <div className="grid grid-cols-7 gap-px overflow-hidden rounded-lg border border-line bg-line">
      {days.slice(0, 7).map((d) => <div key={d} className="bg-surface px-2 py-1 text-muted" aria-hidden>{shortDay(d).split(" ")[0]}</div>)}
      {days.map((d) => {
        const mine = on(items, d);
        const most = mine.length > 4 ? 3 : 4;
        return (
          <section key={d} aria-label={fullDay(d)} className={`min-w-0 p-1 ${roomy ? "min-h-[116px]" : "min-h-14"} ${d.startsWith(month) ? "bg-surface" : "bg-canvas"}`}>
            <button className={`mb-1 flex min-h-6 min-w-6 items-center justify-center rounded px-1 hover:bg-raised ${d === today ? "bg-[var(--action)] font-semibold text-white hover:!bg-[var(--action-hover)]" : d.startsWith(month) ? "" : "text-muted"}`} aria-current={d === today ? "date" : undefined}
              aria-label={`${fullDay(d)}, ${mine.length ? plural(mine.length, "event") : "no events"}`} onClick={() => pick(d)}>{+d.slice(8)}</button>
            {roomy ? <div className="flex flex-col gap-0.5">{mine.slice(0, most).map((x) => <Chip key={x.kind + x.id} x={x} open={open} at={x.first_day === d} />)}
              {mine.length > most && <button className="min-h-6 rounded px-1 text-left text-xs text-muted hover:bg-raised" aria-label={`${mine.length - most} more on ${fullDay(d)}`} onClick={() => pick(d)}>{mine.length - most} more</button>}</div>
              : <div className="flex flex-wrap items-center gap-0.5 px-1" aria-hidden>{mine.slice(0, 3).map((x) => <Mark key={x.kind + x.id} source={x.source} />)}{mine.length > 3 && <span className="text-[11px] text-muted">+{mine.length - 3}</span>}</div>}
          </section>
        );
      })}
    </div>
  );
}

const HOUR = 48;
const HOURS = Array.from({ length: 24 }, (_, h) => h);
function useNow() {
  const [now, set] = useState(() => new Date().toISOString());
  useEffect(() => { const t = setInterval(() => set(new Date().toISOString()), 60_000); return () => clearInterval(t); }, []);
  return now;
}
/** Week and day are the same clock with seven columns or one. */
function Clock({ days, items, open, pick }: { days: string[]; items: Item[]; open: Open; pick?: (d: string) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const now = useNow();
  const today = isoDay(now);
  const [h, m] = toInput(now).slice(11).split(":").map(Number);
  useEffect(() => { if (box.current) box.current.scrollTop = 7 * HOUR - 10; }, []);
  const columns = { gridTemplateColumns: `48px repeat(${days.length}, minmax(${days.length > 1 ? 104 : 0}px, 1fr))` };
  const whole = items.some((x) => x.all_day && days.some((d) => x.first_day <= d && x.last_day >= d));
  return (
    <div ref={box} className="max-h-[max(420px,calc(100dvh-270px))] overflow-auto rounded-lg border border-line bg-surface" tabIndex={0} role="group" aria-label="Hours of the day, scrolls">
      <div className="sticky top-0 z-10 grid border-b border-line bg-surface" style={columns}>
        <div className="sticky left-0 z-10 bg-surface" />
        {days.map((d) => <div key={d} className="border-l border-line px-1.5 py-1">{pick ? <button className={`rounded px-1.5 py-0.5 hover:bg-raised ${d === today ? "font-semibold text-accent" : ""}`} aria-current={d === today ? "date" : undefined} onClick={() => pick(d)}><span aria-hidden>{shortDay(d)}{d === today && ", today"}</span><span className="sr-only">{fullDay(d)}</span></button> : <span className={d === today ? "font-semibold text-accent" : ""}>{shortDay(d)}{d === today && ", today"}</span>}</div>)}
        {whole && <><div className="sticky left-0 z-10 bg-surface px-1 pt-1 text-[11px] text-muted">All day</div>{days.map((d) => <div key={d} className="flex min-w-0 flex-col gap-0.5 border-l border-line p-1">{on(items, d).filter((x) => x.all_day).map((x) => <Chip key={x.id} x={x} open={open} />)}</div>)}</>}
      </div>
      <div className="grid" style={columns}>
        <div className="sticky left-0 z-[5] bg-surface" aria-hidden>{HOURS.map((n) => <div key={n} className="relative border-b border-transparent text-right" style={{ height: HOUR }}>{n > 0 && <span className="absolute -top-2 right-1.5 font-mono text-[11px] text-muted">{String(n).padStart(2, "0")}:00</span>}</div>)}</div>
        {days.map((d) => (
          <section key={d} aria-label={fullDay(d)} className="relative border-l border-line" style={{ height: 24 * HOUR, backgroundImage: "linear-gradient(var(--line) 1px, transparent 1px)", backgroundSize: `100% ${HOUR}px` }}>
            {blocks(items, d).map(({ item: x, top, height, lane, lanes }) => (
              <button key={x.kind + x.id} className="event absolute !items-start overflow-hidden" data-soft={x.status === "tentative" || x.availability === "free" || undefined} title={x.title} onClick={() => open(x)}
                style={{ top: (top / 60) * HOUR + 1, height: (height / 60) * HOUR - 2, left: `calc(${(lane / lanes) * 100}% + 1px)`, width: `calc(${100 / lanes}% - 3px)`, borderLeftColor: `var(--from-${x.source})` }}>
                <span className="mt-1"><Mark source={x.source} /></span>
                <span className="min-w-0"><span className="flex items-center gap-1"><Word x={x} /></span>{height >= 45 && <span className="block truncate text-[11px] text-muted" aria-hidden>{time(x.starts_at)}{x.ends_at && `–${time(x.ends_at)}`} {SOURCE[x.source]}</span>}</span>
              </button>
            ))}
            {d === today && <div className="pointer-events-none absolute inset-x-0 z-[1] border-t-2 border-bad" style={{ top: ((h * 60 + m) / 60) * HOUR }} aria-hidden />}
          </section>
        ))}
      </div>
    </div>
  );
}

function Agenda({ days, items, open }: { days: string[]; items: Item[]; open: Open }) {
  const today = isoDay();
  return <>{days.map((d) => [d, on(items, d)] as const).filter(([, xs]) => xs.length).map(([d, xs]) => (
    <Section key={d} title={<>{fullDay(d)}{d === today && ", today"}</>} className="!mb-6"><ul className="rows">{xs.map((x) => (
      <li key={x.kind + x.id}><button className="grid w-full grid-cols-[92px_minmax(0,1fr)] items-start gap-3 rounded px-1 py-2.5 text-left hover:bg-raised sm:grid-cols-[92px_minmax(0,1fr)_auto]" onClick={() => open(x)}>
        <span className="font-mono text-[13px]">{x.all_day ? "All day" : x.first_day < d ? (x.last_day > d ? "All day" : `Until ${time(x.ends_at)}`) : `${time(x.starts_at)}${x.ends_at ? `–${time(x.ends_at)}` : ""}`}</span>
        <span className="min-w-0"><span className="block break-words font-medium">{x.title}</span>{x.client && <span className="block text-muted">{x.reference} {x.client}</span>}{x.attention && <span className="block text-bad">Its copy needs your decision</span>}</span>
        <span className="flex items-center gap-1.5 text-muted max-sm:col-start-2"><Mark source={x.source} />{x.calendar ? `${x.calendar}, ` : ""}{SOURCE[x.source]}{x.status === "tentative" && ", not confirmed"}</span>
      </button></li>))}</ul></Section>))}</>;
}
