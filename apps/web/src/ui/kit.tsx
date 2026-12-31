import type { UseQueryResult } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Circle, CircleDashed, Loader2, XCircle } from "lucide-react";
import { useEffect, useId, useRef, useState, type ButtonHTMLAttributes, type KeyboardEvent, type ReactNode } from "react";
import { ApiError } from "@/lib/api";
import { label } from "@/lib/format";
import { useAct } from "@/lib/data";

type Kind = "primary" | "danger" | "quiet" | "icon";
type BtnProps = Omit<ButtonHTMLAttributes<HTMLButtonElement>, "onClick"> & { kind?: Kind; onClick?: () => unknown };
/** A button that shows when its action is still running and cannot be pressed twice. */
export function Btn({ kind, onClick, disabled, children, className = "", ...rest }: BtnProps) {
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => void (alive.current = false); }, []);
  const press = async () => {
    const result = onClick?.();
    if (!(result instanceof Promise)) return;
    setBusy(true);
    try { await result; } finally { if (alive.current) setBusy(false); }
  };
  return (
    <button type="button" className={`btn ${kind ? `btn-${kind}` : ""} ${className}`} disabled={disabled || busy} aria-busy={busy || undefined} onClick={onClick ? () => void press() : undefined} {...rest}>
      {busy && <Loader2 size={14} className="animate-spin" aria-hidden />}
      {children}
    </button>
  );
}

/** A button that runs one change and reports the result. */
export function Act({ run, done, confirm, ...rest }: Omit<BtnProps, "onClick"> & { run: () => Promise<unknown>; done?: string; confirm?: { title: string; text: ReactNode; action: string } }) {
  const act = useAct();
  const [asking, ask] = useState(false);
  return (
    <>
      <Btn {...rest} onClick={confirm ? () => ask(true) : () => act(run, done)} />
      {asking && confirm && (
        <Dialog title={confirm.title} onClose={() => ask(false)}>
          <div className="mb-5 max-w-[65ch]">{confirm.text}</div>
          <div className="flex justify-end gap-2">
            <Btn onClick={() => ask(false)}>Cancel</Btn>
            <Btn kind="primary" onClick={async () => { if (await act(run, done)) ask(false); }}>{confirm.action}</Btn>
          </div>
        </Dialog>
      )}
    </>
  );
}

