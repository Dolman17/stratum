import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, test, vi } from "vitest";
import { ToastProvider } from "@/lib/data";
import { Register } from "./register";

const row = (reference: string, state: string, why: string) => ({ id: reference, reference, title: `${reference}.pdf`, state, why, from: "July 2026", from_where: "its file name", citation_id: null });
const overview = { summary: "Stratum compared the dates: 1 policy applied by its dates", checked_at: "2027-01-01T10:00:00Z", by: null, events_from: "2026-11-02", events_to: "2026-11-02", events: [{ first: "2026-11-02", last: "2026-11-02", reference: "Allegation 1", citation_id: null }] };
let policies: object;
const posted: string[] = [];
beforeEach(() => {
  posted.length = 0;
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input instanceof Request ? input.url : input).replace(/.*\/api\/v1/, "");
    if ((init?.method ?? (input instanceof Request ? input.method : "GET")) !== "GET") posted.push(url);
    return new Response(JSON.stringify({ rows: [], coverage: { complete: true, documents: 1, summary: "All read", missing: [] }, policy_warnings: [], local_ai: null, policies }), { status: 200, headers: { "content-type": "application/json" } });
  });
});
const show = () => render(<MemoryRouter><QueryClientProvider client={new QueryClient()}><ToastProvider><Register matterId="m" open /></ToastProvider></QueryClientProvider></MemoryRouter>);

test("what was worked out is one line, with each reason behind it and no claim that somebody confirmed it", async () => {
  policies = { ...overview, rows: [row("P1", "applies", "From July 2026, before the events"), row("P2", "copy", "The same text as P1, which is used instead")] };
  show();
  await userEvent.click(await screen.findByText(/1 policy applied by its dates/));
  expect(screen.getByText(/From July 2026, before the events/)).toBeVisible();
  expect(screen.getByText("Copy, not used")).toBeVisible();
  expect(screen.getByText(/Nobody has confirmed these/)).toBeVisible();
  expect(screen.queryByRole("button", { name: "Let Stratum work out which applied" })).toBeNull();
});

test("policies that were not compared yet take one press", async () => {
  policies = { ...overview, summary: null, rows: [row("P1", "waiting", "Not compared yet")] };
  show();
  await userEvent.click(await screen.findByRole("button", { name: "Let Stratum work out which applied" }));
  await waitFor(() => expect(posted).toEqual(["/matters/m/policies/check"]));
});
