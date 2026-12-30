import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, test, vi } from "vitest";
import { ToastProvider } from "@/lib/data";
import { CaseFolders } from "./case-folders";

const page = (path: string, names: string[], next: string | null = null) => ({ path, files: 0, next_cursor: next, breadcrumbs: [{ name: "Dropbox", path: "" }, ...(path ? [{ name: path.slice(1), path }] : [])], folders: names.map((n) => ({ id: n, name: n, path: `${path}/${n}`, available: n !== "Taken", reason: n === "Taken" ? "It already belongs to another case" : null })) });
vi.mock("@/lib/data", async (real) => ({ ...(await real<object>()), useSession: () => ({ owner: true, canWrite: true }) }));

const look = { account: "rowan@consultant.example", folder_id: "id:1", name: "Case 12", path: "/Case 12", recursive: true, problem: null, files: 5, folders: 2, size: 1000, more: false, kinds: { pdf: 4, raw: 1 }, not_readable_count: 1, not_readable: ["photo.raw"], already_shared: 0 };
let browse: (cursor: string | null, path: string) => Response;
const sent: { url: string; body: Record<string, unknown> }[] = [];
const json = (x: unknown, status = 200) => new Response(JSON.stringify(x), { status, headers: { "content-type": "application/json" } });
beforeEach(() => {
  sent.length = 0;
  browse = (cursor) => json(cursor ? page("", ["Case 12"]) : page("", ["Taken", "Case 11"], "more"));
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input instanceof Request ? input.url : input), "http://x"); const path = url.pathname.replace("/api/v1", "");
    if ((init?.method ?? "GET") !== "GET") sent.push({ url: path, body: JSON.parse(String(init!.body)) });
    if (path === "/folders/accounts") return json([{ id: "acc", name: "rowan@consultant.example", status: "connected" }]);
    if (path === "/folders/browse") return browse(url.searchParams.get("cursor"), url.searchParams.get("path") ?? "");
    if (path === "/folders/preview") return json(look);
    return json([]);
  });
});
const show = async () => {
  render(<MemoryRouter><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider><CaseFolders clientId="cl" matterId="ma" open /></ToastProvider></QueryClientProvider></MemoryRouter>);
  await userEvent.click(await screen.findByRole("button", { name: "Link Dropbox folder" }));
  return within(screen.getByRole("dialog"));
};

test("a folder is checked before it is linked, and more folders are asked for page by page", async () => {
  const box = await show();
  expect(await box.findByRole("button", { name: "Choose Taken" })).toBeDisabled();
  expect(box.getByText("It already belongs to another case")).toBeVisible();
  await userEvent.click(box.getByRole("button", { name: "Show more folders" }));
  await userEvent.click(await box.findByRole("button", { name: "Choose Case 12" }));
  expect(await box.findByText(/5 files in 2 folders/)).toBeVisible();
  expect(box.getByText(/photo.raw/)).toBeVisible();
  expect(sent.map((x) => x.url)).toEqual(["/folders/preview"]);
  await userEvent.click(box.getByRole("button", { name: "Link this folder" }));
  expect(sent[1]).toMatchObject({ url: "/folders", body: { folder_id: "id:1", matter_id: "ma", purpose: "evidence", recursive: true, matters: [] } });
});

test("a path can be typed when the folders cannot be shown", async () => {
  browse = () => json({ code: "provider_error", message: "Dropbox did not answer" }, 409);
  const box = await show();
  expect(await box.findByText(/Dropbox did not answer/)).toBeVisible();
  await userEvent.type(box.getByLabelText(/Or type the folder's path/), "/Case 12");
  await userEvent.click(box.getByRole("button", { name: "Check path" }));
  expect(await box.findByRole("button", { name: "Link this folder" })).toBeEnabled();
  expect(sent[0]!.body).toMatchObject({ path: "/Case 12", account_id: "acc", client_id: "cl" });
});
