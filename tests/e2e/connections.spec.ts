import { AxeBuilder } from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const SECRET = "synthetic-client-secret";

test("an integration is set up, connected and removed without touching the server", async ({ page }) => {
  await page.goto("/settings/integrations");
  await page.getByRole("button", { name: "Set up Dropbox" }).click();
  const box = page.getByRole("dialog");
  await expect(box.getByText("http://localhost:5180/api/v1/integrations/callback")).toBeVisible();
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await box.getByRole("button", { name: "Save" }).click();
  await expect(box.getByText("Enter app secret")).toBeVisible();
  await box.getByLabel("App key").fill("synthetic-app-key");
  await box.getByLabel("App secret").fill(SECRET);
  await box.getByRole("button", { name: "Save" }).click();
  await expect(box).toBeHidden();
  await page.reload();
  await expect(page.getByRole("button", { name: "Change Dropbox setup" })).toBeVisible();
  const saved = JSON.stringify(await (await page.request.get("/api/v1/integrations")).json());
  expect(saved).toContain("synthetic-app-key");
  expect(saved).not.toContain(SECRET);

  let asked = "";
  await page.route("https://www.dropbox.com/**", (r) => { asked = r.request().url(); return r.fulfill({ body: "sign-in page" }); });
  const dropbox = page.locator("section", { has: page.getByRole("heading", { name: "Dropbox" }) });
  await dropbox.getByRole("button", { name: "Connect: read only" }).click();
  await expect(page.getByText("sign-in page")).toBeVisible();
  expect(new URL(asked).searchParams.get("client_id")).toBe("synthetic-app-key");

  await page.goto("/settings/integrations");
  await dropbox.getByRole("button", { name: "Remove setup" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Remove setup" }).click();
  await expect(page.getByRole("button", { name: "Set up Dropbox" })).toBeVisible();
});

test("a personal Microsoft calendar is set up beside Teams, and asks only to read calendars", async ({ page }) => {
  await page.goto("/settings/integrations");
  await page.getByRole("button", { name: "Set up Microsoft calendar (personal)" }).click();
  const box = page.getByRole("dialog");
  await expect(box.getByText(/changes nothing there/)).toBeVisible();
  await box.getByLabel("Application (client) ID").fill("synthetic-personal-app");
  await box.getByLabel("Client secret value").fill(SECRET);
  await box.getByLabel(/Last day of the secret/).fill("2099-01-31");
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await box.getByRole("button", { name: "Save" }).click();
  await expect(box).toBeHidden();

  let asked = "";
  await page.route("https://login.microsoftonline.com/**", (r) => { asked = r.request().url(); return r.fulfill({ body: "sign-in page" }); });
  await page.getByRole("heading", { name: "Microsoft calendar (personal)" }).locator("xpath=ancestor::section").getByRole("button", { name: "Connect: calendar only" }).click();
  await expect(page.getByText("sign-in page")).toBeVisible();
  expect(new URL(asked).pathname).toBe("/consumers/oauth2/v2.0/authorize");
  expect(new URL(asked).searchParams.get("scope")).toBe("offline_access User.Read Calendars.Read");
  await page.request.get("/api/v1/integrations").then(async (r) => expect((await r.json()).find((p: { provider: string }) => p.provider === "microsoft").configured).toBe(false));
});

test("a sign-in that came from the Windows app ends on a plain page, even in a browser that is not signed in", async ({ browser }) => {
  const other = await browser.newContext({ storageState: { cookies: [], origins: [] }, baseURL: "http://localhost:5180" });
  const page = await other.newPage();
  await page.goto("/api/v1/integrations/callback?state=app.unknown&code=x");
  await expect(page.getByText("This connection request has expired. Start again")).toBeVisible();
  await expect(page.getByText("Return to the Stratum app")).toBeVisible();
  await other.close();
});

test("local AI is set up on the page, and a wrong address is explained", async ({ page }) => {
  await page.goto("/settings/ai");
  await page.getByRole("button", { name: "Change address" }).click();
  const box = page.getByRole("dialog");
  await box.getByLabel(/Address/).fill("https://1.1.1.1");
  await box.getByRole("button", { name: "Check and save" }).click();
  await expect(box.getByText(/not on your own network/)).toBeVisible();
  await box.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("button", { name: "Add key for OpenAI" })).toBeVisible();
  await page.getByLabel("Test recording").setInputFiles({ name: "speech.wav", mimeType: "audio/wav", buffer: Buffer.from("RIFF\0\0\0\0WAVEfmt ") });
  await expect(page.getByText("A test recording is in place")).toBeVisible();
});
