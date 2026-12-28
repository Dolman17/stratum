import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { expect, test, vi } from "vitest";
import { Session, ToastProvider, type Me } from "@/lib/data";
import { isDate } from "@/lib/format";
import { Workbench } from "./workbench";

const item = (text: string, date?: string) => ({ type: "task", text, date, citations: [], supported: false });
const full = {
  job: { id: "j1", version: 1, task: "answer", mode: "hr_adviser", status: "completed", provider: "anthropic", instruction: "What is asked, and by when?", client_id: "c1", matter_id: null, omitted: [], estimated_tokens: 10, estimated_cost: "0", error: null, route_reason: null, created_at: "2026-12-28T17:00:00Z" },
  output: { content: { summary: "The client wants a review.", claims: [], draft: "", conflicts: [], gaps: [], items: [item("Reply", "end of January"), item("Send the draft", "5 January"), item("Meet", "2027-01-08"), item("Check", "2027-02-31"), item("File")] }, warnings: [], unsupported_count: 0, review: "pending", reviewed_at: null },
  runs: [], items: [], check_by_eye: [], redacted_context: "",
};

test("an answer opens when the AI gives a date in words", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.stubGlobal("fetch", async (input: RequestInfo | URL) => {
    const url = String(input instanceof Request ? input.url : input);
    return new Response(JSON.stringify(url.endsWith("/ai/jobs/j1") ? full : { items: [], total: 0 }), { status: 200, headers: { "content-type": "application/json" } });
  });
  render(<MemoryRouter initialEntries={["/ai/j1"]}><QueryClientProvider client={new QueryClient()}><Session.Provider value={{ me: { role: "owner", preferences: {} } as unknown as Me, refresh: async () => {} }}><ToastProvider><Routes><Route path="/ai/:id" element={<Workbench />} /></Routes></ToastProvider></Session.Provider></QueryClientProvider></MemoryRouter>);
  expect(await screen.findByText("The client wants a review.")).toBeVisible();
  expect(screen.getByText("Task, end of January (not an exact date, so none is saved)")).toBeVisible();
  expect(screen.getByText("Task, 5 January (not an exact date, so none is saved)")).toBeVisible(); // Not 5 Jan 2001, which is what a browser makes of it.
  expect(screen.getByText("Task, 8 Jan 2027")).toBeVisible();
  expect(screen.getByText("Task, 2027-02-31 (not an exact date, so none is saved)")).toBeVisible();
});

test("only a real calendar date counts as one", () => {
  expect(["2027-01-08", "2027-01-08T09:00:00Z", "2028-02-29"].every(isDate)).toBe(true);
  expect(["5 January", "end of January", "2027-02-29", "2027-13-01", "2027-01", "", null, undefined].some(isDate)).toBe(false);
});