export function Dialog({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  const heading = useId();
  useEffect(() => {
    const el = ref.current;
    const from = document.activeElement as HTMLElement | null;
    if (el && !el.open) el.showModal();
    // The browser would focus the Close button. Start at the first field instead, so that typing goes where people expect.
    el?.querySelector<HTMLElement>("input:not([type=hidden]), select, textarea")?.focus();
    return () => { el?.close(); from?.focus?.(); };
  }, []);
  return (
    <dialog ref={ref} aria-labelledby={heading} onCancel={(e) => { e.preventDefault(); onClose(); }} className={`max-h-[calc(100dvh-48px)] w-[calc(100vw-32px)] overflow-auto rounded-lg border border-line bg-surface p-6 text-ink backdrop:bg-black/60 ${wide ? "max-w-[880px]" : "max-w-[560px]"}`}>
      <div className="mb-4 flex items-start justify-between gap-4">
        <h2 id={heading}>{title}</h2>
        <button type="button" className="btn btn-icon -mr-2 -mt-1" aria-label="Close" onClick={onClose}>×</button>
      </div>
      {children}
    </dialog>
  );
}

// --- States every screen has --------------------------------------------------------------------------------------
export const Loading = ({ what = "Loading" }: { what?: string }) => (
  <p role="status" className="flex items-center gap-2 p-4 text-muted"><Loader2 size={16} className="animate-spin" aria-hidden />{what}…</p>
);
export const Empty = ({ children, action }: { children: ReactNode; action?: ReactNode }) => (
  <div className="empty flex flex-col items-start gap-3 p-4 text-muted"><p className="max-w-[60ch]">{children}</p>{action}</div>
);
export function Failed({ error, retry }: { error: unknown; retry?: () => unknown }) {
  const e = error instanceof ApiError ? error : null;
  const text = e?.offline ? "Stratum cannot be reached. Nothing has been lost. Check that the server is running and that you are connected to it."
    : e?.status === 403 ? "Your account does not have permission to see this. Ask the owner for access."
    : e?.status === 404 ? "This record does not exist, or your account has no access to it."
    : (e?.message ?? "This part of the screen could not be shown.");
  return (
    <div role="alert" className="flex flex-col items-start gap-3 p-4">
      <p className="flex max-w-[60ch] items-start gap-2"><AlertTriangle size={16} className="mt-0.5 shrink-0 text-bad" aria-hidden />{text}</p>
      {e?.requestId && <p className="font-mono text-xs text-muted">Reference {e.requestId}</p>}
      {retry && e?.status !== 403 && e?.status !== 404 && <Btn onClick={retry}>Try again</Btn>}
    </div>
  );
}
export function Load<T>({ q, children, empty }: { q: UseQueryResult<T, ApiError>; children: (data: NonNullable<T>) => ReactNode; empty?: ReactNode }) {
  if (q.data === undefined || q.data === null) {
    if (q.error) return <Failed error={q.error} retry={() => q.refetch()} />;
    return q.isSuccess ? <>{empty ?? null}</> : <Loading />;
  }
  const items = Array.isArray(q.data) ? q.data : (q.data as { items?: unknown[] }).items;
  if (empty && Array.isArray(items) && items.length === 0) return <>{empty}</>;
  return <>{children(q.data)}</>;
}

// --- Status: always a word and a shape, never colour alone --------------------------------------------------------
const TONE: Record<string, "good" | "warn" | "bad" | "idle"> = {};
const tone = (t: "good" | "warn" | "bad" | "idle", words: string) => words.split(" ").forEach((w) => (TONE[w] = t));
tone("good", "approved done verified final completed succeeded ready available connected met agreed clear resolved sent published granted current accepted used clean confirmed active found reviewed exported linked");
tone("warn", "pending waiting draft review_required awaiting_approval suggested needs_review running queued on_hold uncertain provider_missing awaiting_provider under_review proposed ambiguous unmatched not_retrieved expired building uploading missing flagged awaiting_import");
tone("bad", "failed rejected disputed conflicting provider_denied denied error dead missed infected unavailable");
export function Status({ value, children }: { value?: string | null; children?: ReactNode }) {
  if (!value) return null;
  const t = TONE[value] ?? "idle";
  const Icon = { good: CheckCircle2, warn: CircleDashed, bad: XCircle, idle: Circle }[t];
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap ${{ good: "text-good", warn: "text-warn", bad: "text-bad", idle: "text-muted" }[t]}`}>
      <Icon size={14} aria-hidden />{children ?? label(value)}
    </span>
  );
}
export const Note = ({ children, bad }: { children: ReactNode; bad?: boolean }) => (
  <p className={`flex max-w-[75ch] items-start gap-2 rounded border-l-[3px] bg-raised px-3 py-2.5 ${bad ? "border-bad" : "border-warn"}`}>
    <AlertTriangle size={15} className={`mt-0.5 shrink-0 ${bad ? "text-bad" : "text-warn"}`} aria-hidden /><span>{children}</span>
  </p>
);

// --- Layout -------------------------------------------------------------------------------------------------------
export function Section({ title, action, children, className = "" }: { title: ReactNode; action?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`mb-9 ${className}`}>
      <div className="mb-2 flex min-h-8 flex-wrap items-center justify-between gap-2"><h2>{title}</h2><div className="flex flex-wrap gap-2">{action}</div></div>
      {children}
    </section>
  );
}
export function Tabs<T extends string>({ tabs, value, onChange, name }: { tabs: readonly (readonly [T, string])[]; value: T; onChange: (v: T) => void; name: string }) {
  const move = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const at = tabs.findIndex(([k]) => k === value);
    const next = tabs[(at + step + tabs.length) % tabs.length];
    onChange(next[0]);
    e.currentTarget.querySelector<HTMLElement>(`[data-tab="${next[0]}"]`)?.focus();
  };
  return (
    // eslint-disable-next-line jsx-a11y/interactive-supports-focus -- focus sits on the selected tab, as the tabs pattern asks
    <div role="tablist" aria-label={name} onKeyDown={move} className="flex overflow-x-auto border-b border-line px-6">
      {tabs.map(([key, text]) => (
        <button key={key} role="tab" data-tab={key} className="tab" aria-selected={key === value} tabIndex={key === value ? 0 : -1} onClick={() => onChange(key)}>{text}</button>
      ))}
    </div>
  );
}
export const Facts = ({ rows }: { rows: (readonly [string, ReactNode] | null | false)[] }) => (
  <dl className="grid grid-cols-[minmax(110px,auto)_minmax(0,1fr)] gap-x-4 gap-y-1.5">
    {rows.filter((r): r is readonly [string, ReactNode] => !!r && r[1] !== null && r[1] !== undefined && r[1] !== "").map(([k, v]) => (
      <div key={k} className="contents"><dt className="text-muted">{k}</dt><dd className="min-w-0 break-words whitespace-pre-line">{v}</dd></div>
    ))}
  </dl>
);
export const Page = ({ title, actions, children, sub }: { title: ReactNode; actions?: ReactNode; children: ReactNode; sub?: ReactNode }) => (
  <>
    <PageHead title={title} actions={actions} sub={sub} />
    <div className="p-6">{children}</div>
  </>
);
/** `minor` is for the title of a list pane while a record is open beside it, so that each screen keeps one main heading. */
export const PageHead = ({ title, actions, sub, minor }: { title: ReactNode; actions?: ReactNode; sub?: ReactNode; minor?: boolean }) => (
  <header className="flex flex-wrap items-start justify-between gap-3 px-6 pb-4 pt-6">
    <div className="min-w-0">{minor ? <p className="font-serif text-xl font-semibold leading-tight">{title}</p> : <h1 tabIndex={-1} className="outline-none">{title}</h1>}{sub && <div className="mt-1 text-muted">{sub}</div>}</div>
    <div className="flex flex-wrap items-center gap-2">{actions}</div>
  </header>
);
