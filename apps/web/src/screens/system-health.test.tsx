import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import { ApiError } from "@/lib/api";
import { client as shared, ToastProvider, useToast } from "@/lib/data";
import { HealthPanel, runs, type Health } from "./system-health";

const now = Date.parse("2026-01-15T12:00:00Z") / 1000;
const pool = { service: "api", process: 7, at: now, state: "healthy", stale: false, size: 8, max_overflow: 8, capacity: 16, in_use: 3, idle: 5, remaining: 13, overflow: 0, waiting: 0, recent_peak: 4, peak: 9, checkouts: 1200, checkins: 1197, timeouts: 0, last_timeout_at: null, invalidated: 1, connect_failures: 0, opened: 8, nested: 0, longest_active_ms: 20, longest_hold_ms: 1500, longest_wait_ms: 12 };
const service = { name: "ollama", state: "ready", checked_at: now, last_ok_at: now, last_failure_at: null, recovered_at: null, last_outage_s: null, ms: 9, observed: "", since: null };
const base: Health = {
  available: true, now, interval: 15, check_every: 30, expected: ["api", "worker"], thresholds: { elevated: 60, high: 85 }, pools: [pool], missing: [], services: [service], incidents: [],
  history: { range: "1h", step: 60, from: now - 180, to: now, services: { api: [{ at: now - 180, percent: 20, timeouts: 0 }, { at: now - 120, percent: null, timeouts: 0 }, { at: now - 60, percent: 100, timeouts: 3 }, { at: now, percent: 30, timeouts: 0 }] } },
};
const show = (h: Partial<Health> = {}, onRange = vi.fn()) => { render(<HealthPanel health={{ ...base, ...h }} range="1h" onRange={onRange} />); return onRange; };

test("shows real use of each pool, with every count in the details", async () => {
  show();
  expect(screen.getByText("3 of 16 in use")).toBeVisible();
  expect(screen.getByText("Healthy")).toBeVisible();
  await userEvent.click(screen.getByText("API details"));
  for (const text of ["1,200", "1,197", "1.5 seconds", "8 kept open, up to 8 more when busy"]) expect(screen.getByText(text)).toBeVisible();
});

test.each([["elevated", "Elevated use"], ["high", "High use"], ["exhausted", "Exhausted"], ["stale", "Out of date"]])("names the state %s in words", (state, words) => {
  show({ pools: [{ ...pool, state, stale: state === "stale" }] });
  expect(screen.getByText(words)).toBeVisible();
});

test("a process that does not report is unavailable, not healthy", () => {
  show({ missing: ["worker"] });
  expect(within(screen.getByRole("listitem", { name: "CPU worker" })).getByText("Unavailable")).toBeVisible();
});

test("without the record it says so, and still shows this server's own pool", () => {
  show({ available: false, services: [], history: { ...base.history, services: {} } });
  expect(screen.getByText(/history cannot be read/i)).toBeVisible();
  expect(screen.getByText("3 of 16 in use")).toBeVisible();
});

test("missing time breaks the line and is never drawn as zero", () => {
  expect(runs(base.history.services.api!)).toEqual([[base.history.services.api![0]], base.history.services.api!.slice(2)]);
  show();
  expect(screen.getByRole("img", { name: /API.*highest 100%.*1 of 4 periods have no record/i })).toBeInTheDocument();
});

test("the range can be changed, and the figures are also in a table", async () => {
  const change = show();
  await userEvent.click(screen.getByRole("button", { name: "24 hours" }));
  expect(change).toHaveBeenCalledWith("24h");
  await userEvent.click(screen.getByText("Show the figures in a table"));
  expect(screen.getByRole("cell", { name: "No record" })).toBeVisible();
  expect(screen.getByRole("cell", { name: /100%, 3 gave up/ })).toBeVisible();
});

test("an incident says what was seen, how long it lasted and its reference, and claims no cause", () => {
  show({ incidents: [{ id: "a", ref: "abc123def456", component: "database", severity: "serious", observed: "PostgreSQL did not answer", started_at: now - 600, ended_at: now - 480, duration_s: 120 }, { id: "b", ref: "fff", component: "pool:api", severity: "serious", observed: "Every database connection was in use", started_at: now - 60, ended_at: null, duration_s: null }] });
  expect(screen.getByText("PostgreSQL did not answer")).toBeVisible();
  expect(screen.getByText(/over after 2 min/)).toBeVisible();
  expect(screen.getByText("Not over yet")).toBeVisible();
  expect(screen.getByText(/abc123def456/)).toBeVisible();
  expect(screen.queryByText(/caused|root cause|because/i)).toBeNull();
});

test("a service that failed shows since when", () => {
  show({ services: [{ ...service, state: "unavailable", observed: "Ollama did not answer", since: now - 300, last_failure_at: now }] });
  const row = screen.getByRole("row", { name: /Local AI/ });
  expect(within(row).getByText("Not answering")).toBeVisible();
  expect(within(row).getByText(/Since/)).toBeVisible();
});

test("the same message is not stacked", async () => {
  const Say = () => { const t = useToast(); return <button onClick={() => t("Stratum is busy", true)}>Say</button>; };
  render(<QueryClientProvider client={new QueryClient()}><ToastProvider><Say /></ToastProvider></QueryClientProvider>);
  for (let n = 0; n < 3; n++) await userEvent.click(screen.getByText("Say"));
  expect(screen.getAllByText("Stratum is busy")).toHaveLength(1);
});

test("reads are repeated after a temporary error, no sooner than the server asks; changes never are", () => {
  const { queries, mutations } = shared.getDefaultOptions();
  const busy = new ApiError(503, "busy", "x", {}, "", 7);
  const retry = queries!.retry as (n: number, e: Error) => boolean, delay = queries!.retryDelay as (n: number, e: Error) => number;
  expect([retry(0, busy), retry(2, busy), retry(0, new ApiError(500, "e", "x")), retry(0, new ApiError(404, "e", "x"))]).toEqual([true, false, false, false]);
  expect(delay(0, busy)).toBe(7000);
  expect(mutations!.retry).toBeUndefined();
});
