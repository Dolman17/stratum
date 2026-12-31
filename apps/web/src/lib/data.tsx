import { QueryClient, keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { ApiError, get, type Data, type GetPath, type Params, type S } from "./api";
import { desktop } from "./desktop";
import { listen, poll, refresher, type Ask, type State } from "./live";

export const client = new QueryClient({
  defaultOptions: { queries: { staleTime: 15_000, refetchOnWindowFocus: true, retry: (n, e) => e instanceof ApiError && (e.offline || e.status === 503) && n < 2, retryDelay: (n, e) => Math.max(1000 * 2 ** n, e instanceof ApiError ? (e.retryAfter ?? 0) * 1000 : 0), networkMode: "always" }, mutations: { networkMode: "always" } },
});

export const useGet = <P extends GetPath>(path: P, params?: Params, options: { enabled?: boolean; poll?: number | false; keep?: boolean } = {}) =>
  useQuery<Data<P>, ApiError>({
    queryKey: [path, params ?? {}], queryFn: ({ signal }) => get(path, params, signal), enabled: options.enabled, refetchInterval: options.poll, placeholderData: options.keep || (params && "q" in params) ? keepPreviousData : undefined,
  });

// --- Signed-in person -------------------------------------------------------------------------------------------
export type Me = S["Me"];
export const Session = createContext<{ me: Me; refresh: () => Promise<unknown> } | null>(null);
export function useSession() {
  const value = useContext(Session);
  if (!value) throw new Error("No session");
  const { me } = value;
  return { ...value, owner: me.role === "owner", canWrite: me.role !== "readonly" };
}

// --- Messages ---------------------------------------------------------------------------------------------------
type Toast = { id: number; text: string; bad: boolean };
const Toasts = createContext<(text: string, bad?: boolean) => void>(() => {});
export const useToast = () => useContext(Toasts);
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, set] = useState<Toast[]>([]);
  const push = useCallback((text: string, bad = false) => {
    const id = Date.now() + Math.random();
    set((all) => [...all.filter((t) => t.text !== text).slice(-3), { id, text, bad }]);  // The same message is shown once.
    setTimeout(() => set((all) => all.filter((t) => t.id !== id)), bad ? 10_000 : 4_000);
  }, []);
  return (
    <Toasts.Provider value={push}>
      {children}
      <div aria-live="polite" className="toasts fixed bottom-4 left-1/2 z-50 flex w-[min(480px,calc(100vw-32px))] -translate-x-1/2 flex-col gap-2">
        {items.map((t) => (
          <div key={t.id} role={t.bad ? "alert" : "status"} className="flex items-start justify-between gap-3 rounded-lg border border-line bg-raised px-4 py-3 shadow-lg">
            <span className={t.bad ? "text-bad" : ""}>{t.text}</span>
            <button className="text-muted" aria-label="Close message" onClick={() => set((all) => all.filter((x) => x.id !== t.id))}>×</button>
          </div>
        ))}
      </div>
    </Toasts.Provider>
  );
}

export const explain = (e: unknown) => {
  if (e instanceof ApiError) {
    const fields = Object.entries(e.fields).map(([k, v]) => `${k.replaceAll("_", " ")}: ${v}`);
    return [e.message, ...fields].join(". ");
  }
  return e instanceof Error ? e.message : String(e);
};

/** Run a change, then refresh what is on screen. Resolves to true when it worked. */
export function useAct() {
  const toast = useToast();
  const cache = useQueryClient();
  return useCallback(
    async (work: () => Promise<unknown>, done?: string) => {
      try {
        await work();
        await cache.invalidateQueries();
        if (done) toast(done);
        return true;
      } catch (e) {
        toast(explain(e), true);
        if (e instanceof ApiError && e.code === "version_conflict") await cache.invalidateQueries();
        return false;
      }
    },
    [cache, toast],
  );
}

// --- Live updates and connection state --------------------------------------------------------------------------
export function useLive(enabled: boolean): State {
  const cache = useQueryClient();
  const [state, setState] = useState<State>(navigator.onLine ? "online" : "offline");
  useEffect(() => {
    if (!enabled) return;
    const refresh = refresher(cache);
    const report = { onState: setState, onEvents: refresh.events, onRecovered: refresh.all };
    const live = desktop.available
      ? poll({ ...report, ask: (cursor, signal) => get("/events/poll", { cursor }, signal) as unknown as ReturnType<Ask> })
      : listen({ ...report, probe: () => get("/events/poll") });
    const up = () => { setState("online"); refresh.all(); live.resume(); };
    const down = () => { setState("offline"); live.pause(); };
    if (!navigator.onLine) live.pause();
    window.addEventListener("online", up);
    window.addEventListener("offline", down);
    return () => {
      live.stop();
      refresh.stop();
      window.removeEventListener("online", up);
      window.removeEventListener("offline", down);
    };
  }, [enabled, cache]);
  return state;
}

// --- Names --------------------------------------------------------------------------------------------------------
export function useClients() {
  const q = useGet("/clients", { limit: 200 });
  const items = q.data?.items;
  return useMemo(() => ({ items: items ?? [], name: (id?: string | null) => (id ? (items?.find((c) => c.id === id)?.name ?? "") : "Not assigned") }), [items]);
}
