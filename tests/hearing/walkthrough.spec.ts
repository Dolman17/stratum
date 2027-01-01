import { AxeBuilder } from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";

/** The chair's whole path. Dropbox and the local model are simulated; the database, jobs, scheduler and screens are real. */
const CONTROL = "http://127.0.0.1:9185/control";
let matter = "", client = "", meeting = "";

async function api(page: Page, method: string, path: string, data?: unknown) {
  const me = await (await page.request.get("/api/v1/auth/me")).json();
  const reply = await page.request.fetch(`/api/v1${path}`, { method, data, headers: { "X-CSRF-Token": me.csrf_token, "Idempotency-Key": crypto.randomUUID(), Origin: "http://localhost:5181" } });
  expect(reply.ok(), `${method} ${path}: ${reply.status()} ${await reply.text()}`).toBeTruthy();
  return reply.status() === 204 ? null : reply.json();
}
const shot = async (page: Page, name: string, fullPage = false) => {
  if (!process.env.SHOTS) return;
  mkdirSync(process.env.SHOTS, { recursive: true });
  await page.screenshot({ path: `${process.env.SHOTS}/${name}.png`, fullPage, animations: "disabled" });
};
const clean = async (page: Page) => expect.soft((await new AxeBuilder({ page }).analyze()).violations.map((v) => `${v.id}: ${v.nodes[0].html.slice(0, 160)}`)).toEqual([]);
const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
const put = (page: Page, name: string, text: string) => page.request.post(`${CONTROL}/put`, { data: { name, text } });
const sync = async (page: Page) => { const [f] = await api(page, "GET", `/folders?matter_id=${matter}`); await api(page, "POST", `/folders/${f.id}/sync`); };

// Each step continues the last one on the same server, and can also be run again by itself with -g.
test.beforeEach(async ({ page }) => {
  client = (await api(page, "GET", "/clients")).items[0].id;
  matter = (await api(page, "GET", "/matters?limit=100")).items.find((x: { title: string }) => x.title === "Stock released without a note")?.id ?? "";
  meeting = (await api(page, "GET", "/meetings?limit=100")).items.find((x: { title: string }) => x.title === "Disciplinary hearing, J Marsh")?.id ?? "";
});

test("a folder is linked once and every document is accounted for", async ({ page }) => {
  matter = (await api(page, "POST", "/matters", { client_id: client, type: "er_case", subtype: "disciplinary", title: "Stock released without a note" })).id;
  await api(page, "POST", "/allegations", { matter_id: matter, text: "Released two pallets of stock without a delivery note on 2 November 2026" });
  await api(page, "POST", "/participants", { matter_id: matter, name: "Jamie Marsh", role: "subject" });
  await page.goto(`/matters/${matter}?tab=documents`);
  await page.getByRole("button", { name: "Link Dropbox folder" }).click();
  const box = page.getByRole("dialog");
  for (const name of ["HR", "Alder Mill"]) await box.getByRole("button", { name, exact: true }).click();
  await expect(box.getByRole("button", { name: "Choose Stock case" })).toBeVisible();
  await clean(page);
  await shot(page, "01-choose-folder");
  await box.getByRole("button", { name: "Choose Stock case" }).click();
  await expect(box.getByText("/HR/Alder Mill/Stock case")).toBeVisible();
  await expect(box.getByText(/5 files in/)).toBeVisible();
  await shot(page, "02-check-before-linking");
  await box.getByRole("button", { name: "Link this folder" }).click();
  await expect(page.getByText("Up to date")).toBeVisible();
  const register = page.locator("section", { has: page.getByRole("heading", { name: "Document register" }) });
  await expect(register.getByText("4 of 5 documents were analysed")).toBeVisible();
  await register.getByText("1 document not fully read").click();
  await expect(register.getByText(/Photo original.raw/).first()).toBeVisible();
  await expect(page.getByText("UNRELATED SECRET")).toHaveCount(0);
  await clean(page);
  await shot(page, "03-document-register", true);
  await register.getByRole("button", { name: /^Preview/ }).first().click();
  await expect(register.getByRole("group", { name: "Source text" })).toBeVisible();
});

