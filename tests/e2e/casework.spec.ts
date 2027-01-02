import { expect, test } from "@playwright/test";
import { api, dialog, matter, toast } from "./helpers";

test("a call becomes advice, then a case with evidence, a chronology and a bundle", async ({ page }) => {
  await page.goto("/intake");
  await page.getByRole("button", { name: "Log a call" }).click();
  const call = dialog(page);
  await call.getByLabel("Subject").fill("Van damage at the depot");
  await call.getByLabel("People").fill("Mara Ellison");
  await call.getByLabel("What was said").fill("A van was damaged and nobody reported it.");
  await call.getByLabel(/^Client/).selectOption({ label: "Thornbury Joinery (synthetic)" });
  await call.getByRole("button", { name: /Log|Save/ }).click();
  await expect(page.getByRole("heading", { name: "Van damage at the depot" })).toBeVisible();

  await page.getByRole("button", { name: "Create matter" }).click();
  await dialog(page).getByRole("button", { name: "Create matter" }).click();
  await expect(page).toHaveURL(/\/matters\//);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Van damage");
  const url = page.url();

  await page.getByRole("button", { name: "Convert to case" }).click();
  await dialog(page).getByLabel("Kind of case").selectOption({ label: "Disciplinary" });
  await dialog(page).getByRole("button", { name: "Convert to case" }).click();
  await expect(page.getByRole("tab", { name: "Chronology" })).toBeVisible();
  await page.getByRole("tab", { name: "Allegations" }).click();
  await page.getByRole("button", { name: "Add allegation" }).click();
  await dialog(page).getByLabel(/Allegation|happened|Text/).first().fill("The van was damaged on 4 March and this was not reported.");
  await dialog(page).getByRole("button", { name: "Add allegation" }).click();
  await expect(page.getByText("The van was damaged on 4 March")).toBeVisible();

  await page.getByRole("tab", { name: "Documents" }).click();
  await page.getByRole("button", { name: "Upload source" }).click();
  await page.locator('input[type="file"]').setInputFiles({ name: "depot-note.txt", mimeType: "text/plain", buffer: Buffer.from("Depot note\n\nThe van had a dented door at 8am on 4 March.\n") });
  await toast(page, "File stored");
  await expect(page.getByRole("link", { name: "depot-note.txt" })).toBeVisible();

  await page.getByRole("tab", { name: "Chronology" }).click();
  await page.getByRole("button", { name: "Add entry" }).first().click();
  const entry = dialog(page);
  await entry.getByLabel(/What happened|Text/).fill("The dented door was seen.");
  await entry.getByLabel(/When|Date/).first().fill("2026-03-04T08:00");
  await entry.getByLabel(/Source/).first().selectOption({ label: "depot-note.txt" });
  await entry.getByRole("button", { name: "Add entry" }).click();
  const row = page.getByRole("listitem").filter({ hasText: "The dented door was seen." });
  await expect(row).toContainText("4 Mar 2026");
  await row.getByRole("button", { name: "Show source" }).click();
  await expect(row).toContainText("dented door at 8am");

  await page.goto(url);
  const m = await matter(page, "Van damage at the depot");
  expect(m.type).toBe("er_case");
  const events = await api(page, "GET", `/chronology?matter_id=${m.id}`);
  expect(JSON.stringify(events)).toContain("2026-03-04T08:00:00");
});

test("the evidence screen shows both sides and builds an indexed bundle", async ({ page }) => {
  const m = await matter(page, "Removal of oak panels without a stock record");
  await page.goto(`/matters/${m.id}?tab=evidence`);
  const table = page.getByRole("table").first();
  await expect(table).toContainText("Supports");
  await expect(table).toContainText("Contradicts");
  await expect(page.getByText("Evidence points one way only")).toBeVisible();
  await page.getByRole("button", { name: "Build bundle" }).click();
  await dialog(page).getByLabel("Title").fill("Hearing bundle");
  for (const name of ["Statement of Priya Nandakumar", "Statement of Owen Fairweather"]) await dialog(page).getByRole("button", { name: `Add ${name}` }).click();
  await dialog(page).getByRole("button", { name: /Build/ }).click();
  await expect(page.getByText("Hearing bundle").first()).toBeVisible();
  await expect(page.getByRole("listitem").filter({ hasText: "Hearing bundle" }).getByText("Ready")).toBeVisible({ timeout: 40_000 });
});

test("an investigator's assignment has no way to record a sanction", async ({ page }) => {
  const m = await matter(page, "Independent grievance investigation");
  await page.goto(`/matters/${m.id}`);
  await expect(page.getByText(/will not record a sanction/)).toBeVisible();
  await page.getByRole("tab", { name: "Findings" }).click();
  await expect(page.getByRole("button", { name: /decision|sanction/i })).toHaveCount(0);
});

test("a message leaves the intake list once it is assessed, and can come back", async ({ page }) => {
  const add = (subject: string) => api(page, "POST", "/intake", { channel: "phone", subject, participants: ["Mara Ellison"] });
  const first = await add("Assess me first");
  await add("Assess me second");
  await page.goto(`/intake/${first.id}`);
  const list = page.getByRole("navigation", { name: "Messages" });
  const steps = page.getByRole("region", { name: "Assess this message" });
  await expect(list).toContainText("Assess me first");
  await expect(steps.getByRole("button", { name: "Create matter" })).toHaveCount(0);

  await steps.getByRole("button", { name: "Choose client" }).click();
  await dialog(page).getByLabel(/^Client/).selectOption({ label: "Thornbury Joinery (synthetic)" });
  await dialog(page).getByRole("button", { name: "Confirm client" }).click();
  await expect(steps.getByRole("button", { name: "Create matter" })).toBeVisible();
  await expect(list).toContainText("Assess me first"); // Knowing the client is not a decision.

  await steps.getByRole("button", { name: "No action needed" }).click();
  await expect(list).not.toContainText("Assess me first");
  await expect(page.getByRole("link", { name: /^Next to assess/ })).toBeVisible();
  await page.getByRole("button", { name: "Assessed", exact: true }).click();
  await expect(list).toContainText("Assess me first");
  await expect(list).not.toContainText("Assess me second");

  await page.getByRole("button", { name: "Assess again" }).click();
  await expect(steps).toBeVisible();
  await page.getByRole("button", { name: "To assess", exact: true }).click();
  await expect(list).toContainText("Assess me first");
});
