import { ChevronLeft, ChevronRight, Flag, Keyboard, Moon, Sun } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { patch, post, type S } from "@/lib/api";
import { useAct, useGet, useSession } from "@/lib/data";
import { desktop } from "@/lib/desktop";
import { time as at } from "@/lib/format";
import { Cites, Evidence } from "@/ui/evidence";
import { Act, Btn, Dialog, Empty, Load, Note, Status } from "@/ui/kit";
import { useWide } from "@/ui/panes";
import { typeName, type Block, type Hearing, type Script } from "./hearing";
import { CaseView, EvidenceView, NotesView, WhatIf, since, useCaseFile, type Mark, type Place } from "./hearing-aid";
import { Counted, RecordViews, ViewPicker, type RecordViewName } from "./hearing-record";

type View = "script" | "case" | "evidence" | "help" | "notes" | "record";
const VIEWS = [["script", "Script"], ["case", "Case"], ["evidence", "Evidence"], ["help", "What if"], ["notes", "Notes"]] as const;
const MARKS = { covered: "Covered", skipped: "Skipped", flagged: "Flagged" } as const;
const SIZES = [14, 16, 18, 20, 23, 26];
const KEYS = [["↓ or N", "Next part"], ["↑ or P", "Previous part"], ["E", "Open the first piece of evidence"], ["Esc", "Close the evidence"], ["C", "Covered"], ["S", "Skip"], ["F", "Flag"], ["1 to 5", "Script, Case, Evidence, What if, Notes"]] as const;
const REGION = { case: "Case", evidence: "Documents of this case", help: "What if", notes: "Notes" } as const;

/** A large window has room for everything at once. Anything smaller shows one view at a time. */
function useBoard() {
  const fits = () => window.innerWidth >= 1240 && window.innerHeight >= 600;
  const [board, set] = useState(fits);
  useEffect(() => { const on = () => set(fits()); window.addEventListener("resize", on); return () => window.removeEventListener("resize", on); }, []);
  return board;
}

