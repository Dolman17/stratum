import { useState } from "react";
import { dateTime, label, plural } from "@/lib/format";
import { Btn, Note, Section, Status } from "@/ui/kit";

type Pool = {
  service: string; process: number; at: number; state: string; stale: boolean; size: number; max_overflow: number; capacity: number; in_use: number; idle: number; remaining: number; overflow: number; waiting: number; recent_peak: number; peak: number;
  checkouts: number; checkins: number; timeouts: number; last_timeout_at: number | null; invalidated: number; connect_failures: number; opened: number; nested: number; longest_active_ms: number; longest_hold_ms: number; longest_wait_ms: number;
};
type Part = { name: string; state: string; checked_at: number | null; last_ok_at: number | null; last_failure_at: number | null; recovered_at: number | null; last_outage_s: number | null; ms: number | null; observed: string | null; since: number | null };
type Incident = { id: string; ref: string; component: string; severity: string; observed: string; started_at: number; ended_at: number | null; duration_s: number | null };
export type Point = { at: number; percent: number | null; timeouts: number };
export type Range = "15m" | "1h" | "24h" | "7d";
export type Health = {
  available: boolean; now: number; interval: number; check_every: number; expected: string[]; thresholds: { elevated: number; high: number }; pools: Pool[]; missing: string[]; services: Part[]; incidents: Incident[];
  history: { range: string; step: number; from: number; to: number; services: Record<string, Point[]> };
};

const NAMES: Record<string, string> = {
  api: "API", worker: "CPU worker", "worker-gpu": "GPU worker", worker_gpu: "GPU worker", scheduler: "Scheduler", api_live: "API is running", api_ready: "API can serve requests", database: "PostgreSQL", redis: "Redis queue",
  ollama: "Local AI (Ollama)", converter: "File converter", clamav: "Malware scanner", storage: "Evidence storage",
};
const nameOf = (x: string): string => (x.startsWith("pool:") ? `${nameOf(x.slice(5))} database connections` : (NAMES[x] ?? label(x)));
const at = (t: number | null) => (t ? dateTime(new Date(t * 1000).toISOString()) : "Never");
const number = new Intl.NumberFormat("en-GB");
const span = (ms: number) => (ms < 1000 ? `${ms} milliseconds` : ms < 60_000 ? `${Math.round(ms / 100) / 10} seconds` : `${Math.round(ms / 60_000)} min`);
const lasted = (s: number) => (s < 60 ? plural(s, "second") : s < 7200 ? `${Math.round(s / 60)} min` : `${Math.round(s / 3600)} hours`);
const STATE: Record<string, [string, string]> = {
  healthy: ["ready", "Healthy"], elevated: ["pending", "Elevated use"], high: ["pending", "High use"], exhausted: ["failed", "Exhausted"], unavailable: ["failed", "Unavailable"], stale: ["missing", "Out of date"],
};

export function HealthPanel({ health: h, range, onRange }: { health: Health; range: Range; onRange: (r: Range) => void }) {
  return (
    <>
      {!h.available && <div className="mb-4"><Note bad>Redis cannot be reached, so the health history cannot be read. Only the figures of the API itself are shown.</Note></div>}
      {h.services.length > 0 && <Services parts={h.services} />}
      <Section title="Database connections">
        <p className="mb-3 max-w-[72ch] text-muted">Each process keeps its own set of connections to PostgreSQL. A request that finds none free waits a few seconds, then is asked to try again.</p>
        <ul className="rows">
          {h.pools.map((p) => <PoolRow key={`${p.service}:${p.process}`} pool={p} several={h.pools.filter((x) => x.service === p.service).length > 1} />)}
          {h.missing.map((x) => <li key={x} aria-label={nameOf(x)} className="flex flex-wrap items-center justify-between gap-2 py-3"><span>{nameOf(x)}<span className="block text-muted">No report for at least {plural(3 * h.interval, "second")}</span></span><Status value="failed">Unavailable</Status></li>)}
        </ul>
      </Section>
      <Section title="Connection use over time" action={<div role="group" aria-label="Period" className="flex gap-1">{([["15m", "15 minutes"], ["1h", "1 hour"], ["24h", "24 hours"], ["7d", "7 days"]] as const).map(([id, text]) => <Btn key={id} aria-pressed={range === id} className={range === id ? "!bg-raised" : ""} onClick={() => onRange(id)}>{text}</Btn>)}</div>}>
        <History health={h} />
      </Section>
      <Incidents items={h.incidents} />
    </>
  );
}

