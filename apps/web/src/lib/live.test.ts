import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { affected, listen, poll, refresher, type Ask, type State } from "./live";

beforeEach(() => { vi.useFakeTimers(); vi.spyOn(Math, "random").mockReturnValue(0.5); });
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms);
const reply = (cursor: number, ...events: { topic: string }[]) => ({ cursor, events: events.map((e, n) => ({ id: n, data: {}, ...e })) });
function start(ask: Ask) {
  const seen = { states: [] as State[], events: [] as string[], recovered: 0 };
  const p = poll({ ask, onState: (s) => { if (seen.states.at(-1) !== s) seen.states.push(s); }, onEvents: (e) => seen.events.push(...e.map((x) => x.topic)), onRecovered: () => seen.recovered++ });
  return { ...p, seen };
}
const fail = (status: number, retryAfter?: number) => new ApiError(status, status ? "busy" : "offline", "x", {}, "", retryAfter);

it("never has two polls in flight, however slow the server is", async () => {
  let open = 0, most = 0, calls = 0;
  const p = start(async () => { calls++; most = Math.max(most, ++open); await new Promise((r) => setTimeout(r, 12_000)); open--; return reply(1); });
  await wait(60_000);
  expect(most).toBe(1);
  expect(calls).toBe(4);
  p.stop();
});

it("waits five seconds after each answer", async () => {
  const ask = vi.fn(async () => reply(1));
  const p = start(ask);
  await wait(0);
  expect(ask).toHaveBeenCalledTimes(1);
  await wait(4_900);
  expect(ask).toHaveBeenCalledTimes(1);
  await wait(200);
  expect(ask).toHaveBeenCalledTimes(2);
  p.stop();
});

it("keeps the newest cursor and passes events on once", async () => {
  const cursors: (number | undefined)[] = [];
  const answers = [reply(7, { topic: "old" }), reply(9, { topic: "job" }), reply(3), reply(9)];
  const p = start(async (cursor) => { cursors.push(cursor); return answers[cursors.length - 1] ?? reply(9); });
  await wait(15_100);
  expect(cursors).toEqual([undefined, 7, 9, 9]);
  expect(p.seen.events).toEqual(["job"]);
  p.stop();
});

it("backs off 10, 20, 40, then 60 seconds, and returns to five after success", async () => {
  let broken = true;
  const at: number[] = [], t0 = Date.now();
  const p = start(async () => { at.push(Math.round((Date.now() - t0) / 1000)); if (broken) throw fail(0); return reply(1); });
  await wait(195_000);
  expect(at).toEqual([0, 10, 30, 70, 130, 190]);
  broken = false;
  await wait(60_000);
  expect(at.slice(6)).toEqual([250, 255]);
  expect(p.seen.recovered).toBe(1);
  expect(p.seen.states.at(-1)).toBe("online");
  p.stop();
});

it("spreads retries and honours Retry-After", async () => {
  const at: number[] = [], t0 = Date.now();
  vi.mocked(Math.random).mockReturnValue(1);
  const p = start(async () => { at.push(Date.now() - t0); throw fail(503, at.length === 1 ? undefined : 90); });
  await wait(12_100);
  expect(at).toEqual([0, 12_000]);
  expect(p.seen.states).toEqual(["busy"]);
  await wait(89_000);
  expect(at.length).toBe(2);
  await wait(20_000);
  expect(at.length).toBe(3);
  p.stop();
});

it("stops for good when the session has ended", async () => {
  const ask = vi.fn(async () => { throw fail(401); });
  start(ask);
  await wait(300_000);
  expect(ask).toHaveBeenCalledTimes(1);
});

it("cancels the request on stop and says nothing afterwards", async () => {
  let signal: AbortSignal | undefined;
  const p = start((_, s) => { signal = s; return new Promise((_ok, no) => s.addEventListener("abort", () => no(new DOMException("x", "AbortError")))); });
  await wait(100);
  p.stop();
  await wait(60_000);
  expect(signal?.aborted).toBe(true);
  expect(p.seen.states).toEqual([]);
});

it("gives up on an answer that never comes", async () => {
  const ask = vi.fn<Ask>((_, s) => new Promise((_ok, no) => s.addEventListener("abort", () => no(new DOMException("x", "AbortError")))));
  const p = start(ask);
  await wait(20_100);
  expect(p.seen.states).toEqual(["unreachable"]);
  await wait(10_000);
  expect(ask).toHaveBeenCalledTimes(2);
  p.stop();
});

it("pauses without internet and asks at once when it returns", async () => {
  const ask = vi.fn(async () => reply(1));
  const p = start(ask);
  await wait(100);
  p.pause();
  await wait(60_000);
  expect(ask).toHaveBeenCalledTimes(1);
  p.resume();
  p.resume();
  await wait(100);
  expect(ask).toHaveBeenCalledTimes(2);
  p.stop();
});

it("a break shorter than a request is not taken for a failure", async () => {
  const ask = vi.fn<Ask>((_, s) => new Promise((ok, no) => { setTimeout(() => ok(reply(1)), 1_000); s.addEventListener("abort", () => no(new DOMException("x", "AbortError"))); }));
  const p = start(ask);
  await wait(100);
  p.pause();
  p.resume();
  await wait(1_100);
  expect(ask).toHaveBeenCalledTimes(2);
  expect(p.seen.states).toEqual(["online"]);
  p.stop();
});

