import { useCallback, useEffect, useState } from "react";
import { patch } from "@/lib/api";
import { explain, useAct, useSession } from "@/lib/data";
import { desktop, type Spool } from "@/lib/desktop";
import { bytes, dateTime, label } from "@/lib/format";
import { Act, Btn, Note, Section, Status } from "@/ui/kit";

export const HOTKEYS = [["record", "Start or stop recording", "Ctrl+Alt+R"], ["pause", "Pause or continue recording", "Ctrl+Alt+P"], ["bookmark", "Mark this moment", "Ctrl+Alt+B"], ["capture", "Quick note", "Ctrl+Alt+N"], ["panel", "Show or hide the private panel", "Ctrl+Alt+S"]] as const;
type Result = { id: string; ok: boolean; message: string | null }[];

/** Turn a key press into the name Windows uses, or nothing while only modifiers are held. */
export function chord(e: { ctrlKey: boolean; altKey: boolean; shiftKey: boolean; metaKey: boolean; code: string }): string | null {
  const key = /^Key([A-Z])$/.exec(e.code)?.[1] ?? /^Digit(\d)$/.exec(e.code)?.[1] ?? (/^F\d+$/.test(e.code) ? e.code : null);
  if (!key || !(e.ctrlKey || e.altKey || e.metaKey)) return null;
  return [e.ctrlKey && "Ctrl", e.altKey && "Alt", e.shiftKey && "Shift", e.metaKey && "Super", key].filter(Boolean).join("+");
}

export function Hotkeys() {
  const { me, refresh } = useSession();
  const act = useAct();
  const saved = (me.preferences.hotkeys ?? {}) as Record<string, string>;
  const [keys, set] = useState<Record<string, string>>(() => Object.fromEntries(HOTKEYS.map(([id, , d]) => [id, saved[id] ?? d])));
  const [result, setResult] = useState<Result>([]);
  const twice = Object.values(keys).filter((k, i, all) => k && all.indexOf(k) !== i);
  return (
    <Section title="Shortcuts that work in any program">
      <p className="mb-3 max-w-[70ch] text-muted">Click a box and press the keys you want. Windows refuses a shortcut that another program already uses.</p>
      <div className="grid max-w-2xl gap-2">{HOTKEYS.map(([id, name]) => { const r = result.find((x) => x.id === id); return (
        <div key={id} className="grid items-center gap-2 sm:grid-cols-[1fr_180px_auto]"><label htmlFor={`hk-${id}`}>{name}</label><input id={`hk-${id}`} className="input font-mono" readOnly value={keys[id]} placeholder="Off" onKeyDown={(e) => { if (e.key === "Tab") return; e.preventDefault(); const c = e.key === "Backspace" || e.key === "Delete" ? "" : chord(e); if (c !== null) set({ ...keys, [id]: c }); }} /><span>{twice.includes(keys[id]) ? <Status value="failed">Used twice</Status> : r && <Status value={r.ok ? "ready" : "failed"}>{r.ok ? "On" : r.message}</Status>}</span></div>
      ); })}</div>
      <Btn kind="primary" className="mt-3" disabled={twice.length > 0} onClick={() => act(async () => { setResult(await desktop.call<Result>("hotkeys_set", { keys })); await patch("/auth/me/preferences", undefined, { hotkeys: keys }); await refresh(); }, "Shortcuts saved")}>Save shortcuts</Btn>
    </Section>
  );
}

/** Encrypted recordings that are still on this computer because the server has not confirmed them. */
export function Leftovers() {
  const [rows, set] = useState<Spool[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => desktop.call<Spool[]>("spools").then(set, (e) => setError(explain(e))), []);
  useEffect(() => void load(), [load]);
  return (
    <Section title="Recordings still on this computer">
      {error && <Note bad>{error}</Note>}
      {rows?.length === 0 && <p className="text-muted">None. Each recording is removed from this computer once the server confirms that it has it.</p>}
      <ul className="rows max-w-3xl">{rows?.map((s) => <li key={s.upload_key} className="flex flex-wrap items-center justify-between gap-2 py-2"><span>{label(s.track)}, {dateTime(s.started_at)}<span className="block text-muted">{bytes(s.bytes)}{!s.complete && ", recording ended unexpectedly"}</span></span><span className="flex gap-2"><Act run={() => desktop.call("spool_resume", { uploadKey: s.upload_key }).then(load)} done="Uploading">Upload now</Act><Act kind="danger" run={() => desktop.call("spool_discard", { uploadKey: s.upload_key }).then(load)} done="Deleted" confirm={{ title: "Delete this recording?", text: "The server does not have it. It cannot be recovered.", action: "Delete recording" }}>Delete</Act></span></li>)}</ul>
    </Section>
  );
}