test("findings and answers come with their passage and wait for a decision", async ({ page }) => {
  await page.goto(`/matters/${matter}?tab=documents`);
  const found = page.locator("section", { has: page.getByRole("heading", { name: "Found in the documents, for you to decide" }) });
  await expect(found.getByText("J Marsh:").first()).toBeVisible();
  await found.getByRole("button", { name: /^E\d+|^P\d+/ }).first().click();
  await expect(page.getByRole("dialog").locator("mark")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByLabel("Your question").fill("How many pallets have a signed delivery note?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByText("The gate log records one pallet with a signed note")).toBeVisible({ timeout: 90_000 });
  await clean(page);
  await page.getByLabel("Your question").scrollIntoViewIfNeeded();
  await shot(page, "04-findings-and-answers");
});

test("which version of a policy applied is worked out, and only a real conflict is asked", async ({ page }) => {
  const at = (name: string, text: string) => page.request.post(`${CONTROL}/put`, { data: { name, text } });
  await at("Policies/Discipline policy - July 2026.txt", "Discipline policy. 2.1 Notes must be signed.");
  await at("Policies/Discipline policy - July 2026 (1).txt", "Discipline policy. 2.1 Notes must be signed.");
  await at("Policies/Discipline policy - May 2023.txt", "Discipline policy. 2.1 Notes may be signed.");
  await sync(page);
  const look = () => api(page, "GET", `/matters/${matter}/register`);
  await expect.poll(async () => (await look()).rows.filter((x: { title: string; classification: string; status: string }) => /Discipline/.test(x.title) && x.classification === "policy" && x.status === "analysed").length, { timeout: 90_000 }).toBe(3);
  await page.goto(`/matters/${matter}?tab=documents`);
  const line = page.getByText(/Stratum compared the dates/);
  await expect(line).toBeVisible({ timeout: 60_000 });
  await expect.poll(async () => (await look()).policies.rows.filter((x: { title: string }) => /Discipline/.test(x.title)).map((x: { state: string }) => x.state).sort().join(), { timeout: 60_000 }).toBe("applies,copy,replaced");
  await page.reload();
  await line.click();
  await expect(page.getByText(/before the events/).first()).toBeVisible();
  await expect(page.getByText(/confirm that this version applied/)).toHaveCount(0);
  await clean(page);
  await shot(page, "29-policies-worked-out");
});

test("a progress bar shows how far the reading is, and goes when it is done", async ({ page }) => {
  await page.request.post(`${CONTROL}/slow`, { data: { seconds: 3 } });
  await put(page, "Evidence/Yard handbook.txt", Array.from({ length: 120 }, (_, n) => `Paragraph ${n + 1}. ${"The yard was busy that day. ".repeat(30)}`).join("\n\n"));
  await page.goto(`/matters/${matter}?tab=documents`);
  await sync(page);
  const panel = page.getByRole("region", { name: "What the AI is doing" });
  await expect(panel.getByText(/Yard handbook.*, part [3-9] of \d+, with the local AI.*left at this pace/)).toBeVisible({ timeout: 90_000 });
  const now = Number(await panel.getByRole("progressbar", { name: "Reading the documents" }).getAttribute("aria-valuenow"));
  expect(now).toBeGreaterThan(0);
  expect(now).toBeLessThan(100);
  await clean(page);
  await shot(page, "35-progress");
  await page.setViewportSize({ width: 390, height: 844 });
  await fits(page);
  await page.request.post(`${CONTROL}/slow`, { data: { seconds: 0 } });
  await expect.poll(async () => (await api(page, "GET", `/matters/${matter}/ai-progress`)).active, { timeout: 90_000 }).toBe(false);
});

test("the scheduler prepares a confirmed hearing by itself", async ({ page }) => {
  await page.goto(`/matters/${matter}?tab=meetings`);
  const at = new Date(Date.now() + 5 * 3600_000).toISOString();
  meeting = (await api(page, "POST", "/meetings", { client_id: client, matter_id: matter, title: "Disciplinary hearing, J Marsh", starts_at: at, meeting_type: "hearing" })).id;
  await page.goto("/meetings");
  await expect(page.getByRole("heading", { name: "Are these hearings that you chair?" })).toBeVisible();
  await clean(page);
  await shot(page, "05-confirm-the-chair");
  await page.goto(`/meetings/${meeting}`);
  await page.getByRole("button", { name: /I chair (this hearing|it)/ }).click();
  await expect(page.getByText(/Script ready/).first()).toBeVisible({ timeout: 120_000 }); // No one presses Prepare now.
  await clean(page);
  await shot(page, "06-prepared-by-the-server", true);
  expect((await api(page, "GET", `/meetings/${meeting}/hearing`)).run.trigger).toBe("late");
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Hearings, next two weeks" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Disciplinary hearing, J Marsh" }).first()).toBeVisible();
  await clean(page);
  await shot(page, "34-my-day");
});

