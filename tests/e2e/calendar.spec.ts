import { AxeBuilder } from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { api, dialog, settled } from "./helpers";

// No provider can be reached in this test, so the events are made up here.
const base = { kind: "event", all_day: false, status: "confirmed", availability: "busy", private: false, repeats: false, join_url: null, source: "google", calendar_id: "g", calendar: "Test Google", client: null, matter_id: null, reference: null, attention: false };
const at = (id: string, title: string, day: string, from: string, to: string, more = {}) => ({ ...base, id, event_id: id, title, starts_at: `${day}T${from}:00Z`, ends_at: `${day}T${to}:00Z`, first_day: day, last_day: day, ...more });
const outlook = { source: "microsoft", calendar_id: "o", calendar: "Test Outlook" };
const items = [
  at("h", "Half-term holiday", "2027-01-05", "00:00", "00:00", { all_day: true, last_day: "2027-01-07" }), at("a", "Dentist", "2027-01-05", "09:00", "10:00"), at("b", "Football practice with a long name that has to be cut", "2027-01-05", "09:30", "11:00", { ...outlook, status: "tentative" }),
  at("c", "Gym", "2027-01-06", "07:00", "08:00", { attention: true }), at("m", "Client review", "2027-01-07", "13:00", "14:00", { kind: "meeting", event_id: null, source: "stratum", calendar_id: null, calendar: null, status: "planned" }), at("d", "Train", "2027-01-07", "15:00", "17:00", { ...outlook, availability: "free" }),
];
const detail = { ...items[1], timezone: "Europe/London", location: "High Street", description: "Bring the form", organiser: null, attendees: [], my_response: null, account: "rowan@example.com", also_in: [], client_id: null, meeting_id: null, can_change: true, why_not: null, copies: [{ calendar: "Test Outlook", source: "microsoft", state: "decide", says: "Busy", problem: null, last_success_at: "2026-12-30T09:00:00Z" }] };
const approval = { id: "00000000-0000-4000-8000-0000000000e1", version: 1, action: "calendar.write", target_id: "a", status: "pending", payload_hash: "f".repeat(64), expires_at: "2027-01-05T09:00:00Z", summary: { calendar: "Test Google", change: { title: { from: "Dentist", to: "Hygienist" } }, guests_who_are_emailed: [] } };
async function pretend(page: Page) {
  await page.route("**/api/v1/calendar/items?*", (r) => r.fulfill({ json: items }));
  await page.route("**/api/v1/calendar-events/a", (r) => r.fulfill({ json: detail }));
  await page.route("**/api/v1/calendar-writing/calendars", (r) => r.fulfill({ json: [{ id: "g", name: "Test Google", account: "rowan@example.com", source: "google" }] }));
  await page.route("**/api/v1/calendar-changes", (r) => r.fulfill(r.request().method() === "POST" ? { status: 201, json: approval } : { json: [{ id: "u", created_at: "2026-12-30T09:00:00Z", action: "create", calendar_id: "g", title: "Planning", state: "uncertain", error: "The provider did not reply" }] }));
}
const theme = (page: Page, t: string) => page.addInitScript((x) => { localStorage.setItem("theme", x); new MutationObserver(() => { if (document.documentElement.dataset.theme !== x) document.documentElement.dataset.theme = x; }).observe(document, { attributes: true, subtree: true, attributeFilter: ["data-theme"] }); document.documentElement.dataset.theme = x; }, t);
const audit = async (page: Page) => expect((await new AxeBuilder({ page }).analyze()).violations.map((v) => `${v.id} ${v.nodes[0].target.join(" ")}`)).toEqual([]);

for (const t of ["dark", "light"])
  for (const view of ["month", "week", "day", "agenda"])
    test(`${view} view with events is accessible and fits each width in the ${t} theme`, async ({ page }) => {
      await theme(page, t);
      await pretend(page);
      for (const width of [1280, 390]) {
        await page.setViewportSize({ width, height: 900 });
        await page.goto(`/calendar?view=${view}&day=2027-01-05`);
        await settled(page);
        await expect(page.getByRole("button", { name: "Test Outlook (Microsoft)" })).toBeVisible();
        await audit(page);
        for (const w of [width, 1920, 1024, 820]) {
          await page.setViewportSize({ width: w, height: 900 });
          expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), `${w} pixels`).toBeLessThanOrEqual(0);
        }
      }
    });

test("the calendar works from the keyboard: open it, change the view, read an event and prepare a change", async ({ page }) => {
  await pretend(page);
  await page.goto("/");
  await settled(page);
  await page.keyboard.press("g");
  await page.keyboard.press("l");
  await expect(page.getByRole("heading", { name: "Calendar", level: 1 })).toBeVisible();
  await page.goto("/calendar?view=week&day=2027-01-05");
  await page.getByRole("tab", { name: "Week" }).focus();
  await page.keyboard.press("ArrowLeft");
  await expect(page).toHaveURL(/view=month/);
  await expect(page.getByRole("tab", { name: "Month" })).toBeFocused();
  const day = page.getByRole("button", { name: "Tuesday 5 January 2027, 3 events" });
  for (let i = 0; i < 40 && !(await day.evaluate((el) => el === document.activeElement)); i++) await page.keyboard.press("Tab");
  await expect(day).toBeFocused();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  const event = page.getByRole("button", { name: /^Dentist, Tuesday 5 January 2027, 09:00 to 10:00, Test Google, Google/ });
  await expect(event).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(dialog(page).getByText("Needs your decision")).toBeVisible();
  await audit(page);
  await dialog(page).getByRole("button", { name: "Change" }).focus();
  await page.keyboard.press("Enter");
  await expect(dialog(page).getByLabel("Title")).toBeFocused();
  await audit(page);
  await page.keyboard.press("Control+a");
  await page.keyboard.type("Hygienist");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog", { name: "Approve this change" })).toContainText("Your calendar has not changed yet");
  await audit(page);
  await page.keyboard.press("Escape");
  await expect(dialog(page)).toHaveCount(0);
  await expect(event).toBeFocused();
});

test("a planned meeting appears in the calendar and opens its record", async ({ page }) => {
  await page.goto("/calendar");
  const client = (await api(page, "GET", "/clients?limit=1")).items[0].id;
  const meeting = await api(page, "POST", "/meetings", { client_id: client, title: "Calendar check", starts_at: "2027-07-06T09:00:00Z", ends_at: "2027-07-06T10:00:00Z", meeting_type: "general" });
  await page.goto("/calendar?view=day&day=2027-07-06");
  await page.getByRole("button", { name: /^Calendar check, Tuesday 6 July 2027, 10:00 to 11:00, Stratum/ }).click();
  await dialog(page).getByRole("link", { name: "Open meeting record" }).click();
  await expect(page).toHaveURL(new RegExp(`/meetings/${meeting.id}`));
});
