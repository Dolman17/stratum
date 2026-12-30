import { createHmac } from "node:crypto";
import { expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";

export const OWNER = { email: "owner@consultant.example", password: "a long e2e passphrase" };

/** The six digits an authenticator app would show. */
export function totp(secret: string, at = Date.now()): string {
  const bits = [...secret.replace(/=+$/, "")].map((c) => "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567".indexOf(c).toString(2).padStart(5, "0")).join("");
  const key = Buffer.from(bits.match(/.{8}/g)!.map((b) => parseInt(b, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(at / 30_000)));
  const mac = createHmac("sha1", key).update(counter).digest();
  return String((mac.readUInt32BE(mac[19] & 15) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}

/** Call the API as the signed-in person, for set-up and for checking what was stored. */
export async function api(page: Page | { request: APIRequestContext }, method: string, path: string, data?: unknown) {
  const me = await (await page.request.get("/api/v1/auth/me")).json();
  const reply = await page.request.fetch(`/api/v1${path}`, { method, data, headers: { "X-CSRF-Token": me.csrf_token, "Idempotency-Key": crypto.randomUUID(), Origin: "http://localhost:5180" } });
  expect(reply.ok(), `${method} ${path}: ${reply.status()} ${await reply.text()}`).toBeTruthy();
  return reply.status() === 204 ? null : reply.json();
}
export const matter = async (page: Page, title: string) => (await api(page, "GET", "/matters?limit=100")).items.find((m: { title: string }) => m.title === title);
export const dialog = (page: Page): Locator => page.getByRole("dialog");
export const toast = (page: Page, text: string | RegExp) => expect(page.getByText(text).last()).toBeVisible();

export const ROUTES = ["/", "/intake", "/advisory", "/cases", "/assignments", "/calendar?view=month", "/calendar?view=week", "/calendar?view=day", "/calendar?view=agenda", "/meetings", "/clients", "/documents", "/knowledge", "/knowledge?tab=research", "/knowledge?tab=notes", "/knowledge?tab=rates", "/time", "/cpd", "/ai?new=1", "/approvals", "/device",
  ...["account", "desktop", "integrations", "calendar-sync", "hearings", "ai", "archived", "system", "jobs", "schedules", "workflows", "people", "governance", "retention", "audit", "backups"].map((p) => `/settings/${p}`)];
/** The screens that show one record, in the order that `details` returns their addresses. */
export const DETAILS = ["message", "client", "meeting", "document", "source", "advisory matter", "case", "assignment", "case evidence", "case allegations", "case findings", "case documents", "case meetings", "case tasks", "case time"];
export async function details(page: Page) {
  const first = async (path: string) => (await api(page, "GET", path)).items[0].id as string;
  const matters = (await api(page, "GET", "/matters?limit=100")).items as { id: string; type: string }[];
  const kinds = ["advisory", "er_case", "assignment"].map((t) => matters.find((m) => m.type === t)!.id);
  return [`/intake/${await first("/intake")}`, `/clients/${await first("/clients")}`, `/meetings/${await first("/meetings")}`, `/documents/${await first("/documents")}`, `/sources/${await first("/sources")}`, ...kinds.map((id) => `/matters/${id}`),
    ...["evidence", "allegations", "findings", "documents", "meetings", "tasks", "time"].map((t) => `/matters/${kinds[1]}?tab=${t}`)];
}
export const settled = async (page: Page) => { await page.locator("h1").first().waitFor(); await expect(page.getByText(/^(Loading|Opening Stratum)…$/)).toHaveCount(0); };
