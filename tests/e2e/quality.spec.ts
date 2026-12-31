import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { api, DETAILS, details, dialog, ROUTES, settled } from "./helpers";

const audit = async (page: Page) => (await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).exclude("iframe").analyze()).violations.map((v) => `${v.id}: ${v.nodes.slice(0, 3).map((n) => `${n.target.join(" ")} ${n.any[0]?.message ?? ""}`).join(" | ")}`);
const groups = 6;

for (const theme of ["dark", "light"] as const)
  for (let g = 0; g < groups; g++)
    test(`${theme} theme meets WCAG AA and fits each width, part ${g + 1}`, async ({ page }) => {
      const routes = [...ROUTES, ...(await details(page))].filter((_, i) => i % groups === g);
      await page.addInitScript((t) => { localStorage.setItem("theme", t); new MutationObserver(() => { if (document.documentElement.dataset.theme !== t) document.documentElement.dataset.theme = t; }).observe(document, { attributes: true, subtree: true, attributeFilter: ["data-theme"] }); }, theme);
      const problems: string[] = [];
      page.on("pageerror", (e) => problems.push(`${page.url()} ${e.message}`));
      for (const route of routes) {
        await page.setViewportSize({ width: 1280, height: 800 });
        await page.goto(route);
        await settled(page);
        problems.push(...(await audit(page)).map((v) => `${route} ${v}`));
        for (const width of [1920, 1280, 1024, 820, 390]) {
          await page.setViewportSize({ width, height: 800 });
          const over = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
          if (over > 0) problems.push(`${route} is ${over}px too wide at ${width}`);
        }
      }
      expect(problems).toEqual([]);
    });

test("the links in the summary of My Day stand out from the words around them", async ({ page }) => {
  // The words must be longer than the link before the rule for links in text applies.
  const item = (n: number) => ({ id: crypto.randomUUID(), kind: "meeting", title: `Made-up entry ${n}`, starts_at: new Date().toISOString(), due_at: new Date().toISOString() });
  const agenda = Array.from({ length: 12 }, (_, n) => item(n));
  await page.route(/\/api\/v1\/my-day/, async (route) => { const reply = await route.fetch(); await route.fulfill({ response: reply, json: { ...(await reply.json()), agenda, priorities: [{ ...item(99), kind: "task", overdue: true }], new_intake: 0, pending_approvals: 1 } }); });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.addInitScript(() => new MutationObserver(() => { if (document.documentElement.dataset.theme !== "dark") document.documentElement.dataset.theme = "dark"; }).observe(document, { attributes: true, subtree: true, attributeFilter: ["data-theme"] }));
  await page.goto("/");
  await expect(page.getByRole("link", { name: "1 approval waiting for you" })).toBeVisible();
  expect(await audit(page)).toEqual([]);
});

for (const [index, name] of [...ROUTES, ...DETAILS].entries())
  test(`every button does something: ${name}`, async ({ page }) => {
    test.setTimeout(name.includes("view=month") ? 150_000 : 50_000);  // A month has 42 days to press, and each opens another page.
    const routes = [index < ROUTES.length ? name : (await details(page))[index - ROUTES.length]];
    const dead: string[] = [];
    let calls = 0;
    // Changes are refused, so the test can press everything. A refused change must still be reported on screen.
    await page.route("**/api/v1/**", (r) => { calls++; return r.request().method() === "GET" ? r.continue() : r.fulfill({ status: 503, contentType: "application/json", body: '{"code":"test","message":"Refused by the test","request_id":"t"}' }); });
    for (const route of routes) {
      await page.goto(route);
      await settled(page);
      await page.waitForTimeout(250);
      const names = await page.locator("main button:enabled:visible").evaluateAll((all) => all.map((b, i) => ({ i, name: (b.getAttribute("aria-label") ?? b.textContent ?? "").trim(), idle: b.getAttribute("aria-pressed") === "true" || b.getAttribute("aria-selected") === "true" || b.getAttribute("aria-current") === "true" })));
      const seen = new Set<string>();
      for (const b of names) {
        if (b.idle || seen.has(b.name)) continue;
        seen.add(b.name);
        const button = page.locator("main button:enabled:visible").nth(b.i);
        if (((await button.textContent({ timeout: 300 }).catch(() => "")) ?? "").trim() !== b.name && (await button.getAttribute("aria-label", { timeout: 300 }).catch(() => "")) !== b.name) { await page.goto(route); await settled(page); await page.waitForTimeout(250); }
        const before = calls, at = page.url(), html = await page.locator("body").innerHTML(), focus = await page.evaluate(() => document.activeElement?.outerHTML.slice(0, 200));
        const chooser = page.waitForEvent("filechooser", { timeout: 500 }).then(() => true, () => false);
        if (!(await button.click({ timeout: 3000 }).then(() => true, () => false))) { dead.push(`${route}: ${b.name} cannot be pressed`); await page.goto(route); await settled(page); continue; }
        const worked = await expect.poll(async () => calls > before || page.url() !== at || (await page.locator("body").innerHTML()) !== html || (await page.evaluate(() => document.activeElement?.outerHTML.slice(0, 200))) !== focus && /input|select|textarea/.test(focus ?? ""), { timeout: 700, intervals: [50, 100] }).toBeTruthy().then(() => true, () => false);
        if (!worked && !(await chooser)) dead.push(`${route}: ${b.name}`);
        if (page.url() !== at) { await page.goto(route); await settled(page); await page.waitForTimeout(250); }
        else for (let n = 0; n < 2 && (await page.getByRole("dialog").count()); n++) await page.keyboard.press("Escape");
      }
    }
    expect(dead).toEqual([]);
  });

