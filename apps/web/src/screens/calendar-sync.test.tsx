import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, test, vi } from "vitest";
import { ToastProvider } from "@/lib/data";
import { CalendarSync } from "./calendar-sync";

vi.mock("@/lib/data", async (real) => ({ ...(await real<object>()), useSession: () => ({ owner: true, canWrite: true }) }));

const busy = { title: false, location: false, description: false, link: false, include_private: false, include_free: false, include_declined: false };
const rules = { to_second: busy, to_first: { ...busy, title: true }, every_minutes: 2, ahead_days: 180, delete_copies: true };
const sync = { id: "s", version: 3, first: { id: "g", name: "Test A", account: "a@example.com", provider: "google" }, second: { id: "o", name: "Test B", account: "b@example.com", provider: "microsoft" }, state: "draft", held_reason: null, rules, approved_rules: null, approved_until: null, tried: false, awaiting: 0, copies: 0, conflicts: 0, last_success_at: null, last_error: null, next_run_at: null };
const calendar = (id: string, name: string) => ({ id, name, is_test: true, is_read: true, missing_since: null });
const approval = { id: "ap", version: 1, action: "calendar.remove_copies", target_id: "s", status: "pending", payload_hash: "f".repeat(64), expires_at: "2027-01-02T09:00:00Z", summary: { copies_to_delete: ["Busy, 5 January 2027, 09:00 to 10:00 London time, in Test B"] } };
let replies: Record<string, unknown>;
const sent: { method: string; url: string; body: unknown }[] = [];
beforeEach(() => {
  sent.length = 0;
  replies = { "/calendar-syncs": [sync], "/calendars": [calendar("g", "Test A"), calendar("o", "Test B")], "/calendar-writing": { mode: "test" }, "/calendar-conflicts": [], "/calendar-syncs/s/runs": [], "/calendar-syncs/s/remove-copies": approval };
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input instanceof Request ? input.url : input).replace(/.*\/api\/v1/, ""); const method = init?.method ?? "GET";
    if (method !== "GET") sent.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : null });
    return new Response(JSON.stringify(replies[url] ?? {}), { status: 200, headers: { "content-type": "application/json" } });
  });
});
const show = () => render(<MemoryRouter><QueryClientProvider client={new QueryClient()}><ToastProvider><CalendarSync /></ToastProvider></QueryClientProvider></MemoryRouter>);

test("rules can be approved only after a trial run of them", async () => {
  show();
  expect(await screen.findByRole("button", { name: "Review and approve" })).toBeDisabled();
  expect(screen.getByText("Shows the time and the word Busy")).toBeVisible();
  expect(screen.getByText("Shows the time, title")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Trial run" }));
  expect(sent).toEqual([{ method: "POST", url: "/calendar-syncs/s/trial", body: {} }]);
});

test("a new pair starts with Busy only in both directions", async () => {
  replies["/calendar-syncs"] = [];
  show();
  await userEvent.click(await screen.findByRole("button", { name: "Add two calendars" }));
  const box = within(screen.getByRole("dialog"));
  await userEvent.selectOptions(box.getByLabelText("First calendar"), "g");
  await userEvent.selectOptions(box.getByLabelText("Second calendar"), "o");
  await userEvent.click(box.getByRole("button", { name: "Save" }));
  expect(sent[0]?.body).toEqual({ first_calendar_id: "g", second_calendar_id: "o", rules: { ...rules, to_first: busy } });
});

test("one direction hides the choices of the other and sends none for it", async () => {
  show();
  await userEvent.click(await screen.findByRole("button", { name: "Change rules" }));
  const box = within(screen.getByRole("dialog"));
  await userEvent.selectOptions(box.getByLabelText("Direction"), "to_first");
  expect(box.queryByLabelText(/on copies in Test B/)).toBeNull();
  await userEvent.click(box.getByRole("button", { name: "Save rules" }));
  expect(sent[0]?.body).toEqual({ rules: { ...rules, to_second: null } });
});

test("many deletions are listed, and nothing goes before they are approved", async () => {
  replies["/calendar-syncs"] = [{ ...sync, state: "held", held_reason: "6 copies would be deleted at once.", awaiting: 6, copies: 8 }];
  show();
  await userEvent.click(await screen.findByRole("button", { name: "Look at the 6 copies" }));
  const box = within(await screen.findByRole("dialog"));
  expect(box.getByText(/5 January 2027/)).toBeVisible();
  expect(sent.map((x) => x.url)).toEqual(["/calendar-syncs/s/remove-copies"]);
  await userEvent.click(box.getByRole("button", { name: "Approve and delete the copies" }));
  expect(sent.map((x) => x.url)).toEqual(["/calendar-syncs/s/remove-copies", "/approvals/ap/decide", "/approvals/ap/execute"]);
});

test("a copy that was changed by hand offers both ways out", async () => {
  replies["/calendar-conflicts"] = [{ id: "c", created_at: "2026-12-29T09:00:00Z", sync_id: "s", kind: "copy_changed", open: true, choice: null, choices: ["restore", "keep"], calendar: "Test B", original: "Dentist, 5 January 2027", copy: "Mine, 5 January 2027" }];
  show();
  expect(await screen.findByText("You changed a copy")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Restore the copy" }));
  expect(sent[0]).toEqual({ method: "POST", url: "/calendar-conflicts/c/settle", body: { choice: "restore" } });
});
