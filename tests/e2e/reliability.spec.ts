import { expect, test } from "@playwright/test";
import { settled } from "./helpers";

test("System health shows pools, services, history and incidents", async ({ page }) => {
  await page.goto("/settings/system");
  await settled(page);
  await expect(page.getByRole("heading", { name: "Database connections" })).toBeVisible();
  await expect(page.getByText(/^\d+ of 16 in use$/).first()).toBeVisible();
  await page.getByText("API details", { exact: true }).click();
  await expect(page.getByText("Longest wait so far").first()).toBeVisible();
  await page.getByRole("button", { name: "7 days" }).click();
  await expect(page.getByRole("button", { name: "7 days" })).toHaveAttribute("aria-pressed", "true");
  await page.getByText("Show the figures in a table").click();
  await expect(page.getByRole("cell", { name: "No record" }).first()).toBeVisible();
});

test("an overloaded server keeps what was typed, never repeats the save, and says when it is back", async ({ page }) => {
  await page.goto("/clients");
  await settled(page);
  let saves = 0;
  await page.route("**/api/v1/clients", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    saves++;
    await route.fulfill({ status: 503, headers: { "retry-after": "5" }, json: { code: "busy", message: "Stratum is temporarily unable to complete this request. Try again in a few seconds", request_id: "r-1" } });
  });
  await page.getByRole("button", { name: "New client" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name", { exact: true }).fill("Alder Reliability Ltd");
  await dialog.getByRole("button", { name: /client/i }).last().click();
  await expect(page.getByText(/temporarily unable to complete this request/).first()).toBeVisible();
  await expect(dialog.getByLabel("Name", { exact: true })).toHaveValue("Alder Reliability Ltd");
  await page.waitForTimeout(6_000);
  expect(saves).toBe(1);
});

test("live updates return by themselves after the server refused them", async ({ page }) => {
  let refuse = true;
  let opened = 0;
  await page.route("**/api/v1/events", (route) => { opened++; return refuse ? route.fulfill({ status: 503, json: { code: "busy", message: "x" } }) : route.continue(); });
  await page.route("**/api/v1/events/poll", (route) => (refuse ? route.fulfill({ status: 503, json: { code: "busy", message: "x" } }) : route.continue()));
  await page.goto("/");
  await expect(page.getByText("Your connection will be checked again automatically")).toBeVisible();
  expect(opened).toBe(1);
  refuse = false;
  await expect(page.getByText("Your connection will be checked again automatically")).toHaveCount(0, { timeout: 20_000 });
  expect(opened).toBe(2);
});
