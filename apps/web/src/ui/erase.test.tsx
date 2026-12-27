import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import { ToastProvider } from "@/lib/data";
import { EraseBtn } from "./approval";

vi.mock("@/lib/data", async (real) => ({ ...(await real<object>()), useSession: () => ({ owner: true, canWrite: true }) }));
const approval = { id: "ap", version: 1, action: "record.erase", target_id: "notes:n1", status: "pending", payload_hash: "f".repeat(64), expires_at: "2027-01-02T09:00:00Z", summary: { record: "Call with Mara", removed: { Notes: 1 }, files: [], kept: [] } };
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

test("nothing is removed until the listed content is approved", async () => {
  const sent: string[] = [];
  const done = vi.fn();
  vi.stubGlobal("fetch", async (input: RequestInfo | URL) => {
    const url = String(input instanceof Request ? input.url : input);
    sent.push(url.replace(/.*\/api\/v1/, ""));
    return reply(approval);
  });
  render(<QueryClientProvider client={new QueryClient()}><ToastProvider><EraseBtn kind="notes" id="n1" name="Call with Mara" onDone={done} /></ToastProvider></QueryClientProvider>);
  await userEvent.click(screen.getByRole("button", { name: "Remove permanently: Call with Mara" }));
  const box = within(await screen.findByRole("dialog"));
  expect(box.getByText(/cannot be undone/)).toBeVisible();
  expect(sent).toEqual(["/ops/erase/request"]);
  await userEvent.click(box.getByRole("button", { name: "Approve and remove" }));
  await waitFor(() => expect(done).toHaveBeenCalledOnce());
  expect(sent).toEqual(["/ops/erase/request", "/approvals/ap/decide", "/approvals/ap/execute"]);
});

test("a refusal is explained and opens no approval", async () => {
  vi.stubGlobal("fetch", async () => reply({ code: "cannot_erase", message: "A legal hold is in place. End the hold first", field_errors: {} }, 409));
  render(<QueryClientProvider client={new QueryClient()}><ToastProvider><EraseBtn kind="notes" id="n1" name="Call" /></ToastProvider></QueryClientProvider>);
  await userEvent.click(screen.getByRole("button", { name: /Remove permanently/ }));
  expect(await screen.findByText(/A legal hold is in place/)).toBeVisible();
  expect(screen.queryByRole("dialog")).toBeNull();
});
