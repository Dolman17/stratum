import { desktop, type Pressed } from "@/lib/desktop";
import { AlarmClock, BadgeCheck, Bell, BookOpen, Briefcase, CalendarDays, CalendarRange, FileText, FolderKanban, GraduationCap, Inbox, LogOut, Menu, Mic, Moon, NotebookPen, Pause, Play, Scale, Search, Settings, ShieldCheck, Sparkles, Sun, Timer, Users, WifiOff, type LucideIcon } from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { patch, post, upload, type S } from "@/lib/api";
import { explain, useAct, useGet, useLive, useSession, useToast } from "@/lib/data";
import { clock, dateTime, label } from "@/lib/format";
import { useWide } from "@/ui/panes";
import { Field, Form } from "@/ui/form";
import { Btn, Dialog, Empty, Load } from "@/ui/kit";

/** In groups of what belongs together: today, casework, the diary, what is kept, and the practice itself. */
const GROUPS: [string, string, LucideIcon][][] = [
  [["/", "My Day", CalendarDays], ["/intake", "Intake", Inbox]],
  [["/advisory", "Advisory", Briefcase], ["/cases", "ER Cases", Scale], ["/assignments", "Assignments", FolderKanban]],
  [["/calendar", "Calendar", CalendarRange], ["/meetings", "Meetings", Mic]],
  [["/clients", "Clients", Users], ["/documents", "Documents", FileText], ["/knowledge", "Knowledge", BookOpen]],
  [["/time", "Time", Timer], ["/cpd", "CPD", GraduationCap], ["/settings", "Settings", Settings]],
];
const NAV = GROUPS.flat();
export const CATEGORIES = ["advice", "research", "meeting", "preparation", "drafting", "email", "travel", "admin"] as const;

const TROUBLE = {
  offline: "You are offline. You can read what is already on screen. Changes cannot be saved until the connection returns.",
  unreachable: "The Stratum server cannot be reached, although this computer is online. You can read what is already on screen. Your connection will be checked again automatically.",
  busy: "Stratum is temporarily unable to complete this request. Your connection will be checked again automatically.",
};

