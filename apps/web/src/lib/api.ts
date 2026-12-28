import type { components, paths } from "@stratum/contracts/schema";
import { desktop } from "./desktop";

export type S = components["schemas"];
type Root = "/api/v1";
type Method = "get" | "post" | "put" | "patch" | "delete";
type Op<P extends string, M extends Method> = `${Root}${P}` extends keyof paths ? NonNullable<paths[`${Root}${P}`][M & keyof paths[`${Root}${P}`]]> : never;
type Json<T> = T extends { content: { "application/json": infer J } } ? J : undefined;
type Reply<O> = O extends { responses: infer R } ? (R extends { 200: infer A } ? Json<A> : R extends { 201: infer A } ? Json<A> : R extends { 202: infer A } ? Json<A> : undefined) : never;
type Body<O> = O extends { requestBody?: infer B } ? (NonNullable<B> extends { content: { "application/json": infer J } } ? J : undefined) : undefined;
type With<M extends Method> = { [K in keyof paths]: K extends `${Root}${infer P}` ? (NonNullable<paths[K][M & keyof paths[K]]> extends never ? never : P) : never }[keyof paths];
export type GetPath = With<"get">;
export type Params = Record<string, string | number | boolean | null | undefined>;
export type Data<P extends GetPath> = Reply<Op<P, "get">>;
export type BodyOf<P extends string, M extends Method> = Body<Op<P, M>>;

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string, readonly fields: Record<string, string> = {}, readonly requestId = "", readonly retryAfter?: number) {
    super(message);
  }
  get offline() {
    return this.status === 0;
  }
}

let csrf = "";
export const setCsrf = (token: string | null | undefined) => void (csrf = token ?? "");
let onSignedOut: () => void = () => {};
export const whenSignedOut = (fn: () => void) => void (onSignedOut = fn);

export function urlFor(path: string, params: Params = {}): string {
  const rest = { ...params };
  const filled = path.replace(/\{(\w+)\}/g, (_, key: string) => {
    const value = rest[key];
    delete rest[key];
    return encodeURIComponent(String(value));
  });
  const query = new URLSearchParams();
  for (const [k, v] of Object.entries(rest)) if (v !== undefined && v !== null && v !== "") query.set(k, String(v));
  const text = query.toString();
  return `${desktop.base()}/api/v1${filled}${text ? `?${text}` : ""}`;
}

export async function raw(method: string, path: string, init: { params?: Params; body?: unknown; version?: number; headers?: Record<string, string>; signal?: AbortSignal } = {}): Promise<Response> {
  const headers: Record<string, string> = { Accept: "application/json", ...init.headers };
  const token = await desktop.token().catch((e: unknown) => { throw new ApiError(0, "offline", String(e)); });
  if (token) headers.Authorization = `Bearer ${token}`;
  else if (method !== "GET") headers["X-CSRF-Token"] = csrf;
  if (init.version !== undefined) headers["If-Match"] = String(init.version);
  if (method === "POST") headers["Idempotency-Key"] ??= crypto.randomUUID();
  let body: BodyInit | undefined;
  if (init.body instanceof FormData || init.body instanceof Blob) body = init.body;
  else if (init.body !== undefined) {
    body = JSON.stringify(init.body);
    headers["Content-Type"] = "application/json";
  }
  let reply: Response | undefined;
  for (let attempt = 0; !reply; attempt++) {
    try {
      reply = await fetch(urlFor(path, init.params), { method, headers, body, signal: init.signal, credentials: token ? "omit" : "same-origin" });
    } catch (cause) {
      if (init.signal?.aborted) throw cause;
      // A lost reply is safe to ask for again: the key above makes the server answer rather than act twice.
      if (attempt > 0 || !navigator.onLine) throw new ApiError(0, "offline", "Stratum cannot be reached. Check your connection to the server");
      await new Promise((r) => setTimeout(r, 400));
    }
  }
  if (reply.ok) return reply;
  const error = (await reply.json().catch(() => ({}))) as Partial<S["ErrorBody"]>;
  if (reply.status === 401 && !path.startsWith("/auth/")) onSignedOut();
  if (reply.status === 502 || reply.status === 504) throw new ApiError(0, "offline", "The Stratum server is not responding");
  throw new ApiError(reply.status, error.code ?? "error", error.message ?? `The server returned an error (${reply.status})`, error.field_errors, error.request_id, Number(reply.headers.get("retry-after")) || undefined);
}

async function parsed(reply: Response) {
  return reply.status === 204 || !reply.headers.get("content-type")?.includes("json") ? undefined : reply.json();
}

export const get = async <P extends GetPath>(path: P, params?: Params, signal?: AbortSignal): Promise<Data<P>> => parsed(await raw("GET", path, { params, signal }));
const sender =
  <M extends "post" | "put" | "patch" | "delete">(method: M) =>
  async <P extends With<M>>(path: P, params?: Params, body?: BodyOf<P, M>, version?: number): Promise<Reply<Op<P, M>>> =>
    parsed(await raw(method.toUpperCase(), path, { params, body: body ?? (method === "post" ? {} : undefined), version }));
export const post = sender("post");
export const put = sender("put");
export const patch = sender("patch");
export const del = sender("delete");

export async function upload<T>(path: string, params: Params, file: Blob, name: string, fields: Record<string, string | undefined | null> = {}): Promise<T> {
  const form = new FormData();
  form.set("file", file, name);
  for (const [k, v] of Object.entries(fields)) if (v) form.set(k, v);
  return parsed(await raw("POST", path, { params, body: form })) as Promise<T>;
}

export async function download(path: string, params?: Params, fallback = "download") {
  const reply = await raw("GET", path, { params, headers: { Accept: "*/*" } });
  const header = reply.headers.get("content-disposition") ?? "";
  const name = /filename\*=UTF-8''([^;]+)/.exec(header)?.[1] ?? /filename="?([^";]+)/.exec(header)?.[1];
  const link = document.createElement("a");
  link.href = URL.createObjectURL(await reply.blob());
  link.download = name ? decodeURIComponent(name) : fallback;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}
