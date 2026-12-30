import { AxeBuilder } from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { api, settled } from "./helpers";

test("My Day shows tomorrow and what clashes, and a pack gathers what is on file for the matter", async ({ page }) => {
  await page.goto("/");
  const m = (await api(page, "GET", "/matters?limit=100")).items.find((x: { type: string }) => x.type === "er_case");
  const day = new Date(Date.now() + 86_400_000).toISOString().slice(0, 10);
  const plan = (title: string, from: string, to: string) => api(page, "POST", "/meetings", { client_id: m.client_id, matter_id: m.id, title, starts_at: `${day}T${from}:00Z`, ends_at: `${day}T${to}:00Z`, meeting_type: "general" });
  await plan("Clash one", "12:00", "13:00");
  const two = await plan("Clash two", "12:30", "13:30");
  await api(page, "POST", "/tasks", { client_id: m.client_id, matter_id: m.id, title: "Ask for the rota" });
  await page.goto("/");
  await settled(page);
  await expect(page.getByText(/Clash one and Clash two/)).toBeVisible();
  await expect(page.getByRole("heading", { name: "Tomorrow" })).toBeVisible();
  await page.getByRole("button", { name: "Prepare pack: Clash two" }).click();
  await expect(page.getByRole("button", { name: "Prepare pack: Clash two" })).toHaveCount(0);
  expect((await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id)).toEqual([]);
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.goto(`/meetings/${two.id}`);
  const pane = page.getByRole("complementary", { name: "Evidence to hand" });
  await expect(pane.getByText("Everything except the client policies is from this matter.")).toBeVisible();
  await expect(pane.getByText("Ask for the rota")).toBeVisible();
  await expect(pane.getByRole("link", { name: "Clash one" })).toBeVisible();
  expect((await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id)).toEqual([]);
});