export function Shell({ children }: { children: ReactNode }) {
  const { me, refresh, owner, canWrite } = useSession();
  const live = useLive(true);
  const wide = useWide(1024);
  const [open, setOpen] = useState(false);
  const [modal, setModal] = useState<"search" | "capture" | "bell" | "keys" | null>(null);
  const { pathname } = useLocation();
  const go = useNavigate();
  const main = useRef<HTMLElement>(null);
  const day = useGet("/my-day", undefined, { poll: 60_000 });
  const counts = day.data as { new_intake?: number; pending_approvals?: number } | undefined;
  const unread = useGet("/notifications", { unread: true }).data?.length ?? 0;

  useEffect(() => { setOpen(false); main.current?.scrollTo(0, 0); }, [pathname]);
  useEffect(() => {
    let first = "";
    let timer: ReturnType<typeof setTimeout>;
    const on = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setModal("search"); return; }
      const el = e.target as HTMLElement;
      if (document.querySelector("dialog[open]")) return;
      if (e.ctrlKey || e.metaKey || e.altKey || el.closest("input,textarea,select,[contenteditable=true],dialog")) return;
      const key = e.key.toLowerCase();
      if (first === "g") {
        const to = { d: "/", i: "/intake", a: "/advisory", e: "/cases", s: "/assignments", l: "/calendar", m: "/meetings", c: "/clients", f: "/documents", k: "/knowledge", t: "/time", p: "/cpd" }[key];
        first = "";
        if (to) { e.preventDefault(); go(to); }
        return;
      }
      if (key === "g") { first = "g"; clearTimeout(timer); timer = setTimeout(() => (first = ""), 1200); }
      else if (key === "/") { e.preventDefault(); setModal("search"); }
      else if (key === "n" && canWrite) { e.preventDefault(); setModal("capture"); }
      else if (e.key === "?") setModal("keys");
    };
    window.addEventListener("keydown", on);
    return () => { window.removeEventListener("keydown", on); clearTimeout(timer); };
  }, [go, canWrite]);

  const theme = (me.preferences.theme as string) ?? "dark";
  const toast = useToast();
  useEffect(() => {
    let off = () => {};
    let gone = false;
    void desktop.on<Pressed>("hotkey", (p) => {
      if (p.message) toast(p.message, !p.ok);
      if (p.action === "capture" && canWrite) setModal("capture");
      if (p.action === "record" && p.ok && !window.location.pathname.startsWith("/meetings/")) go("/meetings");
    }).then((f) => { if (gone) f(); else off = f; });
    return () => { gone = true; off(); };
  }, [toast, go, canWrite]);
  useEffect(() => {
    let off = () => {};
    let gone = false;
    void desktop.on<string>("open", (path) => go(path)).then((f) => { if (gone) f(); else off = f; });
    return () => { gone = true; off(); };
  }, [go]);
  const signOut = async () => {
    try { await (desktop.available ? desktop.call("sign_out") : post("/auth/logout")); window.location.assign("/"); } catch (e) { toast(explain(e), true); }
  };
  const setTheme = async () => { try { await patch("/auth/me/preferences", undefined, { theme: theme === "dark" ? "light" : "dark" }); await refresh(); } catch (e) { toast(explain(e), true); } };
  const nav = (
    <nav aria-label="Main" className={`flex h-full w-[208px] shrink-0 flex-col overflow-y-auto bg-[var(--forest)] p-3 ${wide ? "" : "fixed inset-y-0 left-0 z-40 shadow-2xl"}`}>
      <Link to="/" className="mb-3 flex items-center gap-2.5 px-3 py-1.5 text-[17px] font-semibold text-white hover:no-underline"><img src="/icon.svg" alt="" className="h-6 w-6" />Stratum</Link>
      {GROUPS.map((group) => <div key={group[0][0]} className="nav-group">{group.map(([to, text, Icon]) => (
        <NavLink key={to} to={to} end={to === "/"} className="nav-link"><Icon size={17} aria-hidden />{text}{to === "/intake" && !!counts?.new_intake && <span className="ml-auto text-[var(--mint)]" aria-label={`${counts.new_intake} to assess`}>{counts.new_intake}</span>}</NavLink>
      ))}</div>)}
      <div className="mt-auto pt-3">
        <NavLink to="/ai" className="nav-link"><Sparkles size={17} aria-hidden />AI workbench</NavLink>
        {owner && <NavLink to="/approvals" className="nav-link"><BadgeCheck size={17} aria-hidden />Approvals{!!counts?.pending_approvals && <span className="ml-auto text-[var(--mint)]" aria-label={`${counts.pending_approvals} waiting`}>{counts.pending_approvals}</span>}</NavLink>}
      </div>
    </nav>
  );
  return (
    <div className="flex h-dvh overflow-hidden">
      <a href="#main" className="btn btn-primary fixed left-2 top-2 z-50 -translate-y-16 focus:translate-y-0">Skip to content</a>
      {(wide || open) && nav}
      {!wide && open && <button className="fixed inset-0 z-30 bg-black/60" aria-label="Close menu" onClick={() => setOpen(false)} />}
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex h-12 shrink-0 items-center gap-1 border-b border-line bg-surface px-3">
          {!wide && <button className="btn btn-icon" aria-label="Open menu" aria-expanded={open} onClick={() => setOpen(true)}><Menu size={18} aria-hidden /></button>}
          <button className="flex h-8 w-full max-w-[360px] items-center gap-2 rounded border border-line px-3 text-muted hover:bg-raised" onClick={() => setModal("search")}><Search size={15} aria-hidden /><span className="truncate">Search or go to</span><kbd className="ml-auto hidden font-sans text-xs sm:block">Ctrl K</kbd></button>
          <div className="ml-auto flex items-center gap-1">
            {canWrite && <TimerControl />}
            {canWrite && <button className="btn btn-icon" aria-label="Quick note" title="Quick note (N)" onClick={() => setModal("capture")}><NotebookPen size={17} aria-hidden /></button>}
            <button className="btn btn-icon relative" aria-label={`Notifications, ${unread} unread`} title="Notifications" onClick={() => setModal("bell")}><Bell size={17} aria-hidden />{unread > 0 && <span className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-[var(--mint)] ring-2 ring-surface" aria-hidden />}</button>
            <button className="btn btn-icon" aria-label={theme === "dark" ? "Use light theme" : "Use dark theme"} title="Change theme" onClick={() => void setTheme()}>{theme === "dark" ? <Sun size={17} aria-hidden /> : <Moon size={17} aria-hidden />}</button>
            <button className="btn btn-icon" aria-label="Sign out" title="Sign out" onClick={() => void signOut()}><LogOut size={17} aria-hidden /></button>
          </div>
        </div>
        {live !== "online" && <div role="alert" className="flex items-center gap-2 border-b border-line bg-raised px-4 py-2 text-warn"><WifiOff size={15} className="shrink-0" aria-hidden />{TROUBLE[live]}</div>}
        <main id="main" ref={main} tabIndex={-1} className="min-h-0 flex-1 overflow-y-auto outline-none">{children}</main>
      </div>
      {modal === "search" && <Palette close={() => setModal(null)} act={setModal} />}
      {modal === "capture" && <Capture close={() => setModal(null)} />}
      {modal === "bell" && <Notifications close={() => setModal(null)} />}
      {modal === "keys" && <Keys close={() => setModal(null)} />}
    </div>
  );
}

