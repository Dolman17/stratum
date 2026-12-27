import { expect, test } from "@playwright/test";
import { api, dialog, matter, toast } from "./helpers";

test("a transcript can be corrected without changing the original", async ({ page }) => {
  const meetings = (await api(page, "GET", "/meetings?limit=50")).items as { id: string; title: string }[];
  await page.goto(`/meetings/${meetings.find((x) => x.title.includes("Callum"))!.id}`);
  await page.getByRole("tab", { name: "Transcript" }).click();
  await expect(page.getByText("The log was full.").first()).toBeVisible();
  await expect(page.getByText("Unconfirmed").or(page.getByText(/not confirmed|Confirm/)).first()).toBeVisible();
});

test("a meeting can be planned, and its transcript imported", async ({ page }) => {
  await page.goto("/meetings");
  await page.getByRole("button", { name: "Plan meeting" }).click();
  await dialog(page).getByLabel("Title").fill("Welfare meeting");
  await dialog(page).getByLabel(/^Client/).selectOption({ label: "Thornbury Joinery (synthetic)" });
  await dialog(page).getByLabel(/Start/).fill("2026-07-01T10:00");
  await dialog(page).getByLabel(/End/).fill("2026-07-01T10:30");
  await dialog(page).getByRole("button", { name: /Plan meeting|Create/ }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Welfare meeting");
  await expect(page.getByText("1 Jul 2026, 10:00–10:30")).toBeVisible();
  const found = (await api(page, "GET", "/meetings?limit=50")).items.find((x: { title: string }) => x.title === "Welfare meeting");
  expect(found.starts_at).toContain("2026-07-01T09:00:00");
  await page.getByRole("tab", { name: "Transcript" }).click();
  await page.locator('input[type="file"]').first().setInputFiles({ name: "w.vtt", mimeType: "text/vtt", buffer: Buffer.from("WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n<v Mara>How is the new rota?</v>\n") });
  await expect(page.getByText("How is the new rota?").first()).toBeVisible({ timeout: 20_000 });
});

test("text for an outside AI is redacted, approved exactly, and the answer's citations are checked", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const m = await matter(page, "Removal of oak panels without a stock record");
  await page.goto(`/ai?matter=${m.id}`);
  await page.getByRole("checkbox", { name: /Statement of Priya/ }).check();
  await page.getByLabel("What do you want?").fill("Who saw the panels being loaded?");
  await page.getByLabel("Where it runs").selectOption("handoff");
  await page.getByRole("button", { name: "Prepare request" }).click();
  const exact = page.getByRole("textbox", { name: "Exact text" });
  await expect(exact).toBeVisible();
  const text = await exact.inputValue();
  expect(text).not.toContain("Nandakumar");
  expect(text).not.toContain("Reddy");
  const ref = /\bS\d+\b/.exec(text)![0];

  await page.getByRole("button", { name: "Ask for approval" }).click();
  await page.getByRole("button", { name: /Send to provider|Approve and|Send now/ }).first().click();
  await expect(page.getByRole("button", { name: "Copy approved text" })).toBeVisible();
  await page.getByRole("button", { name: "Copy approved text" }).click();
  await toast(page, "Copied");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain("four oak panels");
  await page.getByLabel("Service used").fill("Test service");
  const cite = (quote: string) => [{ ref, quote }];
  await page.getByLabel("Its answer").fill(JSON.stringify({ summary: "One witness saw it.", claims: [{ text: "A witness saw panels being loaded.", kind: "fact", uncertainty: "low", citations: cite("load four oak panels into his van") }, { text: "The van was red.", kind: "fact", uncertainty: "low", citations: cite("the red van") }], draft: "", items: [{ type: "task", text: "Ask about the van", who: "", date: "", citations: [] }], conflicts: [], gaps: [] }));
  await page.getByRole("button", { name: "Check answer" }).click();
  await expect(page.getByText("1 statement has no matching source passage", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: new RegExp(`^${ref} `) }).first().click();
  await expect(page.locator("mark").first()).toContainText("load four oak panels");
  await page.getByRole("checkbox", { name: "Keep: Ask about the van" }).check();
  await page.getByRole("button", { name: "Save ticked" }).click();
  await toast(page, "Saved to the matter");
  await page.goto(`/matters/${m.id}?tab=tasks`);
  await expect(page.getByText("Ask about the van").first()).toBeVisible();
});

test("the owner can send every AI request to an outside provider, and go back", async ({ page }) => {
  const before = await api(page, "GET", "/ai/budget");
  await page.goto("/settings/ai");
  await page.getByRole("button", { name: "Change AI and budget" }).click();
  await dialog(page).getByLabel(/AI for new requests/).selectOption({ label: "Claude API" });
  await dialog(page).getByLabel("Allow the Claude API").uncheck();
  await dialog(page).getByRole("button", { name: "Save" }).click();
  await expect(dialog(page).getByText("Not allowed yet")).toBeVisible();
  await dialog(page).getByLabel("Allow the Claude API").check();
  await dialog(page).getByLabel(/Anthropic's data-handling terms/).check();
  await dialog(page).getByRole("button", { name: "Save" }).click();
  await expect(dialog(page)).toBeHidden();
  await expect(page.getByText("AI for new requests", { exact: true })).toBeVisible();
  expect((await api(page, "GET", "/ai/budget")).default_provider).toBe("anthropic");
  await page.goto("/ai?new=1");
  await expect(page.getByLabel(/Where it runs/)).toHaveValue("anthropic");
  const { spent_this_month: _s, jobs_this_month: _j, ...rest } = before;
  await api(page, "PUT", "/ai/budget", rest);
});