/** The chair's reading panel beside the call. It needs no notes, no ticks, no recording and no AI service. */
export function HearingPanel({ m, h, time, open, more }: { m: S["MeetingOut"]; h: Hearing; time: ReactNode; open: boolean; more: ReactNode }) {
  const record = useGet("/meetings/{id}/record", { id: m.id }, { poll: 20_000 }).data;
  const done = !!record?.number;
  const [chosen, choose] = useState<View | null>(null);
  const showing = chosen === "record" && !done ? "script" : chosen ?? (done && h.state === "finished" ? "record" : "script");
  const file = useCaseFile(m);
  const [place, setPlace] = useState<Place | null>(null);
  const [jump, setJump] = useState<{ to: string } | null>(null);
  const goTo = useCallback((to: string) => { choose("script"); setJump({ to }); }, []);
  const [now, tick] = useState(() => Date.now());
  useEffect(() => { const t = setInterval(() => tick(Date.now()), 5000); return () => clearInterval(t); }, []);
  const [size, setSize] = useState(() => Number(localStorage.getItem("panel.size")) || 16);
  const [cite, setCite] = useState<string | null>(null);
  const [help, setHelp] = useState(false);
  const { me, refresh } = useSession();
  const theme = (me.preferences.theme as string | undefined) ?? "dark";
  const act = useAct();
  const roomy = useWide(900);
  const board = useBoard();
  const [draft, setDraft] = useState(""); // Kept here, so that a half-written note survives a change of view or window size.
  const panes = useRef<HTMLDivElement>(null);
  const resize = (by: number) => { const next = SIZES[Math.min(SIZES.length - 1, Math.max(0, SIZES.indexOf(size) + by))]; setSize(next); localStorage.setItem("panel.size", String(next)); };
  const from = useRef<HTMLElement | null>(null);
  const openCite = useCallback((id: string) => { from.current = document.activeElement as HTMLElement; setCite((now) => (now === id ? null : id)); }, []);
  // The evidence opens beside or below the script, so the script keeps its place. Focus goes back to the reference afterwards.
  const closeCite = useCallback(() => { setCite(null); from.current?.focus({ preventScroll: true }); }, []);
  // The numbers work wherever the focus is, except while something is being typed.
  useEffect(() => {
    const on = (e: globalThis.KeyboardEvent) => {
      const view = VIEWS[Number(e.key) - 1]?.[0];
      if (!view || e.altKey || e.ctrlKey || e.metaKey || document.querySelector("dialog[open]") || (e.target as HTMLElement).closest?.("input, textarea, select")) return;
      e.preventDefault();
      if (!board || view === "script") choose(view);
      // With everything on screen there is nothing to choose, so the number goes to that part of the window.
      if (board) panes.current?.querySelector<HTMLElement>(view === "script" ? "[aria-current=step]" : `[data-pane=${view}] > [tabindex]`)?.focus();
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [board]);
  const back = (place?.order ?? []).filter((x) => place?.marks[x.b.id]?.state === "flagged").length;
  const reading = board && showing !== "record" ? "script" : showing;
  const views = [...(board ? [VIEWS[0]] : VIEWS), ...(done ? [["record", "Hearing record"] as const] : [])];
  const passage = cite && <Evidence id={cite} onClose={closeCite} />;
  return (
    // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- Escape repeats the Close evidence button
    <main className="flex h-full min-h-0 flex-col bg-canvas" onKeyDown={(e) => { if (e.key === "Escape" && cite) { e.preventDefault(); closeCite(); } }}>
      <header className="border-b border-line bg-[var(--band)]">
        <div className={board ? "flex items-center gap-x-5 px-4 py-2" : ""}>
        <div className={board ? "contents" : "flex items-start justify-between gap-3 px-4 pt-3"}><h1 className="min-w-0 truncate !text-[19px] !leading-7">{m.title}</h1><time className="order-last shrink-0 text-[19px] font-medium leading-7 tabular-nums" aria-label="The time now">{at(new Date(now).toISOString())}</time></div>
        <div className={`flex flex-wrap items-center gap-x-3 ${board ? "min-w-0 flex-1" : "px-4"}`}>
          <Status value={{ started: "active", adjourned: "on_hold", finished: "done" }[h.state as string] ?? "none"}>{{ started: "Under way", adjourned: "Adjourned", finished: "Finished" }[h.state as string] ?? "Not started"}</Status>
          {h.started_at && <span className="text-[13px] text-muted">{h.finished_at && h.state === "finished" ? `${at(h.started_at)} to ${at(h.finished_at)}` : `since ${at(h.started_at)}, ${since(h.started_at, now)}`}</span>}
          {time}
          <span className="ml-auto flex">
            <Btn kind="icon" aria-label="A−, smaller text" disabled={size === SIZES[0]} onClick={() => resize(-1)}>A−</Btn><Btn kind="icon" aria-label="A+, larger text" disabled={size === SIZES.at(-1)} onClick={() => resize(1)}>A+</Btn>
            <Btn kind="icon" aria-label={theme === "dark" ? "Use the light theme" : "Use the dark theme"} onClick={() => act(async () => { await patch("/auth/me/preferences", undefined, { theme: theme === "dark" ? "light" : "dark" }); await refresh(); })}>{theme === "dark" ? <Sun size={16} aria-hidden /> : <Moon size={16} aria-hidden />}</Btn>
            <Btn kind="icon" aria-label="Keyboard shortcuts" onClick={() => setHelp(true)}><Keyboard size={16} aria-hidden /></Btn>
          </span>
        </div>
        </div>
        {views.length > 1 && <div role="group" aria-label="What to show" className={`views px-1.5 ${board ? "[&>button]:flex-none" : ""}`}>{views.map(([k, text]) => <button key={k} type="button" className="view" aria-pressed={reading === k} onClick={() => choose(k)}>{text}{k === "notes" && back > 0 && <span className="ml-1.5 text-warn">{back}<span className="sr-only"> flagged</span></span>}</button>)}</div>}
      </header>
      <div ref={panes} className={board ? "board" : `flex min-h-0 flex-1 ${roomy ? "flex-row" : "flex-col"}`} style={{ "--script-size": `${size}px` } as React.CSSProperties}>
        {/* The script stays in place behind the other views, so that the chair comes back to the same part of it. */}
        {reading !== "record" && <div key="script" data-pane="script" className={reading === "script" ? "flex min-h-0 min-w-0 flex-1 flex-col" : "hidden"}><Reader m={m} h={h} open={open} cite={openCite} shown={cite} onPlace={setPlace} jump={jump} visible={reading === "script"} board={board} /></div>}
        {reading === "record" && record?.number && <div key="record" data-pane="script" className="flex min-h-0 min-w-0 flex-1 flex-col"><Recorded m={m} r={record} open={open} cite={openCite} shown={cite} /></div>}
        {(["case", "evidence", "help", "notes"] as const).map((k) => (board || reading === k) && (
          <div key={k} data-pane={k} className="flex min-h-0 min-w-0 flex-1 flex-col" style={{ fontSize: Math.min(20, Math.max(14, size - 1)) }}>
            {board && k === "evidence" && passage && <aside className="flex min-h-0 flex-[3] flex-col border-b-2 border-accent bg-surface">{passage}</aside>}
            <div className={`min-h-0 overflow-y-auto ${board && k === "evidence" && passage ? "flex-[2]" : "flex-1"}`} {...(board ? { role: "region", "aria-label": REGION[k], tabIndex: 0 } : {})}>
              {k === "case" && <CaseView m={m} h={h} file={file} cite={openCite} shown={cite} ask={goTo} />}
              {k === "evidence" && <EvidenceView m={m} file={file} cite={openCite} shown={cite} titled={board} />}
              {k === "help" && <WhatIf />}
              {k === "notes" && <NotesView m={m} open={open} place={place} go={goTo} more={more} text={draft} setText={setDraft} />}
            </div>
          </div>
        ))}
        {!board && passage && <aside key="passage" className={roomy ? "flex w-[42%] min-w-80 max-w-xl flex-col border-l border-line bg-surface" : "flex h-[46%] shrink-0 flex-col border-t-2 border-accent bg-surface"}>{passage}</aside>}
      </div>
      {help && <Dialog title="Keyboard shortcuts" onClose={() => setHelp(false)}><p className="mb-3 text-muted">Those for the script work while it has the focus: click a part of it, or press Tab until it is marked.{board && " The numbers go to that part of the window."}</p><dl className="grid grid-cols-[90px_1fr] gap-y-1">{KEYS.map(([k, t]) => <div key={k} className="contents"><dt className="font-mono">{k}</dt><dd>{t}</dd></div>)}</dl></Dialog>}
    </main>
  );
}

function Recorded({ m, r, open, cite, shown }: { m: S["MeetingOut"]; r: S["RecordOut"]; open: boolean; cite: (id: string) => void; shown: string | null }) {
  const [view, set] = useState<RecordViewName>("questions");
  return <div className="script min-h-0 flex-1 overflow-y-auto px-4 py-4"><h2 className="sr-only">Hearing record, version {r.number}</h2><p className="mb-1"><Status value={r.state === "approved" ? "approved" : "draft"}>{r.state === "approved" ? "Approved" : "Draft for your review"}</Status></p><div className="mb-3 text-[13px]"><Counted r={r} /></div><div className="mb-4"><ViewPicker view={view} set={set} /></div><RecordViews m={m} r={r} view={view} open={open} cite={cite} shown={shown} /></div>;
}

type Reads = { m: S["MeetingOut"]; h: Hearing; open: boolean; cite: (id: string) => void; shown: string | null; onPlace: (p: Place) => void; jump: { to: string } | null; visible: boolean; board: boolean };
function Reader({ m, h, ...rest }: Reads) {
  const q = useGet("/meetings/{id}/script", { id: m.id });
  // While the hearing runs, the words on screen stay those that were opened until the chair asks for the newer version.
  const [held, hold] = useState<Script | null>(null);
  useEffect(() => { if (q.data && (!held || (h.state !== "started" && h.state !== "adjourned"))) hold(q.data); }, [q.data, held, h.state]);
  const script = held ?? q.data;
  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <Load q={q} empty={<div className="p-4"><Empty>There is no script for this hearing yet. Open the meeting and choose Prepare now. Case, Evidence, What if and Notes work without one.</Empty></div>}>{(now) => script && <Reading key={script.id} m={m} h={h} s={script} newer={now.id !== script.id ? () => hold(now) : undefined} {...rest} />}</Load>
    </div>
  );
}

function Reading({ m, h, s, newer, open, cite, shown, onPlace, jump, visible, board }: Reads & { s: Script; newer?: () => void }) {
  const order = useMemo(() => s.sections.flatMap((x) => x.blocks.map((b) => ({ b, section: x }))), [s]);
  const progress = h.progress as { blocks?: Record<string, Mark>; current?: string };
  const [marks, setMarks] = useState<Record<string, Mark>>(progress.blocks ?? {});
  const [at, setAt] = useState(() => Math.max(0, order.findIndex((x) => x.b.id === progress.current)));
  const [unsaved, setUnsaved] = useState(false);
  const area = useRef<HTMLDivElement>(null);
  const act = useAct();
  const here = order[at];
  const waiting = useRef<Record<string, object>>({});
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  // Progress is a convenience. It is saved quietly and tried again, and reading never waits for it.
  const flush = useCallback(async () => {
    clearTimeout(timer.current);
    for (const [key, body] of Object.entries(waiting.current)) {
      try {
        await post("/meetings/{id}/hearing/progress", { id: m.id }, body as never);
        if (waiting.current[key] === body) delete waiting.current[key];
      } catch { setUnsaved(true); timer.current = setTimeout(() => void flush(), 10_000); return; }
    }
    setUnsaved(false);
  }, [m.id]);
  const keep = useCallback((key: string, body: object) => { if (!open) return; waiting.current[key] = { ...waiting.current[key], ...body }; clearTimeout(timer.current); timer.current = setTimeout(() => void flush(), 500); }, [flush, open]);
  useEffect(() => () => { if (Object.keys(waiting.current).length) void flush(); }, [flush]);

  const go = useCallback((n: number, focus = true) => {
    const next = Math.min(order.length - 1, Math.max(0, n));
    setAt(next);
    keep("current", { current: order[next]?.b.id });
    const el = area.current?.querySelector<HTMLElement>(`[data-block="${CSS.escape(order[next]?.b.id ?? "")}"]`);
    el?.scrollIntoView?.({ block: "center" });
    if (focus) el?.focus({ preventScroll: true });
  }, [order, keep]);
  useEffect(() => onPlace({ order, marks }), [order, marks, onPlace]);
  // Another view asked for a part, by its own name or by its section.
  const asked = useRef(jump);
  useEffect(() => {
    if (!jump || jump === asked.current || !visible) return;
    asked.current = jump;
    const n = order.findIndex((x) => x.b.id === jump.to || x.section.id === jump.to);
    if (n >= 0) go(n);
  }, [jump, visible, order, go]);
  useEffect(() => { if (at > 0) area.current?.querySelector(`[data-block="${CSS.escape(order[at]?.b.id ?? "")}"]`)?.scrollIntoView?.({ block: "center" }); }, []); // eslint-disable-line react-hooks/exhaustive-deps -- only once, to return to where the chair was
  // Another window width or layout moves every line, so the part being read is brought back into sight when it was lost.
  const seenAt = useRef("");
  useEffect(() => {
    const box = area.current;
    if (!box || typeof ResizeObserver === "undefined") return;
    const layout = () => `${window.innerWidth} ${board}`;
    seenAt.current ||= layout();
    const seen = new ResizeObserver(() => {
      if (seenAt.current === layout() || !box.clientHeight) return;
      seenAt.current = layout();
      const part = box.querySelector("[aria-current=step]"), view = box.getBoundingClientRect(), at = part?.getBoundingClientRect();
      if (at && (at.top < view.top || at.bottom > view.bottom)) part!.scrollIntoView({ block: "center" });
    });
    seen.observe(box);
    return () => seen.disconnect();
  }, [board]);
  // In a narrow window the evidence takes half the height. The part being read stays in sight, and its old place returns afterwards.
  const before = useRef<{ top: number; at: number } | null>(null);
  useLayoutEffect(() => {
    const box = area.current;
    if (!box || !visible || board) return; // With everything on screen the evidence takes no room from the script.
    if (!shown) { if (before.current?.at === at) box.scrollTop = before.current.top; before.current = null; return; }
    const el = box.querySelector<HTMLElement>("[aria-current=step]");
    if (before.current || !el) return;
    before.current = { top: box.scrollTop, at };
    const view = box.getBoundingClientRect(), part = el.getBoundingClientRect();
    if (part.bottom > view.bottom || part.top < view.top) box.scrollTop += part.top - view.top - 8;
  }, [shown, at, visible, board]);
  const mark = (state: NonNullable<Mark["state"]>) => {
    if (!here || !open) return;
    const next = marks[here.b.id]?.state === state ? null : state;
    setMarks((all) => ({ ...all, [here.b.id]: { ...all[here.b.id], state: next } }));
    keep(here.b.id, { block_id: here.b.id, state: next ?? "open" });
    if (next && state !== "flagged") go(at + 1, area.current?.contains(document.activeElement));
  };
  const keys = (e: KeyboardEvent) => {
    if (e.altKey || e.ctrlKey || e.metaKey || (e.target as HTMLElement).closest("input, textarea, select, summary")) return;
    const run: Record<string, () => void> = { ArrowDown: () => go(at + 1), n: () => go(at + 1), ArrowUp: () => go(at - 1), p: () => go(at - 1), c: () => mark("covered"), s: () => mark("skipped"), f: () => mark("flagged"), e: () => { const id = here?.b.citations?.[0]; if (id) cite(id); } };
    const f = run[e.key.length === 1 ? e.key.toLowerCase() : e.key];
    if (f) { e.preventDefault(); f(); }
  };
  const action = (a: "start" | "adjourn" | "resume" | "finish") => () => post("/meetings/{id}/hearing/action", { id: m.id }, { action: a });
  const covered = order.filter((x) => marks[x.b.id]?.state).length;
  return (
    <>
      <div className="flex items-center gap-2 border-b border-line px-4 py-2">
        <select className="input !w-0 min-w-0 flex-1" aria-label="Go to section" value={here?.section.id} onChange={(e) => go(order.findIndex((x) => x.section.id === e.target.value))}>{s.sections.filter((x) => x.blocks.length).map((x, i) => <option key={x.id} value={x.id}>{i + 1}. {x.title}</option>)}</select>
        {open && (h.state === "started" ? <><Act run={action("adjourn")}>Adjourn</Act><Act run={action("finish")}>Finish</Act></> : h.state === "adjourned" ? <><Act kind="primary" run={action("resume")}>Resume</Act><Act run={action("finish")}>Finish</Act></> : h.state === "finished" ? <Act kind="quiet" run={action("resume")}>Reopen</Act> : <Act kind="primary" run={action("start")}>Start</Act>)}
      </div>
      {/* eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- the keys only repeat what the buttons below do */}
      <div ref={area} role="region" aria-label="Script" className="script relative min-h-0 flex-1 overflow-y-auto px-4 py-4" onKeyDown={keys}>
        {open && !["started", "adjourned", "finished"].includes(h.state as string) && <p className="mb-3 text-[13px] text-muted">Start only keeps the time. Nothing is recorded.</p>}
        {newer && <div className="mb-3"><Note><span>The script was changed. You still see version {s.number}. <Btn kind="quiet" onClick={newer}>Show the new version</Btn></span></Note></div>}
        {h.state === "incomplete" && <div className="mb-3"><Note>Some evidence was missing when this script was made. {h.detail}</Note></div>}
        {s.sections.map((x) => x.blocks.length > 0 && (
          <section key={x.id} className="mb-7" aria-label={x.title}><h2 className="mb-1">{x.title}</h2>{x.summary && <p className="mb-2 text-muted">{x.summary}</p>}
            {x.blocks.map((b) => <Part key={b.id} b={b} s={s} on={here?.b.id === b.id} mark={marks[b.id]} pick={() => { const n = order.findIndex((y) => y.b.id === b.id); if (n !== at) { setAt(n); keep("current", { current: b.id }); } }} cite={cite} shown={shown} />)}</section>
        ))}
        {here && <PartNote key={here.b.id} about={here.b} value={marks[here.b.id]?.note ?? ""} open={open} save={(note) => { setMarks((all) => ({ ...all, [here.b.id]: { ...all[here.b.id], note } })); keep(here.b.id, { block_id: here.b.id, note }); }} />}
        <p className="mt-6 text-[13px] text-muted">{desktop.available ? "Windows is asked to hide this panel from screen sharing. That is not guaranteed: check with a test share first." : "This window can be seen if you share your whole screen. Share only the call or one window."}</p>
      </div>
      <footer className="border-t border-line bg-surface px-4 pb-2 pt-3">
        <Strata s={s} order={order} at={at} marks={marks} />
        <div className="mt-3 flex flex-wrap items-center gap-1.5">
          <Btn aria-label="Previous part" disabled={at === 0} onClick={() => go(at - 1, false)}><ChevronLeft size={16} aria-hidden /></Btn><Btn kind="primary" aria-label="Next part" disabled={at >= order.length - 1} onClick={() => go(at + 1, false)}>Next<ChevronRight size={16} aria-hidden /></Btn>
          {open && <span className="ml-auto flex gap-1.5">{(["covered", "skipped", "flagged"] as const).map((k) => <Btn key={k} aria-pressed={marks[here?.b.id ?? ""]?.state === k} className={marks[here?.b.id ?? ""]?.state === k ? "!border-accent !bg-[var(--select)]" : ""} onClick={() => mark(k)}>{k === "flagged" ? <><Flag size={14} aria-hidden />Flag</> : k === "covered" ? "Covered" : "Skip"}</Btn>)}</span>}
        </div>
        <p className="mt-1.5 text-[13px] text-muted">Part {at + 1} of {order.length}{covered > 0 && `, ${covered} marked`}{unsaved && <span className="text-warn">. Not saved yet, trying again</span>}<span className="sr-only" role="status">{here && `${typeName(here.b.type)} in ${here.section.title}`}</span>{unsaved && <button className="ml-2 text-accent" onClick={() => act(flush)}>Save now</button>}</p>
      </footer>
    </>
  );
}

/** The script as its layers: one for each section, as wide as it is long, and filled as far as the chair has come. */
function Strata({ s, order, at, marks }: { s: Script; order: Place["order"]; at: number; marks: Record<string, Mark> }) {
  return <div className="strata" aria-hidden>{s.sections.filter((x) => x.blocks.length).map((x) => {
    const first = order.findIndex((o) => o.section.id === x.id), n = x.blocks.length;
    const done = Math.min(n, Math.max(0, at - first)), here = at >= first && at < first + n;
    return <span key={x.id} title={x.title} data-here={here || undefined} style={{ flexGrow: n }}><i style={{ width: `${(done / n) * 100}%`, background: x.blocks.some((b) => marks[b.id]?.state === "flagged") ? "var(--warn)" : undefined }} /></span>;
  })}</div>;
}

function Part({ b, s, on, mark, pick, cite, shown }: { b: Block; s: Script; on: boolean; mark?: Mark; pick: () => void; cite: (id: string) => void; shown: string | null }) {
  return (
    // eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-static-element-interactions -- the arrow keys and the buttons below choose a part as well
    <div data-block={b.id} data-type={b.type} data-mark={mark?.state ?? undefined} tabIndex={-1} aria-current={on ? "step" : undefined} className="script-block" onClick={pick}>
      <p className="script-kind">{typeName(b.type)}{b.basis === "unverified" && <span className="text-warn">. Not verified. Ask it as an open question</span>}{mark?.state && <span className={mark.state === "flagged" ? "text-warn" : "text-good"}>. {MARKS[mark.state]}</span>}</p>
      <p className="words whitespace-pre-wrap">{b.text} <Cites ids={b.citations ?? []} map={s.citations} open={cite} shown={shown} /></p>
      {mark?.note && <p className="mt-1 text-muted">Note: {mark.note}</p>}
    </div>
  );
}
function PartNote({ about, value, open, save }: { about: Block; value: string; open: boolean; save: (v: string) => void }) {
  const [text, set] = useState(value);
  if (!open) return null;
  return <details className="mt-2" open={!!value}><summary className="cursor-pointer text-accent">Note on this part (optional)</summary><textarea className="input mt-2" rows={3} aria-label={`Note on: ${about.text.slice(0, 60)}`} value={text} onChange={(e) => { set(e.target.value); save(e.target.value); }} /></details>;
}
