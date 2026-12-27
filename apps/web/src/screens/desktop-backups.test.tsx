import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { ToastProvider } from "@/lib/data";

const calls = vi.hoisted(() => ({ list: [] as [string, unknown][], fail: null as string | null, view: {} as Record<string, unknown>, send: (_: unknown) => {} }));
vi.mock("@/lib/desktop", () => ({
  desktop: {
    available: true,
    call: async (name: string, args?: unknown) => {
      calls.list.push([name, args]);
      if (name === "backup_view") return structuredClone(calls.view);
      if (name === "backup_now" && calls.fail) throw calls.fail;
      if (name === "backup_choose_folder") return "E:\\Backups";
      if (name === "backup_test_reminder") return "later";
      return null;
    },
    on: async (_: string, f: (p: unknown) => void) => { calls.send = f; return () => {}; },
  },
}));
import { LocalBackups } from "./desktop-backups";

const saved = { id: "a", outcome: "verified", at: "2026-01-15T09:01:00Z", path: "C:\\Users\\R\\Documents\\Stratum\\Backups\\stratum-20260115T090000Z-computer.tar", size: 5_000_000, verified_at: "2026-01-15T09:02:00Z", message: null, present: true };
beforeEach(() => {
  calls.list = []; calls.fail = null;
  calls.view = {
    settings: { reminder: { enabled: true, time: "09:00", zone: "Europe/London", snooze_minutes: 60 }, folder: "C:\\Users\\R\\Documents\\Stratum\\Backups", keep: null },
    start_with_windows: false, progress: null, next_reminder: "2099-07-16T08:00:00Z", last_success: saved.at, last_verified: saved.verified_at, copies: [saved],
  };
});
const show = async () => {
  render(<QueryClientProvider client={new QueryClient()}><ToastProvider><LocalBackups /></ToastProvider></QueryClientProvider>);
  await screen.findByRole("button", { name: "Back up now" });
};
const called = (name: string) => calls.list.filter((c) => c[0] === name);

test("shows the last backup, the last check and the next reminder in London time", async () => {
  await show();
  expect(screen.getByText("Last successful backup").nextSibling).toHaveTextContent("15 Jan 2026, 09:01");
  expect(screen.getByText("Last verified backup").nextSibling).toHaveTextContent("15 Jan 2026, 09:02");
  expect(screen.getByText("Next reminder").nextSibling).toHaveTextContent("16 Jul 2099, 09:00");
});

test("a failure keeps its reason on screen and offers Retry and Later", async () => {
  await show();
  calls.fail = "Tailscale is probably disconnected.";
  await userEvent.click(screen.getByRole("button", { name: "Back up now" }));
  const note = await screen.findByRole("alert");
  expect(note).toHaveTextContent("Tailscale is probably disconnected.");
  expect(note).toHaveTextContent("Your earlier backups are safe");
  calls.fail = null;
  await userEvent.click(within(note).getByRole("button", { name: "Retry" }));
  expect(called("backup_now")).toHaveLength(2);
  expect(screen.queryByRole("alert")).toBeNull();
  calls.fail = "Off";
  await userEvent.click(screen.getByRole("button", { name: "Back up now" }));
  await userEvent.click(within(await screen.findByRole("alert")).getByRole("button", { name: "Later" }));
  expect(called("backup_later")).toHaveLength(1);
});

test("progress is shown and a second backup cannot be started", async () => {
  await show();
  act(() => calls.send({ step: "downloading", done: 25, total: 100 }));
  expect(await screen.findByRole("progressbar")).toHaveAttribute("aria-valuenow", "25");
  expect(screen.getByRole("button", { name: "Back up now" })).toBeDisabled();
  act(() => calls.send(null));
  expect(screen.queryByRole("progressbar")).toBeNull();
});

test("settings are saved together, with a folder chosen in Windows", async () => {
  await show();
  await userEvent.click(screen.getByRole("button", { name: "Change folder" }));
  expect(screen.getByLabelText(/Backup folder/)).toHaveValue("E:\\Backups");
  await userEvent.clear(screen.getByLabelText(/Later waits/));
  await userEvent.type(screen.getByLabelText(/Later waits/), "30");
  await userEvent.click(screen.getByLabelText(/Start Stratum with Windows/));
  await userEvent.click(screen.getByRole("button", { name: "Save backup settings" }));
  expect(called("backup_settings")[0][1]).toEqual({ startWithWindows: true, settings: { reminder: { enabled: true, time: "09:00", zone: "Europe/London", snooze_minutes: 30 }, folder: "E:\\Backups", keep: null } });
});

test("old backups are kept unless a limit is switched on", async () => {
  await show();
  expect(screen.queryByLabelText(/How many to keep/)).toBeNull();
  await userEvent.click(screen.getByLabelText(/Remove old backups/));
  expect(screen.getByLabelText(/How many to keep/)).toHaveValue(30);
  await userEvent.click(screen.getByRole("button", { name: "Save backup settings" }));
  expect(called("backup_settings")[0][1]).toMatchObject({ settings: { keep: 30 } });
});

test("a saved file can be checked again, and a missing or damaged one is marked", async () => {
  calls.view.copies = [{ ...saved, id: "b", outcome: "damaged", message: "The file has changed since it was downloaded" }, { ...saved, id: "c", present: false }, saved];
  await show();
  const rows = screen.getAllByRole("row").slice(1);
  expect(rows[0]).toHaveTextContent("The file has changed since it was downloaded");
  expect(rows[1]).toHaveTextContent("Not in its folder");
  await userEvent.click(within(rows[2]).getByRole("button", { name: /Check/ }));
  expect(called("backup_check")[0][1]).toEqual({ id: "a" });
});

test("the test reminder says which button was chosen and that nothing changed", async () => {
  await show();
  await userEvent.click(screen.getByRole("button", { name: "Test reminder" }));
  expect(await screen.findByText(/You chose Later/)).toHaveTextContent("Nothing was changed");
});
