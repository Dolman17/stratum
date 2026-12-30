import type { QueryClient } from "@tanstack/react-query";
import { ApiError } from "./api";

/** online; offline: this computer has no network; unreachable: the server gives no answer; busy: it answers that it cannot help yet. */
export type State = "online" | "offline" | "unreachable" | "busy";
export type LiveEvent = { id: number; topic: string; data: Record<string, unknown> };
export type Ask = (cursor: number | undefined, signal: AbortSignal) => Promise<{ cursor: number; events: LiveEvent[] }>;
type Report = { onState: (s: State) => void; onEvents: (e: LiveEvent[]) => void; onRecovered: () => void };

const EVERY = 5_000;
const LIMIT = 20_000;
const PAUSED = "paused";
/** 10, 20, 40, then 60 seconds, each up to a fifth more or less so that several computers do not all return at once. */
const backoff = (failures: number, e: unknown) =>
  Math.max(Math.min(60_000, 10_000 * 2 ** (failures - 1)) * (0.8 + 0.4 * Math.random()), e instanceof ApiError ? (e.retryAfter ?? 0) * 1000 : 0);
const stateOf = (e: unknown): State => (e instanceof ApiError && !e.offline ? "busy" : "unreachable");
const ended = (e: unknown) => e instanceof ApiError && e.status === 401;

// --- The Windows app asks -----------------------------------------------------------------------------------------
/** One question at a time: the next is planned only when the last has been answered, has failed or has been given up. */
export function poll({ ask, onState, onEvents, onRecovered }: Report & { ask: Ask }) {
  let cursor: number | undefined;
  let failures = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let running: AbortController | undefined;
  let stopped = false;
  let paused = false;

  const plan = (ms: number) => {
    clearTimeout(timer);
    if (!stopped && !paused) timer = setTimeout(() => void once(), ms);
  };
  async function once() {
    if (running || stopped || paused) return;
    const mine = (running = new AbortController());
    const limit = setTimeout(() => mine.abort(), LIMIT);
    let next = EVERY;
    try {
      const r = await ask(cursor, mine.signal);
      if (stopped || paused) return;
      const first = cursor === undefined;
      cursor = Math.max(cursor ?? 0, r.cursor);
      onState("online");
      if (failures) onRecovered();
      else if (!first && r.events.length) onEvents(r.events);
      failures = 0;
    } catch (e) {
      if (mine.signal.reason === PAUSED) { next = 0; return; }
      if (stopped) return;
      if (ended(e)) { stopped = true; return; }
      onState(stateOf(e));
      next = backoff(++failures, e);
    } finally {
      clearTimeout(limit);
      running = undefined;
      plan(next);
    }
  }
  void once();
  return {
    stop() { stopped = true; clearTimeout(timer); running?.abort(); },
    pause() { paused = true; clearTimeout(timer); running?.abort(PAUSED); },
    resume() { if (paused) { paused = false; plan(0); } },
  };
}

// --- The browser listens ------------------------------------------------------------------------------------------
const TOPICS = ["ai_job", "bundle", "calendar", "capture", "case", "document", "email", "folder", "intake", "job", "legal_change", "live", "matter", "meeting", "notification", "source", "sync"];