// --- Pools --------------------------------------------------------------------------------------------------------
function PoolRow({ pool: p, several }: { pool: Pool; several: boolean }) {
  const [value, words] = STATE[p.state] ?? ["missing", label(p.state)];
  const name = `${nameOf(p.service)}${several ? `, process ${p.process}` : ""}`;
  const facts: [string, string][] = [
    ["Room for", `${p.size} kept open, up to ${p.max_overflow} more when busy`], ["Open and free", number.format(p.idle)], ["Still available", number.format(p.remaining)], ["Extra ones open now", number.format(p.overflow)], ["Requests waiting now", number.format(p.waiting)],
    ["Most in use since it started", number.format(p.peak)], ["Taken", number.format(p.checkouts)], ["Given back", number.format(p.checkins)], ["Gave up waiting", p.timeouts ? `${number.format(p.timeouts)}, last ${at(p.last_timeout_at)}` : "Never"],
    ["Replaced after a fault", number.format(p.invalidated)], ["Could not connect", number.format(p.connect_failures)], ["Second one taken by the same request", number.format(p.nested)],
    ["Longest in use now", span(p.longest_active_ms)], ["Longest use so far", span(p.longest_hold_ms)], ["Longest wait so far", span(p.longest_wait_ms)], ["Reported", at(p.at)],
  ];
  return (
    <li aria-label={name} className="py-3">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-1">
        <span className="min-w-40">{name}</span>
        <span className="relative h-2 w-44 overflow-hidden rounded bg-raised" aria-hidden><span className={`absolute inset-y-0 left-0 rounded-r ${p.state === "exhausted" ? "bg-bad" : p.state === "high" || p.state === "elevated" ? "bg-warn" : p.stale ? "bg-muted" : "bg-accent"}`} style={{ width: `${Math.min(100, (100 * p.in_use) / Math.max(1, p.capacity))}%` }} /></span>
        <span className="tabular-nums">{p.in_use} of {p.capacity} in use</span>
        <span className="ml-auto"><Status value={value}>{words}</Status></span>
      </div>
      {p.stale && <p className="text-muted">Last report {at(p.at)}</p>}
      <details className="mt-1"><summary className="cursor-pointer text-accent">{name} details</summary>
        <dl className="mt-2 grid gap-x-8 gap-y-1 sm:grid-cols-2">{facts.map(([k, v]) => <div key={k} className="flex justify-between gap-4 border-b border-line py-1"><dt className="text-muted">{k}</dt><dd className="text-right tabular-nums">{v}</dd></div>)}</dl></details>
    </li>
  );
}

// --- Services -----------------------------------------------------------------------------------------------------
function Services({ parts }: { parts: Part[] }) {
  const state = (p: Part) => (p.state === "ready" ? <Status value="ready">Working</Status> : p.state === "unavailable" ? <Status value="failed">{p.name === "storage" ? "Full or read-only" : "Not answering"}</Status> : p.state === "stale" ? <Status value="missing">Out of date</Status> : <Status value="unknown">Not checked</Status>);
  return (
    <Section title="Services">
      <div className="overflow-x-auto"><table className="table min-w-[640px]"><thead><tr><th scope="col">Service</th><th scope="col">State</th><th scope="col">Last worked</th><th scope="col">Last problem</th><th scope="col">Check took</th></tr></thead>
        <tbody>{parts.map((p) => (
          <tr key={p.name}><th scope="row" className="!py-2 !align-top !font-normal !text-ink">{nameOf(p.name)}</th><td>{state(p)}{p.since && <span className="block text-muted">Since {at(p.since)}</span>}</td><td className="whitespace-nowrap text-muted">{at(p.last_ok_at)}</td>
            <td className="text-muted">{at(p.last_failure_at)}{p.recovered_at && p.last_outage_s !== null && <span className="block">Back {at(p.recovered_at)}, after {lasted(p.last_outage_s)}</span>}</td><td className="whitespace-nowrap text-muted tabular-nums">{p.ms === null ? "" : `${p.ms} ms`}</td></tr>
        ))}</tbody></table></div>
    </Section>
  );
}

