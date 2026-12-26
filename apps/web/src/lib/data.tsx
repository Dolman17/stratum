import { QueryClient, keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { ApiError, get, type Data, type GetPath, type Params, type S } from "./api";
import { desktop } from "./desktop";

export const client = new QueryClient({
  defaultOptions: { queries: { staleTime: 15_000, refetchOnWindowFocus: true, retry: (n, e) => e instanceof ApiError && e.offline && n < 2, networkMode: "always" }, mutations: { networkMode: "always" } },
});

export const useGet = <P extends GetPath>(path: P, params?: Params, options: { enabled?: boolean; poll?: number | false } = {}) =>
  useQuery<Data<P>, ApiError>({
    queryKey: [path, params ?? {}], queryFn: ({ signal }) => get(path, params, signal), enabled: options.enabled, refetchInterval: options.poll, placeholderData: params && "q" in params ? keepPreviousData : undefined,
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
    set((all) => [...all.slice(-3), { id, text, bad }]);
    setTimeout(() => set((all) => all.filter((t) => t.id !== id)), bad ? 10_000 : 4_000);
  }, []);
  return (
    <Toasts.Provider value={push}>
      {children}
      <div aria-live="polite" className="fixed bottom-4 left-1/2 z-50 flex w-[min(480px,calc(100vw-32px))] -translate-x-1/2 flex-col gap-2">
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

const TOPICS = ["ai_job", "bundle", "calendar", "capture", "document", "email", "intake", "job", "legal_change", "live", "matter", "meeting", "notification", "source", "sync"];

// --- Live updates and connection state --------------------------------------------------------------------------
export function useLive(enabled: boolean) {
  const cache = useQueryClient();
  const [online, setOnline] = useState(navigator.onLine);
  useEffect(() => {
    if (!enabled) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const refresh = () => {
      clearTimeout(timer);
      timer = setTimeout(() => void cache.invalidateQueries({ refetchType: "active" }), 400);
    };
    const up = () => { setOnline(true); refresh(); };
    const down = () => setOnline(false);
    window.addEventListener("online", up);
    window.addEventListener("offline", down);
    let stop = () => {};
    if (desktop.available) {
      let cursor: number | undefined;
      const poll = async () => {
        try {
          const r = (await get("/events/poll", { cursor })) as { cursor: number; events: unknown[] };
          if (cursor !== undefined && r.events.length) refresh();
          cursor = r.cursor;
          setOnline(true);
        } catch (e) {
          if (e instanceof ApiError && e.offline) setOnline(false);
        }
      };
      void poll();
      const id = setInterval(() => void poll(), 5_000);
      stop = () => clearInterval(id);
    } else {
      const source = new EventSource("/api/v1/events");
      source.onopen = () => setOnline(true);
      source.onerror = () => { if (!navigator.onLine || source.readyState === EventSource.CLOSED) setOnline(navigator.onLine); };
      for (const topic of TOPICS) source.addEventListener(topic, refresh);
      stop = () => source.close();
    }
    return () => {
      stop();
      clearTimeout(timer);
      window.removeEventListener("online", up);
      window.removeEventListener("offline", down);
    };
  }, [enabled, cache]);
  return online;
}

// --- Names --------------------------------------------------------------------------------------------------------
export function useClients() {
  const q = useGet("/clients", { limit: 200 });
  const items = q.data?.items;
  return useMemo(() => ({ items: items ?? [], name: (id?: string | null) => (id ? (items?.find((c) => c.id === id)?.name ?? "") : "Not assigned") }), [items]);
}
