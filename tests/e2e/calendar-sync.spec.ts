import { AxeBuilder } from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { api, dialog, settled, toast } from "./helpers";

test("changes to calendars are off until the owner allows test calendars, and can be stopped at once", async ({ page }) => {
  await page.goto("/settings/calendar-sync");
  await expect(page.getByText("Switched off. Stratum changes no calendar")).toBeVisible();
  await expect(page.getByText(/First choose two test calendars/)).toBeVisible();
  await page.getByRole("button", { name: "Allow test calendars" }).click();
  await dialog(page).getByRole("button", { name: "Allow test calendars" }).click();
  await expect(page.getByText("Only test calendars can be changed")).toBeVisible();
  const google = ((await api(page, "GET", "/integrations")) as { provider: string; scope_sets: object }[]).find((p) => p.provider === "google")!;
  expect(Object.keys(google.scope_sets)).toContain("calendar_write");
  await page.getByRole("button", { name: "Switch off all changes" }).click();
  await toast(page, "No calendar is changed any more");
  expect(await api(page, "GET", "/calendar-writing")).toEqual({ mode: "off" });
});

// No provider can be reached in this test, so the replies about the two calendars are made up here.
const busy = { title: false, location: false, description: false, link: false, include_private: false, include_free: false, include_declined: false };
const rules = { to_second: { ...busy, title: true }, to_first: busy, every_minutes: 2, ahead_days: 180, delete_copies: true };
const sync = {
  id: "00000000-0000-4000-8000-000000000001", version: 1, first: { id: "00000000-0000-4000-8000-00000000000a", name: "Test Google", account: "rowan@example.com", provider: "google" }, second: { id: "00000000-0000-4000-8000-00000000000b", name: "Test Outlook", account: "rowan@home.example", provider: "microsoft" },
  state: "draft", held_reason: null, rules, approved_rules: null, approved_until: null, tried: true, awaiting: 0, copies: 0, conflicts: 1, last_success_at: null, last_error: null, next_run_at: null,
};
const run = {
  id: "00000000-0000-4000-8000-0000000000c1", created_at: "2026-12-29T18:00:00Z", status: "succeeded", is_trial: true, error: null, counts: { create: 2, "left out (private)": 1 },
  steps: [{ action: "create", way: "to_second", why: null, title: "Dentist", when: "5 January 2027, 09:00 to 10:00 London time", copy_says: "Dentist" }, { action: "create", way: "to_first", why: null, title: "Football practice", when: "6 January 2027, 18:00 to 19:00 London time", copy_says: "Busy" }],
};
const conflict = { id: "00000000-0000-4000-8000-0000000000d1", created_at: "2026-12-29T18:00:00Z", sync_id: sync.id, kind: "copy_changed", open: true, choice: null, choices: ["restore", "keep"], calendar: "Test Outlook", original: "Gym, 4 January 2027, 07:00 to 08:00 London time", copy: "Gym with Ada, 4 January 2027, 07:30 to 08:30 London time" };
async function pretend(page: Page) {
  await page.route("**/api/v1/calendar-syncs", (r) => r.fulfill({ json: [sync] }));
  await page.route("**/api/v1/calendar-syncs/*/runs", (r) => r.fulfill({ json: [run] }));
  await page.route("**/api/v1/calendar-conflicts", (r) => r.fulfill({ json: [conflict] }));
  await page.route("**/api/v1/calendars", (r) => r.fulfill({ json: [sync.first, sync.second].map((c) => ({ ...c, is_test: true, is_read: true, missing_since: null, access: "owner" })) }));
}

for (const width of [1280, 390])
  test(`a trial run, its rules and a decision are readable and accessible at ${width} pixels`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await pretend(page);
    await page.goto("/settings/calendar-sync");
    await settled(page);
    await expect(page.getByText("The copy says: Busy")).toBeVisible();
    await expect(page.getByText("You changed a copy")).toBeVisible();
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    await page.getByRole("button", { name: "Change rules" }).click();
    await expect(dialog(page).getByLabel(/Title: show it on copies in Test Outlook/)).toBeChecked();
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  });
