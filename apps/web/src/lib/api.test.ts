import { afterEach, expect, it, vi } from "vitest";
import { ApiError, get, post, patch, setCsrf, urlFor, whenSignedOut } from "./api";

const reply = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
afterEach(() => vi.unstubAllGlobals());

it("fills the path, escapes it and drops empty filters", () => expect(urlFor("/matters/{id}/stages", { id: "a/b", q: "", client_id: undefined, limit: 5 })).toBe("/api/v1/matters/a%2Fb/stages?limit=5"));

it("sends the CSRF token, version and one key for a retried request", async () => {
  setCsrf("tok");
  const calls: RequestInit[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_: string, init: RequestInit) => { calls.push(init); if (calls.length === 1) throw new TypeError("network"); return reply(201, { id: "1" }); }));
  await post("/tasks", undefined, { title: "x" } as never);
  const [a, b] = calls.map((c) => c.headers as Record<string, string>);
  expect(a["X-CSRF-Token"]).toBe("tok");
  expect(a["Idempotency-Key"]).toBeTruthy();
  expect(b["Idempotency-Key"]).toBe(a["Idempotency-Key"]);
  vi.stubGlobal("fetch", vi.fn(async (_: string, init: RequestInit) => { expect((init.headers as Record<string, string>)["If-Match"]).toBe("3"); return reply(200, {}); }));
  await patch("/tasks/{id}", { id: "1" }, { title: "y" } as never, 3);
});

it("reports the server's message and fields", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => reply(422, { code: "invalid", message: "Check the form", field_errors: { title: "Required" }, request_id: "r1" })));
  const error = await get("/tasks").catch((e: unknown) => e) as ApiError;
  expect(error).toBeInstanceOf(ApiError);
  expect([error.message, error.fields.title, error.requestId, error.offline]).toEqual(["Check the form", "Required", "r1", false]);
});

it("says when the server is unreachable, and when the session has ended", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("network"); }));
  expect(((await get("/tasks").catch((e: unknown) => e)) as ApiError).offline).toBe(true);
  const out = vi.fn();
  whenSignedOut(out);
  vi.stubGlobal("fetch", vi.fn(async () => reply(401, { code: "unauthenticated", message: "Sign in" })));
  await get("/tasks").catch(() => {});
  expect(out).toHaveBeenCalledOnce();
});
