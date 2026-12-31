import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { S } from "@/lib/api";
import { ToastProvider } from "@/lib/data";
import { panelSize, type Hearing } from "./hearing";
import { HearingPanel } from "./hearing-panel";

vi.mock("@/lib/data", async (real) => ({ ...(await real<object>()), useSession: () => ({ owner: true, canWrite: true, me: { preferences: { theme: "dark" } }, refresh: async () => {} }) }));

const block = (id: string, text: string, more: object = {}) => ({ id, type: "question", text, citations: [], basis: "verified", ...more });
const script = (number: number, text = "Did you see the note?") => ({ id: `s${number}`, number, sections: [
  { id: "opening", title: "Opening", kind: "opening", summary: null, blocks: [block("a", "Welcome.", { type: "say" })] },
  { id: "one", title: "Allegation 1", kind: "issue", summary: "Two pallets", blocks: [block("b", text, { citations: ["c1"] }), block("c", "Anything else?")] },
], citations: { c1: { id: "c1", reference: "E3", version: 2, title: "Statement.docx", where: "paragraph 2", state: "current" } } });
const cited = { id: "c1", reference: "E3", version: 2, title: "Statement.docx", where: "paragraph 2", state: "current", state_note: null, limitation: null, mime: "application/msword", locator: {}, before: "I was there. ", passage: "I saw two pallets leave", after: ".", truncated: false, source_version_id: "v" };
const hearing = { state: "started", progress: {}, detail: null } as unknown as Hearing;
const meeting = { id: "m", title: "Hearing, J Marsh" } as S["MeetingOut"];
let replies: Record<string, unknown>;
let down = false;
const sent: { url: string; body: unknown }[] = [];
beforeEach(() => {
  sent.length = 0; down = false; localStorage.clear();
  replies = { "/meetings/m/script": script(1), "/meetings/m/record": { number: null }, "/citations/c1": cited };
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input instanceof Request ? input.url : input).replace(/.*\/api\/v1/, "");
    if ((init?.method ?? "GET") !== "GET") { if (down) throw new TypeError("no network"); sent.push({ url, body: JSON.parse(String(init!.body)) }); }
    return new Response(JSON.stringify(replies[url] ?? {}), { status: 200, headers: { "content-type": "application/json" } });
  });
});
function show(h = hearing) {
  const cache = new QueryClient();
  const all = (x: Hearing) => <MemoryRouter><QueryClientProvider client={cache}><ToastProvider><HearingPanel m={meeting} h={x} time={<span>10:00</span>} open more={null} /></ToastProvider></QueryClientProvider></MemoryRouter>;
  const { rerender } = render(all(h));
  return { cache, again: (x: Hearing) => rerender(all(x)) };
}
const current = () => document.querySelector<HTMLElement>("[aria-current=step]")!;

test("the script is read by keyboard, and evidence opens inside the panel and gives the focus back", async () => {
  show();
  await screen.findByText("Welcome.");
  await userEvent.click(screen.getByText("Welcome."));
  current().focus();
  await userEvent.keyboard("n");
  expect(current()).toHaveTextContent("Did you see the note?");
  expect(current()).toHaveFocus();
  await userEvent.keyboard("e");
  const evidence = await screen.findByRole("region", { name: "Evidence" });
  expect(await within(evidence).findByText("I saw two pallets leave")).toBeVisible();
  expect(within(evidence).getByText(/Version 2, paragraph 2/)).toBeVisible();
  expect(current()).toHaveTextContent("Did you see the note?");
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("region", { name: "Evidence" })).toBeNull();
  expect(current()).toHaveFocus();
});

test("typing a note never works as a shortcut", async () => {
  show();
  await userEvent.click(await screen.findByText("Welcome."));
  await userEvent.click(screen.getByText("Note on this part (optional)"));
  await userEvent.type(screen.getByLabelText("Note on: Welcome."), "case notes");
  expect(current()).toHaveTextContent("Welcome.");
  expect(screen.getByText("Note: case notes")).toBeVisible();
  await waitFor(() => expect(sent.at(-1)?.body).toMatchObject({ block_id: "a", note: "case notes" }));
});

test("reading goes on when progress cannot be saved, and it is saved later", async () => {
  down = true;
  show();
  await screen.findByText("Welcome.");
  await userEvent.click(screen.getByRole("button", { name: "Covered" }));
  expect(current()).toHaveTextContent("Did you see the note?");
  await userEvent.click(await screen.findByRole("button", { name: "Save now" }));
  expect(sent).toEqual([]);
  down = false;
  await userEvent.click(screen.getByRole("button", { name: "Save now" }));
  await waitFor(() => expect(sent.map((x) => x.body)).toEqual(expect.arrayContaining([{ block_id: "a", state: "covered" }, { current: "b" }])));
  await waitFor(() => expect(screen.queryByText(/Not saved yet/)).toBeNull());
});

test("a new script never changes the words on screen while the hearing runs", async () => {
  const { cache } = show();
  await screen.findByText("Did you see the note?");
  replies["/meetings/m/script"] = script(2, "Did you read the note?");
  await cache.invalidateQueries();
  await userEvent.click(await screen.findByRole("button", { name: "Show the new version" }));
  expect(await screen.findByText("Did you read the note?")).toBeVisible();
});

