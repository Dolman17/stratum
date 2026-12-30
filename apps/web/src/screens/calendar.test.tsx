import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, test, vi } from "vitest";
import { ToastProvider } from "@/lib/data";
import { Calendar } from "./calendar";

const session = { owner: true, canWrite: true };
vi.mock("@/lib/data", async (real) => ({ ...(await real<object>()), useSession: () => session }));

const item = { kind: "event", id: "e", event_id: "e", title: "Dentist", starts_at: "2027-01-05T09:00:00Z", ends_at: "2027-01-05T10:00:00Z", all_day: false, first_day: "2027-01-05", last_day: "2027-01-05", status: "confirmed", availability: "busy", private: false, repeats: false, join_url: null, source: "google", calendar_id: "g", calendar: "Test A", client: null, matter_id: null, reference: null, attention: false };
const meeting = { ...item, kind: "meeting", id: "m", event_id: null, title: "Client review", source: "stratum", calendar_id: null, calendar: null, starts_at: "2027-01-05T09:30:00Z", ends_at: null, status: "planned" };
const event = {
  ...item, timezone: "Europe/London", location: "High Street", description: "Bring the form", organiser: null, attendees: [], my_response: null, account: "rowan@example.com", also_in: [], client_id: null, meeting_id: null, can_change: true, why_not: null,
  copies: [{ calendar: "Test B", source: "microsoft", state: "in_step", says: "Busy", problem: null, last_success_at: "2026-12-30T09:00:00Z" }],
};
const approval = { id: "ap", version: 1, action: "calendar.write", target_id: "e", status: "pending", payload_hash: "f".repeat(64), expires_at: "2027-01-02T09:00:00Z", summary: { calendar: "Test A", change: { title: { from: "Dentist", to: "Hygienist" } } } };
let replies: Record<string, unknown>;
const sent: { method: string; url: string; body: unknown }[] = [];
beforeEach(() => {
  sent.length = 0;
  session.owner = true;
  localStorage.clear();
  replies = { "/calendar/items": [item, meeting], "/calendar-events/e": event, "/calendar-changes": [], "/calendars": [{ id: "g", name: "Test A" }], "/calendar-writing/calendars": [{ id: "g", name: "Test A", source: "google", account: "rowan@example.com" }] };
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input instanceof Request ? input.url : input).replace(/.*\/api\/v1/, "").split("?")[0]; const method = init?.method ?? "GET";
    if (method !== "GET") sent.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : null });
    return new Response(JSON.stringify(method === "POST" && url === "/calendar-changes" ? approval : (replies[url] ?? {})), { status: 200, headers: { "content-type": "application/json" } });
  });
});
const show = (at = "/calendar?view=week&day=2027-01-05") => render(<MemoryRouter initialEntries={[at]}><QueryClientProvider client={new QueryClient()}><ToastProvider><Calendar /></ToastProvider></QueryClientProvider></MemoryRouter>);
const DENTIST = "Dentist, Tuesday 5 January 2027, 09:00 to 10:00, Test A, Google";

test.each(["month", "week", "day"])("the %s view names each event with its time and its provider", async (view) => {
  show(`/calendar?view=${view}&day=2027-01-05`);
  expect(await screen.findByRole("button", { name: DENTIST })).toBeVisible();
  expect(screen.getByRole("button", { name: "Client review, Tuesday 5 January 2027, 09:30, Stratum, meeting record" })).toBeVisible();
});

test("a calendar can be left out of the view and shown again", async () => {
  show();
  const choice = await screen.findByRole("button", { name: "Test A (Google)" });
  await userEvent.click(choice);
  expect(choice).toHaveAttribute("aria-pressed", "false");
  expect(screen.queryByRole("button", { name: DENTIST })).toBeNull();
  await userEvent.click(choice);
  expect(screen.getByRole("button", { name: DENTIST })).toBeVisible();
});

test("the details show the original, its copy and when it was last in step", async () => {
  show();
  await userEvent.click(await screen.findByRole("button", { name: DENTIST }));
  const box = within(screen.getByRole("dialog", { name: "Dentist" }));
  expect(await box.findByText("Test A, Google, rowan@example.com")).toBeVisible();
  expect(box.getByText("In step")).toBeVisible();
  expect(box.getByText("Says: Busy. Last synchronised 30 Dec 2026, 09:00.")).toBeVisible();
});

