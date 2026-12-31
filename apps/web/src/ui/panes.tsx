import { PanelRight, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import { patch } from "@/lib/api";
import { useSession } from "@/lib/data";

export function useWide(px: number) {
  const [wide, set] = useState(() => window.innerWidth >= px);
  useEffect(() => {
    const on = () => set(window.innerWidth >= px);
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, [px]);
  return wide;
}

/** A pane width that the person can change by dragging or with the arrow keys. It is remembered in their preferences. */
export function usePane(name: string, initial: number, min: number, max: number, side: "left" | "right") {
  const { me } = useSession();
  const saved = (me.preferences.panes as Record<string, number> | undefined)?.[name];
  const [width, setWidth] = useState(saved ?? Number(localStorage.getItem(`pane.${name}`) ?? initial));
  const last = useRef(width);
  const save = useCallback(() => {
    localStorage.setItem(`pane.${name}`, String(last.current));
    void patch("/auth/me/preferences", undefined, { panes: { ...(me.preferences.panes as object), [name]: last.current } }).catch(() => {});
  }, [me, name]);
  const set = (w: number) => { last.current = Math.round(Math.min(max, Math.max(min, w))); setWidth(last.current); };
  const handle = (label: string) => (
    // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- a focusable separator is the ARIA window splitter
    <div role="separator" aria-orientation="vertical" aria-label={label} aria-valuenow={width} aria-valuemin={min} aria-valuemax={max}
      // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
      tabIndex={0} className="resizer shrink-0"
      onPointerDown={(e: PointerEvent<HTMLDivElement>) => {
        const from = e.clientX, start = width, el = e.currentTarget;
        el.setPointerCapture(e.pointerId);
        const move = (m: globalThis.PointerEvent) => set(start + (m.clientX - from) * (side === "left" ? 1 : -1));
        const up = () => { el.removeEventListener("pointermove", move); save(); };
        el.addEventListener("pointermove", move);
        el.addEventListener("pointerup", up, { once: true });
      }}
      onKeyDown={(e: KeyboardEvent) => {
        const step = { ArrowLeft: -16, ArrowRight: 16 }[e.key];
        if (!step) return;
        e.preventDefault();
        set(width + step * (side === "left" ? 1 : -1));
        save();
      }} />
  );
  return { width, handle };
}

/** List, working content and context. The context pane becomes a drawer when there is no room for it. */
export function Panes({ list, children, context, contextName = "Context", open }: { list?: ReactNode; children: ReactNode; context?: ReactNode; contextName?: string; open?: boolean }) {
  const roomy = useWide(1240);
  const medium = useWide(900);
  const left = usePane("list", 320, 240, 520, "left");
  const right = usePane("context", 340, 260, 640, "right");
  const [shown, show] = useState(true);
  const [drawer, setDrawer] = useState(false);
  const docked = context && roomy && shown;
  return (
    <div className="flex h-full min-h-0">
      {list && (medium || !open) && (<><div style={medium ? { width: left.width } : undefined} className={`min-h-0 overflow-y-auto bg-surface ${medium ? "shrink-0" : "w-full"}`}>{list}</div>{medium && left.handle("Resize the list")}</>)}
      {(medium || open || !list) && (
        <div className="relative min-w-0 flex-1 overflow-y-auto">
          {context && !docked && (
            <div className="sticky top-0 z-20 flex h-0 justify-end pr-3 max-sm:static max-sm:h-auto max-sm:justify-start max-sm:pl-6"><button className="btn mt-3 h-8 bg-surface" onClick={() => (roomy ? show(true) : setDrawer(true))}><PanelRight size={15} aria-hidden />{contextName}</button></div>
          )}
          {children}
        </div>
      )}
      {docked && (<>{right.handle(`Resize ${contextName.toLowerCase()}`)}<aside aria-label={contextName} style={{ width: right.width }} className="shrink-0 overflow-y-auto bg-surface"><PaneHead name={contextName} close={() => show(false)} />{context}</aside></>)}
      {context && !docked && drawer && (
        <aside aria-label={contextName} className="fixed inset-y-0 right-0 z-30 w-[min(420px,100vw)] overflow-y-auto border-l border-line bg-surface shadow-2xl"><PaneHead name={contextName} close={() => setDrawer(false)} />{context}</aside>
      )}
    </div>
  );
}
const PaneHead = ({ name, close }: { name: string; close: () => void }) => (
  <div className="flex items-center justify-between px-4 pb-1 pt-4"><h2>{name}</h2><button className="btn btn-icon" aria-label={`Close ${name.toLowerCase()}`} onClick={close}><X size={16} aria-hidden /></button></div>
);