test("works from the keyboard: search, dialogs and focus", async ({ page }) => {
  await page.goto("/");
  await settled(page);
  await page.keyboard.press("Control+k");
  await expect(dialog(page)).toBeVisible();
  await page.keyboard.type("oak panels");
  await expect(dialog(page).getByText(/Removal of oak panels/).first()).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/matters\//);
  const button = page.getByRole("button", { name: "Add entry" }).first();
  await button.focus();
  await page.keyboard.press("Enter");
  await expect(dialog(page)).toBeVisible();
  for (let i = 0; i < 25; i++) { await page.keyboard.press("Tab"); expect(await page.evaluate(() => !document.activeElement || document.activeElement === document.body || !!document.activeElement.closest("dialog"))).toBe(true); }
  await page.keyboard.press("Escape");
  await expect(dialog(page)).toHaveCount(0);
  await expect(button).toBeFocused();
});

test("says so when the server cannot be reached, and recovers", async ({ page, context }) => {
  await page.goto("/time");
  await settled(page);
  await context.setOffline(true);
  await expect(page.getByText(/offline|cannot be reached/i).first()).toBeVisible();
  await context.setOffline(false);
  await expect(page.getByText(/offline|cannot be reached/i)).toHaveCount(0);
  await page.route("**/api/v1/clients?*", (r) => r.fulfill({ status: 500, contentType: "application/json", body: '{"code":"internal","message":"Something went wrong","request_id":"abc123"}' }));
  await page.goto("/clients");
  await expect(page.getByText("Something went wrong").first()).toBeVisible();
  await expect(page.getByText(/abc123/).first()).toBeVisible();
  await page.unroute("**/api/v1/clients?*");
  await page.getByRole("button", { name: "Try again" }).first().click();
  await expect(page.getByRole("link", { name: /Thornbury/ }).first()).toBeVisible();
});

test("a reader sees only the client they were given, and cannot change anything", async ({ page, browser }) => {
  const clients = (await api(page, "GET", "/clients?limit=50")).items as { id: string; name: string }[];
  const email = `reader${Date.now()}@consultant.example`;
  const user = await api(page, "POST", "/auth/users", { email, display_name: "Ines Moreau", password: "a long reader passphrase", role: "readonly" });
  await api(page, "POST", `/auth/users/${user.id}/access`, { client_id: clients.find((c) => c.name.startsWith("Brackenfield"))!.id });
  const context = await browser.newContext({ storageState: { cookies: [], origins: [] } });
  const reader = await context.newPage();
  const { totp } = await import("./helpers");
  await reader.goto("/");
  await reader.getByLabel("Email").fill(email);
  await reader.getByLabel("Password").fill("a long reader passphrase");
  await reader.getByRole("button", { name: "Sign in" }).click();
  await reader.getByLabel("Six-digit code").fill(totp(await reader.locator("code").innerText()));
  await reader.getByRole("button", { name: "Turn on" }).click();
  await reader.getByRole("button", { name: "I have stored these codes" }).click();
  await reader.getByRole("link", { name: "Clients" }).click();
  await expect(reader.getByRole("link", { name: /Brackenfield/ })).toBeVisible();
  await expect(reader.getByText(/Thornbury/)).toHaveCount(0);
  await expect(reader.getByRole("button", { name: "New client" })).toHaveCount(0);
  await reader.goto("/settings/audit");
  await expect(reader.getByText("Only the owner can open this page.")).toBeVisible();
  const panels = (await api(page, "GET", "/matters?limit=50")).items.find((x: { title: string }) => x.title.startsWith("Removal"));
  await reader.goto(`/matters/${panels.id}`);
  await expect(reader.getByText(/not found|does not exist/i).first()).toBeVisible();
  await context.close();
});