test("a change sends only what was changed, and is shown for approval before anything happens", async () => {
  show();
  await userEvent.click(await screen.findByRole("button", { name: DENTIST }));
  await userEvent.click(await screen.findByRole("button", { name: "Change" }));
  const title = within(screen.getByRole("dialog", { name: "Change event" })).getByLabelText("Title");
  await userEvent.clear(title);
  await userEvent.type(title, "Hygienist");
  await userEvent.click(screen.getByRole("button", { name: "Review the change" }));
  expect(await screen.findByRole("dialog", { name: "Approve this change" })).toBeVisible();
  expect(screen.getByText("Hygienist")).toBeVisible();
  expect(sent).toEqual([{ method: "POST", url: "/calendar-changes", body: { action: "change", event_id: "e", title: "Hygienist" } }]);
});

test("a whole-day change sends dates and no times", async () => {
  show();
  await userEvent.click(await screen.findByRole("button", { name: DENTIST }));
  await userEvent.click(await screen.findByRole("button", { name: "Change" }));
  await userEvent.click(screen.getByLabelText("All day"));
  await userEvent.click(screen.getByRole("button", { name: "Review the change" }));
  await screen.findByRole("dialog", { name: "Approve this change" });
  expect(sent[0]?.body).toEqual({ action: "change", event_id: "e", start_date: "2027-01-05", end_date: "2027-01-05" });
});

test("saving without a change sends nothing", async () => {
  show();
  await userEvent.click(await screen.findByRole("button", { name: DENTIST }));
  await userEvent.click(await screen.findByRole("button", { name: "Change" }));
  await userEvent.click(screen.getByRole("button", { name: "Review the change" }));
  expect(await screen.findByText("Nothing has changed")).toBeVisible();
  expect(sent).toEqual([]);
});

test("a new event is prepared for approval on the day in view", async () => {
  show("/calendar?view=day&day=2027-07-05");
  await userEvent.click(await screen.findByRole("button", { name: "New event" }));
  await userEvent.type(screen.getByLabelText("Title"), "Planning");
  await userEvent.click(screen.getByRole("button", { name: "Review the change" }));
  await screen.findByRole("dialog", { name: "Approve this change" });
  const body = sent[0]?.body as Record<string, string>;
  expect(body).toMatchObject({ action: "create", calendar_id: "g", title: "Planning", availability: "busy", private: false });
  expect(body.starts_at).toMatch(/^2027-07-05T/);
  expect(Date.parse(body.ends_at) - Date.parse(body.starts_at)).toBe(3_600_000);
  expect(body).not.toHaveProperty("all_day");
  expect(body).not.toHaveProperty("start_date");
});

test("an event that cannot be changed says why, and nothing offers to change it", async () => {
  replies["/calendar-events/e"] = { ...event, can_change: false, why_not: "Changing calendars is switched off" };
  replies["/calendar-writing/calendars"] = [];
  show();
  await userEvent.click(await screen.findByRole("button", { name: DENTIST }));
  expect(await screen.findByText(/You cannot change this event from here. Changing calendars is switched off/)).toBeVisible();
  for (const name of ["Change", "Delete", "New event"]) expect(screen.queryByRole("button", { name })).toBeNull();
});

test("a change that was not confirmed can be checked, and a failed one taken off the list", async () => {
  replies["/calendar-changes"] = [{ id: "u", created_at: "2026-12-30T09:00:00Z", action: "create", calendar_id: "g", title: "Planning", state: "uncertain", error: "No reply" }, { id: "f", created_at: "2026-12-30T09:00:00Z", action: "delete", calendar_id: "g", title: null, state: "failed", error: "The event was changed in the meantime. Nothing was written" }];
  show();
  expect(await screen.findByText("Not confirmed. It may have worked")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Check again" }));
  await userEvent.click(screen.getByRole("button", { name: "Take off the list" }));
  expect(sent.map((x) => x.url)).toEqual(["/calendar-changes/u/check", "/calendar-changes/f/dismiss"]);
});

test("someone who is not the owner is not asked about calendars they cannot see", async () => {
  session.owner = false;
  replies["/calendar/items"] = [{ ...item, calendar: null, calendar_id: null }];
  show();
  expect(await screen.findByRole("button", { name: "Dentist, Tuesday 5 January 2027, 09:00 to 10:00, Google" })).toBeVisible();
  expect(screen.queryByRole("button", { name: "New event" })).toBeNull();
});