// --- History ------------------------------------------------------------------------------------------------------
/** Stretches without a break. Time with no record is a break, not a zero. */
export function runs(points: Point[]): Point[][] {
  const out: Point[][] = [];
  let last: Point | undefined;
  for (const p of points) {
    if (p.percent !== null) { if (last && last.percent !== null) out.at(-1)!.push(p); else out.push([p]); }
    last = p;
  }
  return out;
}
const WIDTH = 720, HEIGHT = 72, TOP = 6;
function History({ health: h }: { health: Health }) {
  const [hover, setHover] = useState<number | null>(null);
  const { services, from, to, step } = h.history;
  const names = Object.keys(services).filter((s) => services[s]!.length).sort((a, b) => (h.expected.indexOf(a) + 99) % 99 - ((h.expected.indexOf(b) + 99) % 99));
  if (!names.length || !names.some((s) => services[s]!.some((p) => p.percent !== null))) return <p className="text-muted">There is no record for this period yet.</p>;
  const times = services[names[0]!]!.map((p) => p.at);
  const x = (t: number) => (WIDTH * (t - from)) / Math.max(1, to - from);
  const y = (percent: number) => TOP + (HEIGHT - TOP) * (1 - Math.min(100, percent) / 100);
  const spot = hover === null ? null : times[hover]!;
  const say = (p?: Point) => (!p || p.percent === null ? "No record" : `${p.percent}%${p.timeouts ? `, ${p.timeouts} gave up` : ""}`);
  const outages = h.incidents.filter((i) => (i.ended_at ?? to) >= from && i.started_at <= to);
  const find = (e: React.PointerEvent) => { const box = e.currentTarget.getBoundingClientRect(); setHover(Math.max(0, Math.min(times.length - 1, Math.round(((e.clientX - box.left) / box.width) * (times.length - 1))))); };
  return (
    <div className="max-w-[860px]">
      <p className="mb-2 text-muted">Highest share of connections in use, as a percentage. The dashed line is the level called high, {h.thresholds.high}%. A break in the line means there is no record. A triangle marks requests that gave up waiting.</p>
      <div className="grid grid-cols-[110px_minmax(0,1fr)_44px] items-center gap-x-3 gap-y-2" onPointerLeave={() => setHover(null)}>
        {names.map((s) => {
          const points = services[s]!, known = points.filter((p) => p.percent !== null), top = Math.max(0, ...known.map((p) => p.percent!));
          return (
            <div key={s} className="contents">
              <span>{nameOf(s)}<span className="block text-muted">{hover !== null ? say(points[hover]) : `Highest ${top}%`}</span></span>
              <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} preserveAspectRatio="none" className="h-[72px] w-full touch-pan-y" role="img" aria-label={`${nameOf(s)}: highest ${top}% of connections in use. ${points.length - known.length} of ${points.length} periods have no record.`} onPointerMove={find} onPointerDown={find}>
                <line x1={0} x2={WIDTH} y1={HEIGHT - 0.5} y2={HEIGHT - 0.5} stroke="var(--line)" vectorEffect="non-scaling-stroke" />
                <line x1={0} x2={WIDTH} y1={y(h.thresholds.high)} y2={y(h.thresholds.high)} stroke="var(--muted)" strokeWidth={1.5} strokeDasharray="6 4" vectorEffect="non-scaling-stroke" />
                {runs(points).map((r) => <g key={r[0]!.at}>
                  <path d={`M${x(r[0]!.at)},${HEIGHT} ${r.map((p) => `L${x(p.at)},${y(p.percent!)}`).join(" ")} L${x(r.at(-1)!.at)},${HEIGHT}Z`} fill="var(--accent)" opacity={0.1} />
                  <path d={`M${r.length === 1 ? `${x(r[0]!.at) - 3},${y(r[0]!.percent!)} h6` : r.map((p) => `${x(p.at)},${y(p.percent!)}`).join(" L")}`} fill="none" stroke="var(--accent)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
                </g>)}
                {points.filter((p) => p.timeouts > 0).map((p) => <path key={p.at} d={`M${x(p.at) - 6},${TOP - 5} h12 l-6,11z`} fill="var(--bad)" stroke="var(--canvas)" strokeWidth={2} vectorEffect="non-scaling-stroke" />)}
                {spot !== null && <line x1={x(spot)} x2={x(spot)} y1={0} y2={HEIGHT} stroke="var(--ink)" vectorEffect="non-scaling-stroke" />}
              </svg>
              <span className="flex h-[72px] flex-col justify-between text-xs text-muted" aria-hidden><span>100%</span><span>0%</span></span>
            </div>
          );
        })}
        <span>Incidents</span>
        <svg viewBox={`0 0 ${WIDTH} 14`} preserveAspectRatio="none" className="mt-2 h-3.5 w-full" role="img" aria-label={outages.length ? `${plural(outages.length, "incident")} in this period, listed below.` : "No incidents in this period."}>
          <line x1={0} x2={WIDTH} y1={7} y2={7} stroke="var(--line)" vectorEffect="non-scaling-stroke" />
          {outages.map((i) => { const a = Math.max(0, x(i.started_at)), b = Math.min(WIDTH, x(i.ended_at ?? to)); return <rect key={i.id} x={Math.min(a, WIDTH - 4)} y={2} width={Math.max(4, b - a)} height={10} rx={2} fill={i.severity === "serious" ? "var(--bad)" : "var(--warn)"}><title>{`${nameOf(i.component)}: ${i.observed}`}</title></rect>; })}
        </svg>
        <span />
        <span />
        <span className="mt-1 flex justify-between text-xs text-muted"><span>{at(from)}</span>{spot !== null && <span className="text-ink">{at(spot)}</span>}<span>{at(to)}</span></span>
      </div>
      <details className="mt-3"><summary className="cursor-pointer text-accent">Show the figures in a table</summary>
        <div className="mt-2 max-h-80 overflow-auto"><table className="table"><thead><tr><th scope="col">{plural(Math.round(step / 60) || 1, "minute")} from</th>{names.map((s) => <th scope="col" key={s}>{nameOf(s)}</th>)}</tr></thead>
          <tbody>{times.map((t, n) => <tr key={t}><td className="whitespace-nowrap">{at(t)}</td>{names.map((s) => <td key={s} className="tabular-nums">{say(services[s]![n])}</td>)}</tr>).reverse()}</tbody></table></div></details>
    </div>
  );
}

// --- Incidents ----------------------------------------------------------------------------------------------------
function Incidents({ items }: { items: Incident[] }) {
  return (
    <Section title="Incidents">
      <p className="mb-3 max-w-[72ch] text-muted">What was observed, kept for 90 days. The cause is not worked out here. Use the reference to find the matching lines in the logs.</p>
      {!items.length ? <p className="text-muted">None recorded.</p> : <ul className="rows">{items.map((i) => (
        <li key={i.id} className="flex flex-wrap items-start justify-between gap-x-6 gap-y-1 py-2.5">
          <span><strong>{nameOf(i.component)}</strong><span className="block">{i.observed}</span><span className="block text-muted">{at(i.started_at)}{i.duration_s !== null && `, over after ${lasted(i.duration_s)}`}. Reference {i.ref}</span></span>
          <span className="flex flex-col items-end">{i.ended_at ? <Status value="resolved">Recovered</Status> : <Status value="failed">Not over yet</Status>}<span className="text-muted">{label(i.severity)}</span></span>
        </li>
      ))}</ul>}
    </Section>
  );
}