test("a reference opens the exact passage, also on a scanned page", async ({ page }) => {
  await page.goto(`/meetings/${meeting}?tab=script`);
  await expect(page.getByText("How do you explain the difference?")).toBeVisible();
  await shot(page, "07-script", true);
  await clean(page);
  const conflict = page.locator(".script-block", { hasText: "How do you explain the difference?" });
  const refs = conflict.getByRole("button", { name: /^E\d/ });
  await expect(refs).toHaveCount(2);
  await refs.nth(1).click();
  const box = page.getByRole("dialog");
  await expect(box.locator("mark")).toHaveText("one pallet left with a signed delivery note");
  await expect(box.getByText(/Read from a scan/)).toBeVisible();
  await box.getByRole("button", { name: "Show the page" }).click();
  await expect(box.locator(".evidence-box")).toBeVisible();
  const drawn = await box.locator("img").boundingBox(), mark = await box.locator(".evidence-box").boundingBox();
  expect((mark!.y - drawn!.y) / drawn!.height).toBeCloseTo(270 / 900, 1); // The third line of the made-up scan.
  await shot(page, "08-scanned-evidence");
});

test("the script is edited, and late evidence is only suggested", async ({ page }) => {
  await page.goto(`/meetings/${meeting}?tab=script`);
  await page.getByRole("button", { name: "Edit script" }).click();
  const part = page.getByRole("group", { name: "Circumstances to take into account" });
  await part.getByRole("button", { name: "Add a part" }).click();
  await part.getByRole("textbox", { name: /^Words of part/ }).last().fill("Had anybody shown you the delivery note system?");
  await clean(page);
  await shot(page, "09-edit-the-script");
  await page.getByRole("button", { name: "Save new version" }).click();
  await expect(page.getByRole("heading", { name: "Script, version 2" })).toBeVisible();
  await put(page, "Statements/Late statement.txt", "S Lund states: I signed the note for one pallet only. Also the till was short by 40 pounds.");
  await sync(page);
  await expect(page.getByRole("heading", { name: /suggested change/ })).toBeVisible({ timeout: 120_000 });
  await expect(page.getByText("Had anybody shown you the delivery note system?")).toBeVisible();
  await clean(page);
  await shot(page, "10-suggested-changes");
  await page.getByRole("button", { name: "Accept", exact: true }).first().click();
  await expect(page.getByRole("heading", { name: "Script, version 3" })).toBeVisible();
});