function TimerControl() {
  const running = useGet("/time/timer").data as S["TimerOut"] | null | undefined;
  const [, tick] = useState(0);
  const [asking, ask] = useState<"start" | "overlap" | null>(null);
  const act = useAct();
  useEffect(() => { if (!running) return; const t = setInterval(() => tick((n) => n + 1), 1000); return () => clearInterval(t); }, [running]);
  const stop = async (reason?: string) => { const ok = await act(() => post("/time/timer/stop", undefined, { overlap_reason: reason ?? null }), "Timer stopped and time saved"); ask(ok ? null : "overlap"); };
  if (running)
    return (
      <>
        <span className="flex items-center gap-2 pl-2"><span className="hidden max-w-[180px] truncate text-muted md:inline">{running.description || label(running.category)}</span><time className="font-mono">{clock(Date.now() - Date.parse(running.started_at))}</time>
          <button className="btn btn-icon text-accent" aria-label="Stop timer" title="Stop timer" onClick={() => void stop()}><Pause size={17} aria-hidden /></button></span>
        {asking === "overlap" && <Dialog title="Stop the timer" onClose={() => ask(null)}><Form action="Save time" onCancel={() => ask(null)} fields={[{ name: "reason", label: "Why this overlaps other time", type: "textarea", rows: 2, hint: "Needed only if another entry covers the same period." }]} save={(v) => stop(v.reason)} /><Btn kind="quiet" onClick={async () => { if (await act(() => post("/time/timer/discard"), "Timer discarded")) ask(null); }}>Discard this timer</Btn></Dialog>}
      </>
    );
  return (
    <>
      <button className="btn btn-icon" aria-label="Start timer" title="Start timer" onClick={() => ask("start")}><Play size={17} aria-hidden /></button>
      {asking === "start" && (
        <Dialog title="Start a timer" onClose={() => ask(null)}>
          <Form action="Start timer" onCancel={() => ask(null)} initial={{ category: "advice", chargeable: true }} save={async (v) => { await post("/time/timer", undefined, v as never); ask(null); }}
            fields={[{ name: "client_id", label: "Client", type: "client", required: true }, { name: "matter_id", label: "Matter", type: "matter" }, { name: "category", options: CATEGORIES, required: true }, { name: "description", required: true }, { name: "chargeable", type: "check" }]} />
        </Dialog>
      )}
    </>
  );
}

