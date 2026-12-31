import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, test, vi } from "vitest";
import { ToastProvider } from "@/lib/data";
import { MyDay } from "./my-day";

vi.mock("@/lib/data", async (real) => ({ ...(await real<object>()), useSession: () => ({ owner: true, canWrite: true, me: { preferences: {} } }) }));
vi.mock("./captures", () => ({ Captures: () => null }));

const day = { date: "2027-01-05", agenda: [], priorities: [], waiting: [], drafts: [], commitments: [], new_intake: 0, pending_approvals: 0 };
const event = { kind: "event", id: "e", title: "Dentist", starts_at: "2027-01-06T09:00:00Z", ends_at: "2027-01-06T10:00:00Z", all_day: false, join_url: null };
let replies: Record<string, unknown>;
beforeEach(() => {
  replies = { "/my-day": day };
  vi.stubGlobal("fetch", async (input: RequestInfo | URL) => new Response(JSON.stringify(replies[String(input).replace(/.*\/api\/v1/, "").split("?")[0]] ?? {}), { status: 200, headers: { "content-type": "application/json" } }));
});
const show = () => render(<MemoryRouter><QueryClientProvider client={new QueryClient()}><ToastProvider><MyDay /></ToastProvider></QueryClientProvider></MemoryRouter>);

test("tomorrow, clashes and unprepared meetings are listed", async () => {
  replies["/my-day"] = { ...day, tomorrow: [event], clashes: [{ title: "Dentist and Review", starts_at: "2027-01-06T09:30:00Z", ends_at: "2027-01-06T09:45:00Z", both: [] }], to_prepare: [{ kind: "meeting", id: "m", title: "Review", starts_at: "2027-01-06T09:30:00Z", basis: "No preparation yet" }] };
  show();
  expect(await screen.findByRole("heading", { name: "Tomorrow" })).toBeVisible();
  expect(screen.getByRole("link", { name: "Dentist" })).toHaveAttribute("href", expect.stringMatching(/^\/calendar\?view=day&day=/));
  expect(screen.getByText("Dentist and Review, 6 Jan 2027 09:30–09:45")).toBeVisible();
  expect(screen.getByText("No preparation yet")).toBeVisible();
});

test("a reply from an older server still shows the day", async () => {
  show();
  expect(await screen.findByText(/Nothing is scheduled/)).toBeVisible();
  expect(screen.queryByRole("heading", { name: "Tomorrow" })).toBeNull();
});

test("the week shows the time of each thing", async () => {
  replies["/my-day/week"] = { start: "2027-01-04", days: [{ date: "2027-07-05", items: [{ kind: "meeting", id: "m", title: "Review", at: "2027-07-05T09:30:00Z", all_day: false, continues: false }, { kind: "event", id: "h", title: "Holiday", at: "2027-07-04T23:00:00Z", all_day: true, continues: false }, { kind: "event", id: "n", title: "Night", at: "2027-07-04T21:00:00Z", all_day: false, continues: true }, { kind: "deadline", id: "d", title: "Appeal", at: "2027-07-05T16:00:00Z" }] }] };
  show();
  await userEvent.click(await screen.findByRole("tab", { name: "Week" }));
  expect(await screen.findByText("10:30")).toBeVisible();
  for (const x of ["All day", "Continues", "Deadline 17:00"]) expect(screen.getByText(x)).toBeVisible();
});

test("what comes next stands first, with its script and the reading panel", async () => {
  const at = (minutes: number) => new Date(Date.now() + minutes * 60_000).toISOString();
  replies["/my-day"] = { ...day, agenda: [
    { ...event, id: "past", title: "Already over", starts_at: at(-90), ends_at: at(-30) },
    { kind: "meeting", id: "h", title: "Hearing, J Marsh", starts_at: at(25), ends_at: at(85), all_day: false, busy: true, status: "prepared", join_url: "https://example.com/call" },
  ] };
  replies["/hearings"] = { hearings: [{ meeting_id: "h", title: "Hearing, J Marsh", starts_at: at(25), state: "ready", proposals: 2 }], to_confirm: [] };
  show();
  const next = await screen.findByRole("region", { name: "Next" });
  expect(await within(next).findByText("Script ready")).toBeVisible();
  expect(within(next).getByText(/^In 2[45] min, at/)).toBeVisible();
  expect(within(next).getByRole("link", { name: "Join the call" })).toHaveAttribute("href", "https://example.com/call");
  expect(within(next).getByRole("button", { name: "Open private panel" })).toBeVisible();
  expect(screen.getByRole("link", { name: "2 suggested changes" })).toHaveAttribute("href", "/meetings/h?tab=script");
});

test("priorities are grouped by when they are due", async () => {
  const task = (id: string, due_at: string | null, overdue = false) => ({ kind: "task", id, version: 1, title: `Task ${id}`, due_at, priority: "normal", overdue });
  replies["/my-day"] = { ...day, priorities: [task("late", "2020-01-01T09:00:00Z", true), task("now", new Date().toISOString()), task("soon", "2099-01-01T09:00:00Z"), task("open", null)] };
  show();
  expect(await screen.findByRole("heading", { name: "Overdue (1)" })).toBeVisible();
  for (const x of ["Today (1)", "Coming up (1)", "Without a date (1)"]) expect(screen.getByRole("heading", { name: x })).toBeVisible();
  expect(screen.getByText(", 1 overdue")).toBeVisible();
});