/** One stream at a time. The browser reopens a dropped stream itself, but gives up when the server refuses it, so this carries on from there. */
export function listen({ probe, onState, onEvents, onRecovered }: Report & { probe: () => Promise<unknown> }) {
  let source: EventSource | undefined;
  let failures = 0;
  let missed = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let stopped = false;
  let paused = false;

  function open() {
    if (stopped || paused) return;
    source?.close();
    const mine = (source = new EventSource("/api/v1/events"));
    let errors = 0;
    mine.onopen = () => {
      errors = 0;
      onState("online");
      if (missed) onRecovered();
      failures = 0;
      missed = false;
    };
    mine.onerror = () => {
      if (stopped || paused || mine !== source) return;
      if (mine.readyState === 2) void refused();
      else if (++errors > 1) { missed = true; onState("unreachable"); }
    };
    for (const topic of TOPICS)
      mine.addEventListener(topic, (e) => {
        let data = {};
        try { data = JSON.parse((e as MessageEvent<string>).data) as object; } catch { /* An event without detail still counts. */ }
        onEvents([{ id: Number((e as MessageEvent).lastEventId) || 0, topic, data }]);
      });
  }
  async function refused() {
    missed = true;
    let problem: unknown;
    try { await probe(); } catch (e) { problem = e; }
    if (stopped || paused) return;
    if (ended(problem)) { stopped = true; return; }
    if (problem) onState(stateOf(problem));
    clearTimeout(timer);
    timer = setTimeout(open, backoff(++failures, problem));
  }
  open();
  return {
    stop() { stopped = true; clearTimeout(timer); source?.close(); },
    pause() { paused = true; missed = true; clearTimeout(timer); source?.close(); },
    resume() { if (paused) { paused = false; open(); } },
  };
}

// --- What to refresh ----------------------------------------------------------------------------------------------
// The first part of each address that an event can change. An event that is not listed here refreshes everything on screen.
const PARTS: Record<string, string> = {
  notification: "notifications my-day",
  live: "meetings",
  sync: "integrations ops calendars calendar",
  calendar: "calendar calendar-changes calendar-events calendars calendar-syncs calendar-conflicts my-day meetings",
  folder: "folders matters sources",
  case: "matters folders sources meetings chronology allegations participants",
  intake: "intake my-day sources source-versions",
};
const WORK = "ops ai integrations";
const PARTS_OF_WORK: [string, string][] = [
  ["sync.", "integrations ops sources documents folder-roots intake calendar calendar-events calendars meetings my-day"],
  ["calendar.", "ops calendar calendar-changes calendar-events calendars calendar-syncs calendar-conflicts my-day meetings"],
  ["folder.", "ops folders matters sources"],
  ["case.", "ops matters folders sources"],
  ["hearing.", "ops meetings hearings matters"],
  ["notify.", "ops notifications my-day"],
  ["ops.", "ops"],
];
function parts(e: LiveEvent): string | null {
  if (e.topic === "ai_job") return e.data.status === "queued" || e.data.status === "running" ? "ai my-day" : null;
  if (e.topic !== "job") return PARTS[e.topic] ?? null;
  if (e.data.status === "queued" || e.data.status === "running") return WORK;
  return PARTS_OF_WORK.find(([kind]) => String(e.data.kind ?? "").startsWith(kind))?.[1] ?? null;
}
/** Says whether what is shown from an address may have changed. */
export function affected(events: LiveEvent[]): (path: string) => boolean {
  const all = events.map(parts);
  if (all.includes(null)) return () => true;
  const hit = new Set(all.flatMap((x) => x!.split(" ")));
  return (path) => hit.has(path.split("/")[1] ?? "");
}

const GATHER = 400;
const APART = 2_000;
/** Gathers events, so that a burst costs one refresh every two seconds at most. */
export function refresher(cache: QueryClient) {
  let waiting: LiveEvent[] = [];
  let everything = false;
  let last = -Infinity;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const run = () => {
    timer = undefined;
    last = Date.now();
    const match = affected(waiting);
    void cache.invalidateQueries(everything ? { refetchType: "active" } : { refetchType: "active", predicate: (q) => match(String(q.queryKey[0])) });
    waiting = [];
    everything = false;
  };
  const plan = (ms: number) => void (timer ??= setTimeout(run, Math.max(ms, last + APART - Date.now())));
  return {
    events(e: LiveEvent[]) { waiting.push(...e); plan(GATHER); },
    /** After a break anything may have changed. Computers that return together ask at slightly different moments. */
    all() { everything = true; plan(GATHER + 1_500 * Math.random()); },
    stop() { clearTimeout(timer); },
  };
}
