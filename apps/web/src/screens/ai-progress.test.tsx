import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { AiProgress, span } from "./ai-progress";

const item = { key: "reading", title: "Reading the documents", state: "running", text: "94 of 108 documents", percent: 81, detail: "Now E17 Statement.pdf, part 3 of 12, with Claude", since: new Date(Date.now() - 4 * 60_000).toISOString(), minutes_left: 130, meeting_id: null };
let items: object[];
beforeEach(() => vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ active: true, items }), { status: 200, headers: { "content-type": "application/json" } })));
const show = (meetingId?: string) => render(<QueryClientProvider client={new QueryClient()}><AiProgress matterId="m" meetingId={meetingId} /></QueryClientProvider>);

test("the bar says how far it is, what is being read and how long is left", async () => {
  items = [item];
  show();
  expect(await screen.findByRole("progressbar", { name: "Reading the documents" })).toHaveAttribute("aria-valuenow", "81");
  expect(screen.getByText(/94 of 108 documents, 81%/)).toBeVisible();
  expect(screen.getByText(/Now E17 Statement.pdf, part 3 of 12, with Claude. This part has taken 4 minutes so far. About 2 hours left at this pace./)).toBeVisible();
});

test("a step that cannot be measured shows no number, and one that waits says why", async () => {
  items = [{ ...item, key: "policies", title: "Comparing the policies", text: "Working", percent: null, detail: null, minutes_left: null, since: null }, { ...item, key: "script", title: "Writing the script", state: "waiting", text: "Waiting for the other AI work of this case", percent: null, detail: null, since: null, minutes_left: null }];
  show();
  expect(await screen.findByRole("progressbar", { name: "Comparing the policies" })).not.toHaveAttribute("aria-valuenow");
  expect(screen.getByText("Waiting for the other AI work of this case")).toBeVisible();
  expect(screen.getAllByRole("progressbar")).toHaveLength(1);
});

test("a hearing shows its own script and not that of another", async () => {
  items = [item, { ...item, key: "script", title: "Writing the script", meeting_id: "other" }];
  show("mine");
  expect(await screen.findByText("Reading the documents")).toBeVisible();
  expect(screen.queryByText("Writing the script")).toBeNull();
  expect([span(1), span(59), span(90), span(60 * 72)]).toEqual(["1 minute", "59 minutes", "2 hours", "3 days"]);
});
