import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, test, vi } from "vitest";
import type { S } from "@/lib/api";
import { ToastProvider } from "@/lib/data";
import { HearingSetup } from "./hearing";

vi.mock("@/lib/data", async (real) => ({ ...(await real<object>()), useSession: () => ({ owner: true, canWrite: true, me: { preferences: {} }, refresh: async () => {} }) }));

const offer = { switched_on: true, available: true, reason: null, most: "0.25", sensitive: false, sends: "", reads: false, names: ["J Marsh"] };
const review = { ...offer, approved_at: null, approved_most: null, approved_sensitive: null, approved_reads: null, requests: 0, ended: false, spent: "0", status: null, error: null, reviewed_at: null, model: null, held_back: 0, left_out: 0, suggested: 0, summary: null, points: [], warnings: [], citations: {}, sent: null };
const hearing = { version: 3, meeting_id: "m", state: "needs_confirmation", chair: "undecided", hearing_type: "disciplinary", run: null, progress: {} };
const meeting = { id: "m", client_id: "c", matter_id: "x", title: "Hearing" } as S["MeetingOut"];
let replies: Record<string, unknown>;
const sent: unknown[] = [];
beforeEach(() => {
  sent.length = 0;
  replies = { "/meetings/m/hearing": hearing, "/hearings/claude?client_id=c&matter_id=x": offer, "/meetings/m/hearing/claude": review };
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input instanceof Request ? input.url : input).replace(/.*\/api\/v1/, "");
    if ((init?.method ?? "GET") !== "GET") sent.push(JSON.parse(String(init!.body)));
    return new Response(JSON.stringify(replies[url] ?? {}), { status: 200, headers: { "content-type": "application/json" } });
  });
});
const show = () => render(<MemoryRouter><QueryClientProvider client={new QueryClient()}><ToastProvider><HearingSetup m={meeting} open /></ToastProvider></QueryClientProvider></MemoryRouter>);

test("the terms stand beside the button that approves them", async () => {
  show();
  expect(await screen.findByText(/also approves Claude's review of this one hearing.*at most £0.25/)).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Yes, I chair it" }));
  await waitFor(() => expect(sent).toEqual([{ chair: "me", claude: true, claude_names: ["J Marsh"] }]));
});

test("a hearing can be confirmed without Claude", async () => {
  show();
  await userEvent.click(await screen.findByRole("button", { name: "Yes, but without Claude" }));
  await waitFor(() => expect(sent).toEqual([{ chair: "me" }]));
});

test("when Claude is off, nothing is said about it and nothing is approved", async () => {
  replies["/hearings/claude?client_id=c&matter_id=x"] = { ...offer, switched_on: false, available: false, reason: "Off" };
  show();
  await userEvent.click(await screen.findByRole("button", { name: "Yes, I chair it" }));
  await waitFor(() => expect(sent).toEqual([{ chair: "me" }]));
  expect(screen.queryByText(/Claude/)).toBeNull();
});

test("points without a source are marked, and held-back passages are counted", async () => {
  replies["/meetings/m/hearing"] = { ...hearing, state: "ready", chair: "me" };
  replies["/meetings/m/hearing/claude"] = { ...review, approved_at: "2026-12-30T18:00:00Z", approved_most: "0.25", status: "completed", model: "small", spent: "0.01", held_back: 2, reviewed_at: "2026-12-31T04:00:00Z", sent: "[PERSON_1] said",
    points: [{ kind: "point", text: "Nobody checked the camera", supported: false, citations: [] }], suggested: 1 };
  show();
  expect(await screen.findByText(/Nobody checked the camera/)).toHaveTextContent("Unsupported");
  expect(screen.getByText(/2 passages about sensitive matters stayed on your server/)).toBeVisible();
  expect(screen.getByText(/1 question from Claude went to the Script tab/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Withdraw" })).toBeEnabled();
});

test("Claude can only be approved with the name that is kept out", async () => {
  replies["/hearings/claude?client_id=c&matter_id=x"] = { ...offer, reads: true, sensitive: true, most: "1.00", names: [] };
  show();
  expect(await screen.findByText(/whole text goes to Anthropic, also about health.*never sent.*at most £1.00/)).toBeVisible();
  const yes = screen.getByRole("button", { name: "Yes, I chair it" });
  expect(yes).toBeDisabled();
  await userEvent.type(screen.getByLabelText("Names of the person this hearing is about"), "Jonathan Marsh, Jonno");
  await userEvent.click(yes);
  await waitFor(() => expect(sent).toEqual([{ chair: "me", claude: true, claude_names: ["Jonathan Marsh", "Jonno"] }]));
});

test("an approval for quotations is not taken for the whole text", async () => {
  replies["/meetings/m/hearing"] = { ...hearing, state: "preparing", chair: "me" };
  replies["/meetings/m/hearing/claude"] = { ...review, reads: true, approved_at: "2026-12-30T18:00:00Z", approved_most: "0.25", approved_reads: false };
  show();
  expect(await screen.findByText(/only a review of short quotations/)).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Let Claude prepare this hearing" }));
  await waitFor(() => expect(sent).toEqual([{ claude: true, claude_names: ["J Marsh"] }]));
});