function Palette({ close, act }: { close: () => void; act: (m: "capture" | "bell" | "keys") => void }) {
  const [q, setQ] = useState("");
  const [term, setTerm] = useState("");
  const [at, setAt] = useState(0);
  const go = useNavigate();
  const list = useId();
  const { owner, canWrite } = useSession();
  useEffect(() => { const t = setTimeout(() => setTerm(q.trim()), 180); return () => clearTimeout(t); }, [q]);
  const found = useGet("/search", { q: term }, { enabled: term.length > 1 });
  const items = useMemo(() => {
    const near = (s: string) => s.toLowerCase().includes(q.trim().toLowerCase());
    const pages = [...NAV.map(([to, text, Icon]) => ({ key: to, text, detail: "Go to", Icon, run: () => go(to) })), { key: "/ai", text: "AI workbench", detail: "Go to", Icon: Sparkles, run: () => go("/ai") }, ...(owner ? [{ key: "/approvals", text: "Approvals", detail: "Go to", Icon: ShieldCheck, run: () => go("/approvals") }] : [])];
    const actions = [...(canWrite ? [{ key: "note", text: "Write a quick note", detail: "Action", Icon: NotebookPen, run: () => act("capture") }] : []), { key: "keys", text: "Show keyboard shortcuts", detail: "Action", Icon: AlarmClock, run: () => act("keys") }];
    const hits = term.length > 1 ? (found.data ?? []).map((h, i) => ({ key: `${h.link}${i}`, text: h.title, detail: `${label(h.kind)}${h.detail ? `, ${h.detail}` : ""}`, Icon: FileText, run: () => go(h.link) })) : [];
    return [...hits, ...[...pages, ...actions].filter((p) => near(p.text))].slice(0, 30);
  }, [q, term, found.data, go, act, owner, canWrite]);
  const pick = (i: number) => { const item = items[i]; if (item) { close(); item.run(); } };
  return (
    <Dialog title="Search or go to" onClose={close}>
      {/* eslint-disable-next-line jsx-a11y/no-autofocus -- the person has just asked to type here */}
      <input autoFocus className="input" role="combobox" aria-expanded aria-controls={list} aria-activedescendant={items[at] ? `${list}-${at}` : undefined} aria-label="Search clients, matters, documents and sources" placeholder="Client, matter, document or screen" value={q}
        onChange={(e) => { setQ(e.target.value); setAt(0); }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setAt((n) => Math.min(items.length - 1, n + 1)); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setAt((n) => Math.max(0, n - 1)); }
          else if (e.key === "Enter") { e.preventDefault(); pick(at); }
        }} />
      <ul id={list} role="listbox" aria-label="Results" className="mt-3 max-h-[50vh] overflow-y-auto">
        {items.map((x, i) => (
          // eslint-disable-next-line jsx-a11y/click-events-have-key-events -- the search box handles the keys
          <li key={x.key} id={`${list}-${i}`} role="option" aria-selected={i === at} ref={(el) => { if (i === at) el?.scrollIntoView?.({ block: "nearest" }); }} className={`flex cursor-pointer items-center gap-3 rounded px-3 py-2 ${i === at ? "bg-[var(--select)]" : "hover:bg-raised"}`} onClick={() => pick(i)}>
            <x.Icon size={16} className="shrink-0 text-muted" aria-hidden /><span className="min-w-0 truncate">{x.text}</span><span className="ml-auto shrink-0 text-muted">{x.detail}</span>
          </li>
        ))}
      </ul>
      {found.error && <p className="mt-2 text-bad">Records could not be searched: {found.error.message}</p>}
      {items.length === 0 && !found.isFetching && <p className="p-3 text-muted">Nothing matches “{q}”.</p>}
    </Dialog>
  );
}