test("the case, its documents, wording for the unexpected and notes are at hand in the panel", async ({ page }) => {
  const people = (await api(page, "GET", `/participants?matter_id=${matter}`)).items as { name: string }[];
  if (!people.some((x) => x.name === "Lee Frost")) {
    await api(page, "POST", "/participants", { matter_id: matter, name: "Lee Frost", role: "companion", adjustments: "Needs a break every 45 minutes" });
    await api(page, "POST", "/chronology", { matter_id: matter, occurred_at: "2026-11-02T18:41:00Z", text: "One pallet left the yard with a signed note" });
  }
  await page.setViewportSize({ width: 460, height: 820 });
  await page.goto(`/panel?meeting=${meeting}`);
  const show = (name: string) => page.getByRole("group", { name: "What to show" }).getByRole("button", { name });
  await expect(page.getByRole("region", { name: "Script" })).toBeVisible();
  await page.keyboard.press("2");
  await expect(show("Case")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("listitem").filter({ hasText: "Released two pallets of stock without a delivery note on 2 November 2026" }).first()).toBeVisible();
  await expect(page.getByText("Needs a break every 45 minutes")).toBeVisible();
  await expect(page.getByText("One pallet left the yard with a signed note")).toBeVisible();
  await expect(page.getByText("You have not checked this yet").first()).toBeVisible(); // What AI found is never shown as settled.
  await clean(page);
  await fits(page);
  await shot(page, "29-panel-case");
  await page.getByRole("heading", { name: "Points in the evidence" }).evaluate((x) => x.scrollIntoView({ block: "start" }));
  await shot(page, "30-panel-points");
  await page.getByRole("button", { name: "Go to the questions" }).first().click();
  await expect(page.getByLabel("Go to section").locator("option:checked")).toHaveText(/Allegation 1/);
  await expect(page.locator("[aria-current=step]")).toBeFocused();
  await show("Evidence").click();
  await page.getByPlaceholder("Find E5, statement, policy").fill("statement j");
  await expect(page.getByText("1 document", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: /^E\d+, paragraph/ }).first().click();
  await expect(page.getByRole("region", { name: "Evidence" }).locator("mark")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByPlaceholder("Find E5, statement, policy").fill("");
  await clean(page);
  await fits(page);
  await shot(page, "31-panel-documents");
  await page.getByRole("button", { name: /^Read the whole text of E\d+/ }).first().click();
  await expect(page.getByRole("group", { name: /^Text of/ })).toBeVisible();
  await expect(page.locator("main a")).toHaveCount(0); // Nothing in the panel leads away from the hearing.
  await show("What if").click();
  await page.getByText("New evidence is brought up").click();
  await expect(page.getByText(/I have not seen this before/)).toBeVisible();
  await clean(page);
  await shot(page, "32-panel-what-if");
  await show("Script").click();
  await page.getByRole("button", { name: "Flag", exact: true }).click();
  await show("Notes").click();
  await expect(page.getByText("Flagged.")).toBeVisible();
  await page.getByLabel("A note with the time").fill("Asked for the original gate log");
  await page.getByRole("button", { name: "Save note" }).click();
  await expect(page.getByText(/^\[.*\d\d:\d\d\] Asked for the original gate log/)).toBeVisible();
  await clean(page);
  await fits(page);
  await shot(page, "33-panel-notes");
  await page.setViewportSize({ width: 320, height: 640 });
  for (const name of ["Case", "Evidence", "What if", "Notes", "Script"]) { await show(name).click(); await fits(page); }
  // A large screen: everything at once, with the left third free for the call.
  for (const [width, height, name] of [[1264, 1000, "36-panel-wide-small"], [1776, 1352, "35-panel-wide"], [2560, 1352, "37-panel-full"]] as const) {
    await page.setViewportSize({ width, height });
    for (const region of ["Script", "Case", "Documents of this case", "What if", "Notes"]) await expect(page.getByRole("region", { name: region, exact: true })).toBeInViewport();
    await expect(page.locator("[aria-current=step]")).toBeInViewport(); // The chair's place survives the change of size.
    await page.getByRole("button", { name: /^E\d+, paragraph/ }).first().click();
    await expect(page.getByRole("region", { name: "Evidence", exact: true }).locator("mark")).toBeInViewport();
    await expect(page.getByRole("region", { name: "Documents of this case", exact: true })).toBeInViewport();
    await page.getByRole("button", { name: "Covered", exact: true }).click({ trial: true }); // No message lies over the buttons.
    await clean(page);
    await fits(page);
    await shot(page, name);
    await page.keyboard.press("Escape");
  }
  await expect(page.locator("main a")).toHaveCount(0);
  await page.waitForTimeout(700); // The flag is saved half a second after it is set.
});

test("the panel is read beside the call with the AI service stopped", async ({ page }) => {
  await page.request.post(`${CONTROL}/ai`, { data: { on: false } });
  await page.setViewportSize({ width: 460, height: 820 });
  await page.goto(`/panel?meeting=${meeting}`);
  await page.getByRole("button", { name: "Start", exact: true }).click();
  await expect(page.getByText("Under way")).toBeVisible();
  await clean(page);
  await fits(page);
  await shot(page, "11-panel");
  const script = page.getByRole("region", { name: "Script" });
  await page.getByLabel("Go to section").selectOption({ label: await page.getByLabel("Go to section").locator("option", { hasText: "Allegation 1" }).innerText() });
  const now = script.locator("[aria-current=step]");
  await expect(now).toBeFocused();
  // The evidence opens inside the panel and the script stays where it was.
  while (!(await now.getByRole("button", { name: /^E\d/ }).count())) await page.keyboard.press("ArrowDown");
  const place = await script.evaluate((x) => x.scrollTop);
  const words = await now.innerText();
  await page.keyboard.press("e");
  const evidence = page.getByRole("region", { name: "Evidence" });
  await expect(evidence.locator("mark")).toBeInViewport();
  await expect(now).toHaveText(words, { useInnerText: true });
  await clean(page);
  await shot(page, "12-panel-evidence");
  await page.keyboard.press("Escape");
  await expect(evidence).toHaveCount(0);
  expect(Math.abs((await script.evaluate((x) => x.scrollTop)) - place)).toBeLessThan(2);
  await expect(now).toBeFocused();
  await page.keyboard.press("f");
  await expect(now.getByText("Flagged")).toBeVisible();
  await page.getByRole("button", { name: "Larger text" }).click();
  await page.getByRole("button", { name: "Use the light theme" }).click();
  await expect(page.getByRole("button", { name: "Use the dark theme" })).toBeVisible();
  await clean(page);
  await shot(page, "13-panel-light");
  await page.waitForTimeout(1200); // Progress is saved half a second after the last change.
  await page.reload();
  await expect(now).toHaveText(new RegExp(words.split("\n").at(-1)!.slice(0, 20).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")), { useInnerText: true });
  await expect(now.getByText("Flagged")).toBeVisible();
  await page.getByRole("button", { name: "Use the dark theme" }).click();
  await page.setViewportSize({ width: 320, height: 640 });
  await fits(page);
  await page.setViewportSize({ width: 1200, height: 800 });
  await page.getByRole("button", { name: "Adjourn" }).click();
  await page.getByRole("button", { name: "Resume" }).click();
  await page.getByRole("button", { name: "Finish" }).click();
  await expect(page.getByText("Finished").first()).toBeVisible();
  expect(await api(page, "GET", `/meetings/${meeting}/recordings`)).toEqual([]); // Nothing was recorded.
  await page.request.post(`${CONTROL}/ai`, { data: { on: true } });
});

const spoken: [string, string][] = [
  ["Rowan Ashdown", "Good morning, thank you for attending. I am chairing this meeting."],
  ["Rowan Ashdown", "Do you need any adjustments or support to take part fully today, or is there anything that makes it difficult?"],
  ["Jamie Marsh", "No thank you, I am fine."],
  ["Rowan Ashdown", "How do you explain the difference between two pallets and one pallet with a signed delivery note?"],
  ["Jamie Marsh", "I did release one pallet. I dispute the second one."],
  ["Lee Frost", "I object to that. The gate log is hard to read."],
  ["Rowan Ashdown", "Let us talk about the yard entrance. Was it left standing open?"],
  ["Jamie Marsh", "Yes, it is always open on the late shift."],
  ["Rowan Ashdown", "Which driver took them?"],
  ["Jamie Marsh", "I do not know. Nobody ever trained me, and I was unwell that week."],
];
const vtt = () => {
  const at = new Date(Date.now() + 5 * 3600_000).toLocaleDateString("en-GB", { timeZone: "Europe/London", day: "numeric", month: "long", year: "numeric" });
  const t = (n: number) => `00:${String(Math.floor(n / 60)).padStart(2, "0")}:${String(n % 60).padStart(2, "0")}.000`;
  const lines = spoken.map(([who, words], i) => `${t(i * 10)} --> ${t(i * 10 + 9)}\n<v ${who}>${words}</v>`);
  return `WEBVTT\n\nNOTE Hearing of ${at}\n\n${[...lines, `${t(240)} --> ${t(246)}\nSomebody by the door [inaudible]`, `${t(250)} --> ${t(256)}\n<v Rowan Ashdown>I will send you the gate log by Friday.</v>`].join("\n\n")}\n`;
};

test("a transcript in a folder within the folder becomes the hearing record, without any notes", async ({ page }) => {
  await put(page, "Recordings/Teams/December/meeting.vtt", vtt());
  await sync(page);
  await page.goto(`/meetings/${meeting}?tab=record`);
  await expect(page.getByRole("heading", { name: "Hearing record, version 1" })).toBeVisible({ timeout: 120_000 });
  await expect(page.getByText(/12 lines, all in this record/)).toBeVisible();
  const gate = page.locator(".script-block", { hasText: "What can you tell me about the gate?" });
  await expect(gate.getByText("Yes, it is always open on the late shift.")).toBeVisible(); // Put in other words, and found.
  await expect(gate.getByText("Asked, found by the local model")).toBeVisible();
  await expect(page.getByText("This does not show that it was not asked").first()).toBeVisible();
  await expect(page.getByText(/Nothing was transcribed from/).first()).toBeVisible();
  await clean(page);
  await shot(page, "14-hearing-record");
  await gate.scrollIntoViewIfNeeded();
  await gate.evaluate((x) => x.scrollIntoView({ block: "center" }));
  await shot(page, "14-record-under-the-question");
  await page.getByRole("button", { name: "In order" }).click();
  await expect(page.getByText("Unknown speaker").first()).toBeVisible();
  await clean(page);
  await shot(page, "15-record-in-order", true);
  await page.setViewportSize({ width: 460, height: 820 });
  await page.goto(`/panel?meeting=${meeting}`);
  await expect(page.getByRole("button", { name: "Hearing record" })).toHaveAttribute("aria-pressed", "true");
  await clean(page);
  await fits(page);
  await page.locator(".script-block", { hasText: "What can you tell me about the gate?" }).evaluate((x) => x.scrollIntoView({ block: "start" }));
  await shot(page, "16-panel-record");
});

test("a second copy is not imported again, and a correction is shown before anything changes", async ({ page }) => {
  await page.goto(`/meetings/${meeting}?tab=transcript`);
  await page.getByLabel("Transcript file").setInputFiles({ name: "again.vtt", mimeType: "text/vtt", buffer: Buffer.from(vtt()) });
  await expect(page.getByText(/already/i).first()).toBeVisible();
  await page.goto(`/matters/${matter}?tab=documents`);
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: "Upload transcript" }).click();
  await (await chooser).setFiles({ name: "copy.vtt", mimeType: "text/vtt", buffer: Buffer.from(vtt().replace("NOTE ", "NOTE Copy. ")) });
  await expect(page.getByText("The same words as", { exact: false }).first()).toBeVisible();
  await page.goto(`/meetings/${meeting}?tab=record`);
  const gate = page.locator(".script-block", { hasText: "What can you tell me about the gate?" });
  await gate.getByRole("button", { name: /^Change the record of/ }).click();
  await page.getByLabel(/Your note/).fill("Ask the yard manager as well");
  await clean(page);
  await shot(page, "17-check-one-question");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(gate.getByText("Ask the yard manager as well")).toBeVisible();
  await gate.getByRole("button", { name: "Check line 1:7 in the transcript" }).click();
  await page.getByLabel("Words", { exact: true }).fill("Yes, it is nearly always open on the late shift.");
  await page.getByLabel("What was corrected, and how you checked it").fill("Heard the recording again");
  await page.getByRole("button", { name: "Save correction" }).click();
  await expect(page.getByRole("heading", { name: "The transcript changed" })).toBeVisible({ timeout: 120_000 });
  await expect(gate.getByText("Yes, it is always open on the late shift.")).toBeVisible(); // Not replaced yet.
  await clean(page);
  await shot(page, "18-correction-to-compare");
  await page.getByRole("button", { name: "Accept changes" }).click();
  await expect(gate.getByText("Yes, it is nearly always open on the late shift.")).toBeVisible();
  await expect(gate.getByText("Ask the yard manager as well")).toBeVisible();
});

test("only what the chair chose is approved, and the private review stays private", async ({ page }) => {
  await page.goto(`/meetings/${meeting}?tab=record`);
  await page.getByRole("button", { name: "Write notes" }).click();
  await page.getByRole("dialog").getByRole("textbox").fill("PRIVATE: think about the training point");
  await page.getByRole("button", { name: "Save notes" }).click();
  await expect(page.getByText("PRIVATE: think about the training point")).toBeVisible();
  await page.getByRole("heading", { name: "Your private review" }).scrollIntoViewIfNeeded();
  await shot(page, "19-private-review");
  await page.getByRole("button", { name: "Approve record" }).click();
  await page.getByRole("button", { name: "Tick every answered question" }).click();
  await clean(page);
  await shot(page, "20-approve");
  await page.getByRole("button", { name: /^Approve with/ }).click();
  await expect(page.getByText(/^Approved /)).toBeVisible();
  await page.getByRole("button", { name: "Copy to minutes" }).click();
  await expect(page.getByText("Copied to the minutes as a draft")).toBeVisible();
  const m = await api(page, "GET", `/meetings/${meeting}`);
  expect(m.minutes).toContain("nearly always open");
  expect(m.minutes).not.toContain("PRIVATE");
  const all = await api(page, "GET", `/meetings/${meeting}/script/versions`);
  expect(all.length).toBe(3); // The script that was used, and everything before it, is still there.
});

test("Claude reviews a hearing overnight after the owner confirmed it on stated terms", async ({ page }) => {
  await page.request.post(`${CONTROL}/ai`, { data: { on: true } });
  await api(page, "POST", "/ai/models", { provider: "anthropic", name: "pretend-small", capabilities: ["chat"], context_tokens: 100000, licence_accepted: true, enabled: true, input_price: "1.0000", output_price: "5.0000" });
  await api(page, "PUT", "/ai/budget", { monthly_cap: "5.00", per_task_cap: "1.00", enabled_providers: ["anthropic"], terms_verified: ["anthropic"], default_provider: "local" });
  await page.goto("/settings/hearings");
  await page.getByLabel("Offer Claude's review when I confirm a hearing").check();
  await page.getByRole("button", { name: "Save Claude settings" }).click();
  await expect(page.getByText("Saved", { exact: true })).toBeVisible();
  await clean(page);
  const at = new Date(Date.now() + 5 * 3600_000).toISOString();
  const { id } = await api(page, "POST", "/meetings", { client_id: client, matter_id: matter, title: "Second hearing, J Marsh", starts_at: at, meeting_type: "hearing" });
  await page.goto(`/meetings/${id}`);
  await expect(page.getByText(/also approves Claude's review of this one hearing/)).toBeVisible();
  await clean(page);
  await shot(page, "22-confirm-with-claude", true);
  await page.getByLabel("Names of the person this hearing is about").fill("J Marsh");
  await page.getByRole("button", { name: "Yes, I chair it" }).click();
  await expect(page.getByText("The camera at the gate may not have been checked")).toBeVisible({ timeout: 120_000 }); // No one approves a text.
  await expect(page.getByText(/1 question from Claude/)).toBeVisible();
  const text = (await api(page, "GET", `/meetings/${id}/hearing/claude`)).sent;
  for (const hidden of ["Marsh", "Alder", ".docx"]) expect(text).not.toContain(hidden);
  await clean(page);
  await shot(page, "23-claude-review", true);
  await page.getByText("The exact text that was prepared for Claude").click();
  await clean(page);
  await page.goto(`/meetings/${id}?tab=script`);
  await expect(page.getByText(/Suggested by Claude, from E/)).toBeVisible();
  await shot(page, "24-claude-question");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/meetings/${id}`);
  await expect(page.getByText(/1 question from Claude/)).toBeVisible();
  await fits(page);
});

test("Claude prepares a whole hearing, and the name of the person never goes out", async ({ page }) => {
  await page.goto("/settings/hearings");
  await page.getByLabel("Who prepares hearings").selectOption("claude");
  await clean(page);
  await page.getByLabel("Who prepares hearings").scrollIntoViewIfNeeded();
  await shot(page, "25-claude-setting");
  await page.getByRole("button", { name: "Save Claude settings" }).click();
  await expect(page.getByText("Saved", { exact: true })).toBeVisible();
  await page.request.post(`${CONTROL}/ai`, { data: { on: false } }); // The model on the server is not there at all.
  await page.request.post(`${CONTROL}/put`, { data: { name: "Statements/Second statement Marsh.txt", text: "Second statement of Jonathan Marsh. Mr Marsh, known as Jonno, was off sick with stress. The gate was open when Marhs left." } });
  const at = new Date(Date.now() + 7 * 24 * 3600_000).toISOString();
  const { id } = await api(page, "POST", "/meetings", { client_id: client, matter_id: matter, title: "Third hearing", starts_at: at, meeting_type: "hearing" });
  await page.goto(`/meetings/${id}`);
  await expect(page.getByText(/approves that Claude prepares this one hearing/)).toBeVisible();
  await page.getByLabel("Names of the person this hearing is about").fill("");
  await expect(page.getByRole("button", { name: "Yes, I chair it" })).toBeDisabled(); // Not without the name.
  await page.getByLabel("Names of the person this hearing is about").fill("Jonathan Marsh, Jonno");
  await clean(page);
  await shot(page, "26-confirm-claude-prepares", true);
  await page.getByRole("button", { name: "Yes, I chair it" }).click();
  await page.getByRole("button", { name: "Prepare now" }).click();
  await expect(page.getByText(/Claude reads the documents, writes the script/)).toBeVisible({ timeout: 60_000 });
  await expect.poll(async () => (await api(page, "GET", `/meetings/${id}/hearing`)).state, { timeout: 150_000 }).toMatch(/ready|incomplete/);
  const jobs = (await api(page, "GET", `/ai/jobs?matter_id=${matter}&limit=100`)).items.filter((x: { task: string }) => /hearing_(read|script)/.test(x.task));
  expect(jobs.some((x: { task: string }) => x.task === "hearing_read") && jobs.some((x: { task: string }) => x.task === "hearing_script")).toBe(true);
  for (const x of jobs) {
    const text = (await api(page, "GET", `/ai/jobs/${x.id}`)).redacted_context;
    expect(text).not.toMatch(/marsh|marhs|jonathan|jonno/i);
    if (x.task === "hearing_read") expect(text).toContain("off sick with stress");
  }
  await page.goto(`/ai/${jobs.find((x: { task: string }) => x.task === "hearing_read").id}`); // The owner can read what was sent.
  await expect(page.getByRole("heading", { name: "Read documents for a hearing" })).toBeVisible();
  await expect(page.getByText("off sick with stress").first()).toBeVisible();
  await clean(page);
  await shot(page, "28-exact-text");
  await page.goto(`/meetings/${id}`);
  await expect(page.getByText(/It has answered \d+ requests? so far/)).toBeVisible();
  await clean(page);
  await shot(page, "27-claude-prepared", true);
  await page.goto(`/meetings/${id}?tab=script`);
  await expect(page.getByText("What can you tell me about the gate?").first()).toBeVisible();
  await page.request.post(`${CONTROL}/ai`, { data: { on: true } });
});

test("the settings can be changed", async ({ page }) => {
  await page.goto("/settings/hearings");
  await page.getByLabel("How many hours before the hearing starts").fill("8");
  await page.getByRole("button", { name: "Save preparation" }).click();
  await expect(page.getByText("Saved", { exact: true })).toBeVisible();
  expect((await api(page, "GET", "/settings/hearings")).lead_hours).toBe(8);
  await clean(page);
  await shot(page, "21-settings", true);
  for (const path of [`/matters/${matter}?tab=documents`, `/meetings/${meeting}?tab=script`, `/meetings/${meeting}?tab=record`, "/settings/hearings", "/meetings"]) {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(path);
    await page.waitForLoadState("networkidle").catch(() => {});
    await fits(page);
  }
});