it("two mounts, as in Strict Mode, leave one poll running", async () => {
  const ask = vi.fn(async () => reply(1));
  start(ask).stop();
  const p = start(ask);
  await wait(10_100);
  expect(ask.mock.calls.length).toBeLessThanOrEqual(4);
  const before = ask.mock.calls.length;
  await wait(5_000);
  expect(ask.mock.calls.length).toBe(before + 1);
  p.stop();
});

// --- Browser stream --------------------------------------------------------------------------------------------
class Stream extends EventTarget {
  static all: Stream[] = [];
  readyState = 0;
  onopen?: () => void;
  onerror?: () => void;
  constructor(readonly url: string) { super(); Stream.all.push(this); }
  close() { this.readyState = 2; }
  open() { this.readyState = 1; this.onopen?.(); }
  fail(closed: boolean) { this.readyState = closed ? 2 : 0; this.onerror?.(); }
  say(topic: string, data = {}) { this.dispatchEvent(new MessageEvent(topic, { data: JSON.stringify(data) })); }
}
function stream(probe: () => Promise<unknown> = async () => ({})) {
  Stream.all = [];
  vi.stubGlobal("EventSource", Stream);
  const seen = { states: [] as State[], events: [] as string[], recovered: 0 };
  const l = listen({ probe, onState: (s) => { if (seen.states.at(-1) !== s) seen.states.push(s); }, onEvents: (e) => seen.events.push(...e.map((x) => x.topic)), onRecovered: () => seen.recovered++ });
  return { ...l, seen };
}

it("reopens a stream that the server closed, slowly, with one stream at a time", async () => {
  const s = stream(async () => { throw fail(503); });
  Stream.all[0]!.open();
  Stream.all[0]!.fail(true);
  await wait(9_000);
  expect(Stream.all.length).toBe(1);
  await wait(2_000);
  expect(Stream.all.length).toBe(2);
  expect(s.seen.states.at(-1)).toBe("busy");
  Stream.all[1]!.open();
  await wait(3_000);
  expect(s.seen.states.at(-1)).toBe("online");
  expect(s.seen.recovered).toBe(1);
  expect(Stream.all.filter((x) => x.readyState !== 2).length).toBe(1);
  s.stop();
  expect(Stream.all.every((x) => x.readyState === 2)).toBe(true);
});

it("does not mind one dropped stream that the browser reconnects itself", async () => {
  const s = stream();
  Stream.all[0]!.open();
  Stream.all[0]!.fail(false);
  Stream.all[0]!.open();
  await wait(60_000);
  expect(Stream.all.length).toBe(1);
  expect(s.seen.states).toEqual(["online"]);
  s.stop();
});

it("does not reopen after the session has ended", async () => {
  stream(async () => { throw fail(401); });
  Stream.all[0]!.fail(true);
  await wait(200_000);
  expect(Stream.all.length).toBe(1);
});

it("passes each event on once", () => {
  const s = stream();
  Stream.all[0]!.say("job", { kind: "sync.gmail", status: "running" });
  expect(s.seen.events).toEqual(["job"]);
  s.stop();
});

// --- Refreshing -------------------------------------------------------------------------------------------------
it("refreshes only what an event can change, and everything when it is not known", () => {
  const hit = (topic: string, data: Record<string, unknown>, path: string) => affected([{ id: 1, topic, data }])(path);
  expect(hit("notification", {}, "/notifications")).toBe(true);
  expect(hit("notification", {}, "/clients")).toBe(false);
  expect(hit("job", { kind: "sync.gmail", status: "running" }, "/ops/jobs")).toBe(true);
  expect(hit("job", { kind: "sync.gmail", status: "running" }, "/matters/{id}")).toBe(false);
  expect(hit("job", { kind: "document.publish", status: "succeeded" }, "/documents/{id}/exports")).toBe(true);
  expect(hit("folder", {}, "/folders")).toBe(true);
  expect(hit("case", {}, "/matters/{id}/register")).toBe(true);
  expect(hit("job", { kind: "hearing.write", status: "succeeded" }, "/meetings/{id}/script")).toBe(true);
  expect(hit("job", { kind: "case.read", status: "succeeded" }, "/time")).toBe(false);
  expect(hit("live", {}, "/meetings/{id}/live")).toBe(true);
  expect(hit("something_new", {}, "/anything")).toBe(true);
});

it("gathers a burst into few refreshes, without waiting for it to end", async () => {
  const cache = new QueryClient();
  const spy = vi.spyOn(cache, "invalidateQueries").mockResolvedValue();
  const r = refresher(cache);
  for (let n = 0; n < 50; n++) { r.events([{ id: n, topic: "source", data: {} }]); await wait(100); }
  expect(spy.mock.calls.length).toBeGreaterThanOrEqual(2);
  expect(spy.mock.calls.length).toBeLessThanOrEqual(4);
  r.stop();
  const before = spy.mock.calls.length;
  await wait(10_000);
  expect(spy.mock.calls.length).toBe(before);
});