/** Type or dictate a note. Suggestions are made later and only become records when ticked. */
export function Capture({ close }: { close: () => void }) {
  const toast = useToast();
  const act = useAct();
  const [client, setClient] = useState<unknown>("");
  const [rec, setRec] = useState<MediaRecorder | null>(null);
  const dictate = async () => {
    if (rec) return rec.stop();
    if (!client) return toast("Choose a client before you dictate", true);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      const parts: Blob[] = [];
      recorder.ondataavailable = (e) => parts.push(e.data);
      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        setRec(null);
        if (await act(() => upload("/captures/voice", {}, new Blob(parts, { type: recorder.mimeType }), "note.webm", { client_id: client as string }), "Voice note saved. The text appears once it is transcribed")) close();
      };
      recorder.start();
      setRec(recorder);
    } catch { toast("The microphone is not available. Allow it in your browser, or type the note", true); }
  };
  useEffect(() => () => { if (rec?.state === "recording") rec.stream.getTracks().forEach((t) => t.stop()); }, [rec]);
  return (
    <Dialog title="Quick note" onClose={close}>
      <div className="mb-4"><Field def={{ name: "client", type: "client", required: true }} value={client} onChange={setClient} /></div>
      <Form key={String(client)} action="Save note" initial={{ client_id: client }} onCancel={close} fields={[{ name: "matter_id", label: "Matter", type: "matter" }, { name: "text", label: "Note", type: "textarea", required: true, rows: 5, hint: "Stratum can suggest tasks, chronology entries and commitments from it. You tick the ones to keep." }]}
        save={async (v) => { if (!client) throw new Error("Choose a client"); await post("/captures", undefined, { ...v, client_id: client } as never); toast("Note saved"); close(); }}>
        <div className="flex items-center gap-3"><Btn onClick={dictate} aria-pressed={!!rec}><Mic size={15} aria-hidden />{rec ? "Stop and save" : "Dictate instead"}</Btn>{rec && <span role="status" className="text-bad">Recording your microphone</span>}</div>
      </Form>
    </Dialog>
  );
}

function Notifications({ close }: { close: () => void }) {
  const q = useGet("/notifications");
  const act = useAct();
  return (
    <Dialog title="Notifications" onClose={close}>
      <Load q={q} empty={<Empty>Nothing needs your attention. Reminders, finished jobs and sync problems appear here.</Empty>}>
        {(rows) => (
          <>
            <Btn kind="quiet" className="mb-2" onClick={() => act(() => post("/notifications/read"))}>Mark all as read</Btn>
            <ul className="rows">{rows.map((n) => (
              <li key={n.id} className="flex items-start gap-3 py-2.5"><span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${n.read_at ? "" : "bg-accent"}`} aria-hidden />
                <div className="min-w-0 flex-1">{n.link ? <Link to={n.link} onClick={() => { void post("/notifications/read", { id: n.id }); close(); }}>{n.title}</Link> : n.title}{!n.read_at && <span className="sr-only"> (unread)</span>}<p className="text-muted">{dateTime(n.created_at)}</p></div></li>
            ))}</ul>
          </>
        )}
      </Load>
    </Dialog>
  );
}

const Keys = ({ close }: { close: () => void }) => (
  <Dialog title="Keyboard shortcuts" onClose={close}>
    <table className="table"><tbody>
      {[["Ctrl K or /", "Search or go to"], ["N", "Quick note"], ["G then D", "My Day"], ["G then I", "Intake"], ["G then A", "Advisory"], ["G then E", "ER Cases"], ["G then S", "Assignments"], ["G then L", "Calendar"], ["G then M", "Meetings"], ["G then C", "Clients"], ["G then F", "Documents"], ["G then K", "Knowledge"], ["G then T", "Time"], ["G then P", "CPD"], ["Arrow keys", "Move between tabs, or resize a focused pane edge"], ["?", "This list"]].map(([k, v]) => <tr key={k}><td className="font-mono">{k}</td><td>{v}</td></tr>)}
    </tbody></table>
  </Dialog>
);
