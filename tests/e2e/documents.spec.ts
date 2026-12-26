import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";
import { dialog, toast } from "./helpers";

test("a letter needs an approved template, complete fields and approval before it is final", async ({ page }) => {
  const name = `Hearing outcome ${Date.now()}`;
  await page.goto("/documents");
  await page.getByRole("tab", { name: "Templates" }).click();
  await page.getByRole("button", { name: "New template" }).click();
  await dialog(page).getByLabel("Name").fill(name);
  await dialog(page).getByRole("button", { name: "Create template" }).click();
  await page.getByRole("listitem").filter({ hasText: name }).getByRole("button", { name: "Open versions" }).click();
  await dialog(page).getByRole("button", { name: "Write new version" }).click();
  await dialog(page).getByRole("textbox", { name: "Template text" }).fill("Dear {{ employee_name }}");
  await dialog(page).getByRole("button", { name: "Save version" }).click();
  await dialog(page).getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByRole("button", { name: "Approve template" }).click();
  await expect(dialog(page).getByText("Approved").first()).toBeVisible();
  await page.keyboard.press("Escape");

  await page.getByRole("tab", { name: "Documents", exact: true }).click();
  await page.getByRole("button", { name: "New document" }).click();
  await dialog(page).getByLabel("Client").selectOption({ label: "Thornbury Joinery (synthetic)" });
  await dialog(page).getByLabel("Title").fill("Outcome for C Reddy");
  await dialog(page).getByLabel(/Template/).selectOption({ label: name });
  await dialog(page).getByRole("button", { name: "Create document" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Outcome for C Reddy");
  await expect(page.getByText("Fill in 1 empty field")).toBeVisible();

  await page.getByLabel("Employee name").fill("Callum Reddy");
  await page.getByRole("textbox", { name: /Text of/ }).click();
  await page.keyboard.press("Control+End");
  await page.keyboard.press("Enter");
  await page.keyboard.type("The hearing is on 9 March.");
  await expect(page.getByText("Changes not saved")).toBeVisible();
  await page.getByRole("button", { name: "Save version" }).click();
  await toast(page, "Saved as a new version");
  await page.getByRole("button", { name: "Compare versions" }).click();
  await expect(page.locator("ins").filter({ hasText: "9 March" })).toBeVisible();
  await page.getByRole("button", { name: "Page preview" }).click();
  await expect(page.locator('iframe[title="Page preview"]')).toBeVisible({ timeout: 30_000 });

  await page.getByRole("button", { name: "Mark reviewed" }).click();
  await page.getByRole("button", { name: "Approve document" }).click();
  await dialog(page).getByRole("button", { name: "Approve document" }).click();
  await expect(page.getByText(/Version 2 approved/)).toBeVisible();
  const waiting = page.waitForEvent("download", { timeout: 40_000 });
  await page.getByRole("button", { name: "Export Word" }).click();
  const file = await readFile(await (await waiting).path());
  expect(file.subarray(0, 2).toString()).toBe("PK");
});
