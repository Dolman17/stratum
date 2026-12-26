import { existsSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { OWNER, totp } from "./helpers";

const STATE = "tests/e2e/.state.json";

test("the owner signs in and must set up two-step sign-in first", async ({ page, browser }) => {
  if (existsSync(STATE)) { // A server that is still running from the last run keeps its two-step key.
    const kept = await browser.newContext({ storageState: STATE });
    const signedIn = (await kept.request.get("/api/v1/auth/me")).ok();
    await kept.close();
    test.skip(signedIn, "Already signed in to this server");
  }
  await page.goto("/");
  await page.getByLabel("Email").fill(OWNER.email);
  await page.getByLabel("Password").fill("not the password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText(/email|password/i).last()).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Main" })).toHaveCount(0);

  await page.getByLabel("Password").fill(OWNER.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Set up two-step sign-in" })).toBeVisible();
  const secret = await page.locator("code").innerText();
  expect((await page.request.get("/api/v1/clients")).status()).toBe(403);
  await page.getByLabel("Six-digit code").fill(totp(secret));
  await page.getByRole("button", { name: "Turn on" }).click();
  await expect(page.getByRole("heading", { name: "Keep your recovery codes" })).toBeVisible();
  await page.getByRole("button", { name: "I have stored these codes" }).click();
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  await page.context().storageState({ path: STATE });
});