test("the panel opens where the chair was, with the text size that was chosen", async () => {
  localStorage.setItem("panel.size", "20");
  show({ ...hearing, progress: { current: "c", blocks: { b: { state: "flagged" } } } } as Hearing);
  expect(await screen.findByText("Part 3 of 3, 1 marked")).toBeVisible();
  expect(current()).toHaveTextContent("Anything else?");
  expect(document.querySelector<HTMLElement>("[style*='--script-size']")!.style.getPropertyValue("--script-size")).toBe("20px");
});

const cased = { ...meeting, matter_id: "k", client_id: "c", starts_at: "2026-12-30T10:00:00Z", notes: null } as unknown as S["MeetingOut"];
function caseFile() {
  replies["/matters/k/register"] = { rows: [], coverage: { complete: true }, policy_warnings: [] };
  const page = (items: object[]) => ({ items, next_cursor: null });
  vi.stubGlobal("fetch", ((plain) => async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input instanceof Request ? input.url : input);
    const reply = (x: unknown) => new Response(JSON.stringify(x), { status: 200, headers: { "content-type": "application/json" } });
    if ((init?.method ?? "GET") === "GET") {
      if (url.includes("/participants")) return reply(page([{ id: "p", name: "Lee Frost", role: "companion", adjustments: "A break every 45 minutes" }]));
      if (url.includes("/suggestions")) return reply(page(url.includes("status=proposed") ? [{ id: "x", kind: "conflicting", text: "One pallet left", status: "proposed", citation_id: null }, { id: "y", kind: "conflicting", text: "Two pallets left", status: "proposed", citation_id: "c1", reference: "E3" }] : []));
      if (url.endsWith("/meetings/m")) return reply({ ...cased, notes: "Written in the main window", version: 7 });
    }
    return (plain as typeof fetch)(input, init);
  })(globalThis.fetch));
  render(<MemoryRouter><QueryClientProvider client={new QueryClient()}><ToastProvider><HearingPanel m={cased} h={hearing} time={null} open more={null} /></ToastProvider></QueryClientProvider></MemoryRouter>);
}

test("the case view shows adjustments, and says what AI found without a source or a check", async () => {
  caseFile();
  await screen.findByText("Welcome.");
  await userEvent.keyboard("2");
  expect(await screen.findByText("A break every 45 minutes")).toBeVisible();
  expect(await screen.findAllByText("You have not checked this yet")).toHaveLength(2);
  expect(screen.getAllByText(/Unsupported: no source is linked/)).toHaveLength(1);
  await userEvent.click(screen.getByRole("button", { name: "E3" }));
  expect(await screen.findByText("I saw two pallets leave")).toBeVisible();
});

test("a note keeps what was written elsewhere, and a flagged part can be found again", async () => {
  caseFile();
  await screen.findByText("Welcome.");
  await userEvent.click(screen.getByRole("button", { name: "Flag" }));
  await userEvent.click(screen.getByRole("button", { name: "Next part" }));
  await userEvent.click(screen.getByRole("button", { name: /^Notes/ }));
  await userEvent.type(screen.getByLabelText("A note with the time"), "Asked 2 things");
  expect(screen.getByRole("button", { name: /^Notes/ })).toHaveAttribute("aria-pressed", "true"); // Typing a 2 is not a shortcut.
  await userEvent.click(screen.getByRole("button", { name: "Save note" }));
  await waitFor(() => expect(sent.find((x) => x.url === "/meetings/m")?.body).toEqual({ notes: expect.stringMatching(/^Written in the main window\n\[.*\d\d:\d\d\] Asked 2 things$/) }));
  await userEvent.click(screen.getByRole("button", { name: /^Go to this part: Welcome/ }));
  expect(current()).toHaveTextContent("Welcome.");
});

const resize = (width: number, height: number) => act(() => { Object.assign(window, { innerWidth: width, innerHeight: height }); window.dispatchEvent(new Event("resize")); });
afterEach(() => { Object.assign(window, { innerWidth: 1024, innerHeight: 768 }); });

test("a large window shows everything at once, and a half-written note survives a change of size", async () => {
  Object.assign(window, { innerWidth: 1780, innerHeight: 1300 });
  caseFile();
  expect(await screen.findByText("Welcome.")).toBeVisible();
  for (const name of ["Script", "Case", "Documents of this case", "What if", "Notes"]) expect(screen.getByRole("region", { name })).toBeVisible();
  expect(screen.queryByRole("group", { name: "What to show" })).toBeNull();
  await userEvent.click(await within(screen.getByRole("region", { name: "Case" })).findByRole("button", { name: "E3" }));
  expect(await screen.findByText("I saw two pallets leave")).toBeVisible();
  expect(screen.getByText("Welcome.")).toBeVisible();
  await userEvent.keyboard("{Escape}5");
  expect(screen.getByRole("region", { name: "Notes" })).toHaveFocus();
  await userEvent.type(screen.getByLabelText("A note with the time"), "Half a note");
  resize(460, 820);
  await userEvent.click(screen.getByRole("button", { name: /^Notes/ }));
  expect(screen.getByLabelText("A note with the time")).toHaveValue("Half a note");
});

test("the panel leaves room for the call on a large screen and stays small on others", () => {
  expect(panelSize({ availWidth: 2560, availHeight: 1392 })).toBe("width=1792,height=1392,left=768,top=0");
  expect(panelSize({ availWidth: 1920, availHeight: 1040, availLeft: 2560 })).toBe("width=1280,height=1040,left=3200,top=0");
  expect(panelSize({ availWidth: 1536, availHeight: 824 })).toBe("width=500,height=860");
});
