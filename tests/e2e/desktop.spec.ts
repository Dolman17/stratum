import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { api, matter } from "./helpers";

const examples = join(process.cwd(), "apps/desktop/target/debug/examples");
const program = join(examples, "server_check");

// This is the Windows app's own sign-in, spool and upload code. Only real sound devices are missing.
test("the Windows app signs in by code, and an interrupted recording upload resumes with a matching checksum", async ({ page }) => {
  test.skip(!existsSync(program), "Build it first: cargo build -p capture-core --example server_check");
  const m = await matter(page, "Removal of oak panels without a stock record");
  const meeting = await api(page, "POST", "/meetings", { matter_id: m.id, title: "Recorded call", meeting_type: "investigation_interview", starts_at: "2026-05-01T09:00:00Z", ends_at: "2026-05-01T10:00:00Z", capture_mode: "recording_only", capture_permission: "granted" });
  const child = spawn(program, ["127.0.0.1:8180", meeting.id, mkdtempSync(join(tmpdir(), "spool-"))]);
  let output = "";
  child.stdout.on("data", (d) => (output += d));
  child.stderr.on("data", (d) => (output += d));
  const ended = new Promise((r) => child.on("exit", r));
  await expect.poll(() => output).toMatch(/code \S+/);
  await page.goto("/device");
  await page.getByRole("textbox").first().fill(/code (\S+)/.exec(output)![1]);
  await page.getByRole("button", { name: /Approve|Connect|Allow/ }).click();
  expect(await ended, output).toBe(0);
  expect(output).toContain("interrupted after");
  expect(output).toContain("done");
  const [recording] = await api(page, "GET", `/meetings/${meeting.id}/recordings`);
  expect(recording).toMatchObject({ status: "verified", track: "microphone", sample_rate: 16000 });
  await page.goto(`/meetings/${meeting.id}?tab=transcript`);
  await expect(page.getByText(/microphone-.*\.wav/)).toBeVisible();
});

test("the Windows app makes, downloads and checks an encrypted backup, and the server records the copy", async ({ page }) => {
  const check = join(examples, "backup_check");
  test.skip(!existsSync(check), "Build it first: cargo build -p capture-core --example backup_check");
  const folder = mkdtempSync(join(tmpdir(), "backups-"));
  const child = spawn(check, ["http://127.0.0.1:8180", folder]);
  let output = "";
  child.stdout.on("data", (d) => (output += d));
  child.stderr.on("data", (d) => (output += d));
  const ended = new Promise((r) => child.on("exit", r));
  await expect.poll(() => output).toMatch(/code \S+/);
  await page.goto("/device");
  await page.getByRole("textbox").first().fill(/code (\S+)/.exec(output)![1]);
  await page.getByRole("button", { name: /Approve|Connect|Allow/ }).click();
  expect(await ended, output).toBe(0);
  const name = /saved (\S+)/.exec(output)![1];
  const raw = readFileSync(join(folder, "Stratum", "Backups", name));
  const run = (await api(page, "GET", "/ops/backups")).find((b: { filename: string }) => b.filename === name);
  expect(createHash("sha256").update(raw).digest("hex")).toBe(run.sha256);
  expect(raw.includes("Rowan Ashdown") || raw.includes("owner@consultant.example")).toBe(false);
  await page.goto("/settings/backups");
  await expect(page.getByRole("row", { name: new RegExp(name) })).toContainText("Backup test computer");
  await page.goto("/settings/audit");
  await expect(page.getByText(/copy.verified/i).first()).toBeVisible();
});
