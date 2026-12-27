import { expect, test } from "@playwright/test";
import { api, dialog, toast } from "./helpers";

test("a person's records are found, then the closed case is permanently removed", async ({ page }) => {
  await page.goto("/");
  const clients = (await api(page, "GET", "/clients")) as { items: { id: string; name: string }[] };
  const client = clients.items.find((c) => c.name.startsWith("Thornbury"))!;
  const m = (await api(page, "POST", "/matters", { client_id: client.id, type: "er_case", subtype: "grievance", title: "Rota swap complaint" })) as { id: string };
  await api(page, "POST", "/participants", { matter_id: m.id, name: "Oriel Fenwick", role: "witness", adjustments: "Prefers written questions" });
  await api(page, "POST", "/allegations", { matter_id: m.id, text: "Oriel Fenwick was refused a rota swap" });

  await page.goto("/settings/retention");
  await page.getByRole("button", { name: "Find a person's data" }).click();
  await dialog(page).getByLabel(/^Client/).selectOption({ label: client.name });
  await dialog(page).getByLabel(/Names to look for/).fill("Oriel Fenwick");
  await dialog(page).getByRole("button", { name: "Find records" }).click();
  await expect(page.getByText("Prefers written questions")).toBeVisible();
  await expect(page.getByText("was refused a rota swap")).toBeVisible();
  await expect(page.getByRole("heading", { name: /Matters they are part of/ })).toBeVisible();
  await page.getByRole("link", { name: /Rota swap complaint/ }).click();

  await expect(page.getByRole("button", { name: /Remove permanently/ })).toHaveCount(0);
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await dialog(page).getByLabel(/Outcome or reason/).fill("Resolved");
  await dialog(page).getByRole("button", { name: "Close matter" }).click();
  await page.getByRole("button", { name: "Remove permanently: Rota swap complaint" }).click();
  const box = dialog(page);
  await expect(box).toContainText("This cannot be undone");
  await expect(box).toContainText("Allegations: 1");
  await box.getByRole("button", { name: "Approve and remove" }).click();
  await toast(page, "Permanently removed");
  await expect(page).toHaveURL(/\/cases/);
  await expect(page.getByText("Rota swap complaint")).toHaveCount(0);
  await page.goto(`/matters/${m.id}`);
  await expect(page.getByText(/does not exist/)).toBeVisible();
});
