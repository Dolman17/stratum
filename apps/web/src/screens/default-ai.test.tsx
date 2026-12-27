import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, test, vi } from "vitest";
import { Session, ToastProvider, type Me } from "@/lib/data";
import { Act } from "@/ui/kit";
import { runAi, useAiDone } from "@/ui/ai";
import { AiSettings } from "./settings-ai";

const sent: { method: string; url: string; body: Record<string, unknown> | null }[] = [];
let budget: Record<string, unknown>;
let role: string;
beforeEach(() => {
  sent.length = 0; role = "owner";
  budget = { monthly_cap: "10.00", per_task_cap: "0.50", enabled_providers: ["anthropic"], terms_verified: ["anthropic"], default_provider: "local", spent_this_month: "0", jobs_this_month: 0 };
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input instanceof Request ? input.url : input); const method = init?.method ?? "GET";
    if (method !== "GET") sent.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : null });
    const body = url.endsWith("/ai/budget") ? budget : url.endsWith("/installed") ? { ollama: [], whisper: [], downloads: [] } : url.includes("/ai/models") ? { items: [] } : url.endsWith("/ai/benchmarks") ? { rows: [], runs: [], results: [], benchmarks: [], recording: null } : url.endsWith("/ai/jobs") ? { job: { id: "j1", version: 1 } } : [];
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  });
});
const show = (ui: React.ReactNode) => render(<MemoryRouter><QueryClientProvider client={new QueryClient()}><Session.Provider value={{ me: { role } as Me, refresh: async () => {} }}><ToastProvider>{ui}</ToastProvider></Session.Provider></QueryClientProvider></MemoryRouter>);

test("the owner chooses which AI new requests use", async () => {
  show(<AiSettings />);
  expect(await screen.findByText("Local model on this server")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Change AI and budget" }));
  const box = within(screen.getByRole("dialog"));
  await userEvent.selectOptions(box.getByLabelText(/AI for new requests/), "Claude API");
  await userEvent.click(box.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent[0]).toMatchObject({ method: "PUT", body: { default_provider: "anthropic", enabled_providers: ["anthropic"], terms_verified: ["anthropic"], monthly_cap: "10.00" } }));
});

function Button() { return <Act run={() => runAi({ task: "chronology" })} done={useAiDone("The local model is reading the note")}>Suggest</Act>; }

test("a button says that an outside request waits for approval", async () => {
  budget.default_provider = "anthropic";
  show(<Button />);
  await waitFor(async () => { await userEvent.click(screen.getByRole("button", { name: "Suggest" })); expect(screen.getAllByText("Not sent yet. Open the AI workbench to read and approve the exact text").length).toBeGreaterThan(0); });
  expect(sent[0]?.body).toEqual({ provider: "default", task: "chronology" });
});

test("a button says that the local model is working", async () => {
  show(<Button />);
  await waitFor(async () => { await userEvent.click(screen.getByRole("button", { name: "Suggest" })); expect(screen.getAllByText("The local model is reading the note").length).toBeGreaterThan(0); });
});

test("a team member's request stays on this server, and says so", async () => {
  budget.default_provider = "anthropic"; role = "member";
  show(<Button />);
  await userEvent.click(screen.getByRole("button", { name: "Suggest" }));
  expect(await screen.findByText("The local model is reading the note")).toBeVisible();
});
