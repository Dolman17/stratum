import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, test, vi } from "vitest";
import { ToastProvider } from "@/lib/data";

const app = vi.hoisted(() => ({ available: true, opened: [] as unknown[] }));
vi.mock("@/lib/desktop", () => ({ desktop: { get available() { return app.available; }, base: () => "https://stratum.example.ts.net", token: async () => "t", forget: () => {}, call: async (name: string, args: unknown) => { app.opened.push([name, args]); }, on: async () => () => {} } }));
import { Connections } from "./connections";

const google = { provider: "google", label: "Google", configured: true, source: "app", client_id: "app-1", tenant: null, saved_at: "2026-01-15T09:00:00Z", redirect_uri: "https://stratum.example.ts.net/api/v1/integrations/callback", scope_sets: { read: ["r"] }, accounts: [] as unknown[] };
const sent: { method: string; url: string; body: unknown }[] = [];
let rows: unknown[];
beforeEach(() => {
  sent.length = 0; app.opened = []; app.available = true; rows = [google];
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input instanceof Request ? input.url : input); const method = init?.method ?? "GET";
    if (method !== "GET") sent.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : null });
    const body = url.endsWith("/connect") ? { url: "https://accounts.google.com/o/oauth2/v2/auth?x=1" } : url.endsWith("/crm") ? { detail: "No CRM is connected." } : rows;
    return method === "PUT" ? new Response(null, { status: 204 }) : new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  });
});
const show = () => render(<MemoryRouter><QueryClientProvider client={new QueryClient()}><ToastProvider><Connections /></ToastProvider></QueryClientProvider></MemoryRouter>);

test("in the Windows app, Connect opens the person's browser and notices when it is finished", async () => {
  show();
  await userEvent.click(await screen.findByRole("button", { name: "Connect: read only" }));
  await screen.findByText(/Finish signing in to Google in your browser/);
  expect(app.opened).toEqual([["open_sign_in", { url: "https://accounts.google.com/o/oauth2/v2/auth?x=1" }]]);
  expect(sent[0]?.body).toEqual({ scope_set: "read", desktop: true });
  rows = [{ ...google, accounts: [{ id: "a", version: 1, external_account: "rowan@consultant.example", status: "connected", capabilities: {}, config: {}, last_success_at: null, last_error: null }] }];
  await waitFor(() => expect(screen.queryByText(/Finish signing in/)).toBeNull(), { timeout: 6000 });
  expect(screen.getByText("rowan@consultant.example")).toBeVisible();
}, 10_000);

test("a provider is set up here, with its return address and without showing the saved secret", async () => {
  rows = [{ ...google, configured: false, source: null, client_id: null, saved_at: null }];
  show();
  await userEvent.click(await screen.findByRole("button", { name: "Set up Google" }));
  const box = within(screen.getByRole("dialog"));
  expect(box.getByText(google.redirect_uri)).toBeVisible();
  await userEvent.type(box.getByLabelText("Client ID"), "app-9");
  await userEvent.type(box.getByLabelText("Client secret"), "synthetic");
  await userEvent.click(box.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent).toEqual([{ method: "PUT", url: expect.stringContaining("/integrations/google/setup"), body: { client_id: "app-9", client_secret: "synthetic" } }]));
});

test("saving again without a secret keeps the saved one", async () => {
  show();
  await userEvent.click(await screen.findByRole("button", { name: "Change Google setup" }));
  const box = within(screen.getByRole("dialog"));
  expect(box.getByLabelText(/Client secret/)).toHaveValue("");
  await userEvent.click(box.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent[0]?.body).toEqual({ client_id: "app-1" }));
});

test("warns when the server's own address is not the one in use, because the provider would return to the wrong place", async () => {
  rows = [{ ...google, redirect_uri: "https://old.example.ts.net/api/v1/integrations/callback" }];
  show();
  expect(await screen.findByText(/returns to https:\/\/old.example.ts.net/)).toBeVisible();
});
