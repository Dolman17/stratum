import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { explain, useAct, useToast } from "@/lib/data";
import { desktop } from "@/lib/desktop";
import { bytes, dateTime } from "@/lib/format";
import { Field } from "@/ui/form";
import { Act, Btn, Empty, Facts, Loading, Note, Section, Status } from "@/ui/kit";

type Settings = { reminder: { enabled: boolean; time: string; zone: string; snooze_minutes: number }; folder: string; keep: number | null };
type Progress = { step: "preparing" | "checking" } | { step: "downloading"; done: number; total: number };
type Copy = { id: string; outcome: "verified" | "failed" | "damaged" | "removed"; at: string; path: string | null; size: number | null; verified_at: string | null; message: string | null; present: boolean };
type View = { settings: Settings; start_with_windows: boolean; progress: Progress | null; next_reminder: string | null; last_success: string | null; last_verified: string | null; copies: Copy[] };

const KEY = ["desktop", "backups"];

/** Backups on this Windows computer: when to ask, where they go, and what has been saved. */
export function LocalBackups() {
  const cache = useQueryClient();
  const toast = useToast();
  const act = useAct();
  const q = useQuery({ queryKey: KEY, queryFn: () => desktop.call<View>("backup_view"), refetchInterval: 60_000 });
  const [live, setLive] = useState<Progress | null | undefined>();
  const [failed, setFailed] = useState("");
  useEffect(() => {
    let off = () => {};
    let gone = false;
    void desktop.on<Progress | null>("backup", (p) => { setLive(p); if (!p) void cache.invalidateQueries({ queryKey: KEY }); }).then((f) => { if (gone) f(); else off = f; });
    return () => { gone = true; off(); };
  }, [cache]);
  if (q.error) return <Note bad>{explain(q.error)}</Note>;
  if (!q.data) return <Loading />;
  const v = q.data;
  const progress = live === undefined ? v.progress : live;
  const backUp = async () => {
    setFailed("");
    try { await desktop.call("backup_now"); } catch (e) { setFailed(explain(e)); }
    await cache.invalidateQueries();
  };
  return (
    <>
      <Section title="On this computer" action={<Btn kind="primary" disabled={!!progress} onClick={backUp}>Back up now</Btn>}>
        <p className="mb-4 max-w-[72ch] text-muted">Stratum asks the server for a fresh backup, downloads it over Tailscale and checks it. The file stays encrypted here. It can only be opened with the master key, which this computer never receives.</p>
        {progress && <Running p={progress} />}
        {failed && !progress && (
          <div role="alert" className="mb-4 max-w-[72ch] rounded border-l-[3px] border-bad bg-raised px-3 py-2.5">
            <p className="font-medium">The backup did not finish. Your earlier backups are safe.</p><p className="mb-3">{failed}</p>
            <div className="flex gap-2"><Btn kind="primary" onClick={backUp}>Retry</Btn><Btn onClick={async () => { if (await act(() => desktop.call("backup_later"), `Stratum will ask again in ${v.settings.reminder.snooze_minutes} minutes`)) setFailed(""); }}>Later</Btn></div>
          </div>
        )}
        <Facts rows={[
          ["Last successful backup", v.last_success ? dateTime(v.last_success) : "None yet"], ["Last verified backup", v.last_verified ? dateTime(v.last_verified) : "None yet"],
          ["Next reminder", !v.next_reminder ? "Reminders are off" : new Date(v.next_reminder) <= new Date() ? "Now" : dateTime(v.next_reminder)], ["Backup folder", <span key="f" className="break-all">{v.settings.folder}</span>],
        ]} />
        <div className="mt-4 flex flex-wrap gap-2"><Btn onClick={() => act(() => desktop.call("backup_open_folder"))}>Open backup folder</Btn>
          <Btn onClick={() => act(async () => { const chosen = await desktop.call<"yes" | "later" | "no">("backup_test_reminder"); toast(`The reminder works. You chose ${{ yes: "Yes", later: "Later", no: "No" }[chosen]}. Nothing was changed`); })}>Test reminder</Btn></div>
      </Section>
      <Options key={JSON.stringify([v.settings, v.start_with_windows])} view={v} />
      <History copies={v.copies} busy={!!progress} />
    </>
  );
}

function Running({ p }: { p: Progress }) {
  const percent = p.step === "downloading" ? Math.floor((100 * p.done) / Math.max(1, p.total)) : undefined;
  const text = p.step === "downloading" ? `Downloading, ${bytes(p.done)} of ${bytes(p.total)}` : p.step === "preparing" ? "The server is making the backup" : "Checking that the download is complete and undamaged";
  return (
    <div className="mb-5 max-w-xl" aria-live="polite">
      <p className="mb-1.5">{text}</p>
      <div role="progressbar" aria-label="Backup progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} aria-valuetext={text} className="h-2 overflow-hidden rounded-full bg-raised">
        <div className={`h-full rounded-full bg-[var(--action)] ${percent === undefined ? "w-1/3 animate-pulse" : ""}`} style={percent === undefined ? undefined : { width: `${percent}%` }} />
      </div>
    </div>
  );
}

function Options({ view }: { view: View }) {
  const s = view.settings;
  const act = useAct();
  const [r, setR] = useState(s.reminder);
  const [folder, setFolder] = useState(s.folder);
  const [keep, setKeep] = useState<number | null>(s.keep);
  const [start, setStart] = useState(view.start_with_windows);
  const zones = useMemo(() => [...new Set([r.zone, ...Intl.supportedValuesOf("timeZone")])].sort().map((z) => [z, z.replaceAll("_", " ")] as const), [r.zone]);
  const save = () => act(() => desktop.call("backup_settings", { startWithWindows: start, settings: { reminder: { ...r, snooze_minutes: Number(r.snooze_minutes) }, folder, keep: keep === null ? null : Number(keep) } }), "Backup settings saved");
  return (
    <Section title="Reminder and folder">
      <div className="flex max-w-xl flex-col gap-4">
        <Field def={{ name: "enabled", label: "Remind me every day", type: "check", hint: "If the computer is off or asleep at that time, the reminder appears when you next use it that day." }} value={r.enabled} onChange={(x) => setR({ ...r, enabled: !!x })} />
        {r.enabled && <div className="grid gap-4 sm:grid-cols-3">
          <Field def={{ name: "time", label: "Reminder time", type: "time", required: true }} value={r.time} onChange={(x) => setR({ ...r, time: String(x) })} />
          <Field def={{ name: "zone", label: "Time zone", required: true, options: zones }} value={r.zone} onChange={(x) => setR({ ...r, zone: String(x) })} />
          <Field def={{ name: "snooze", label: "Later waits (minutes)", type: "number", min: 5, required: true }} value={r.snooze_minutes} onChange={(x) => setR({ ...r, snooze_minutes: x as number })} />
        </div>}
        <Field def={{ name: "start", label: "Start Stratum with Windows", type: "check", hint: "Stratum waits near the clock after you sign in. Without this, reminders appear only once you have opened Stratum." }} value={start} onChange={(x) => setStart(!!x)} />
        <div className="flex items-end gap-2"><div className="min-w-0 grow"><Field def={{ name: "folder", label: "Backup folder", required: true }} value={folder} onChange={(x) => setFolder(String(x))} /></div>
          <Btn onClick={() => act(async () => { const chosen = await desktop.call<string | null>("backup_choose_folder"); if (chosen) setFolder(chosen); })}>Change folder</Btn></div>
        <Field def={{ name: "limit", label: "Remove old backups automatically", type: "check", hint: "Off by default. When it is on, Stratum deletes its oldest downloads after each new backup has been checked. It never touches other files." }} value={keep !== null} onChange={(x) => setKeep(x ? 30 : null)} />
        {keep !== null && <Field def={{ name: "keep", label: "How many to keep", type: "number", min: 1, required: true }} value={keep} onChange={(x) => setKeep(x as number)} />}
        <div><Btn kind="primary" onClick={save}>Save backup settings</Btn></div>
      </div>
    </Section>
  );
}

const WORDS = { verified: ["verified", "Saved and checked"], failed: ["failed", "Did not finish"], damaged: ["failed", "Damaged"], removed: ["archived", "Removed"] } as const;
function History({ copies, busy }: { copies: Copy[]; busy: boolean }) {
  const [all, setAll] = useState(false);
  const rows = all ? copies : copies.slice(0, 14);
  return (
    <Section title="Backup history">
      {copies.length === 0 ? <Empty>No backup has been saved on this computer yet.</Empty> : (
        <div className="overflow-x-auto"><table className="table min-w-[640px]"><thead><tr><th scope="col">Started</th><th scope="col">Result</th><th scope="col">Size</th><th scope="col">Last checked</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
          <tbody>{rows.map((c) => { const lost = c.outcome === "verified" && !c.present; const [value, text] = lost ? (["missing", "Not in its folder"] as const) : WORDS[c.outcome]; return (
            <tr key={c.id}><td className="whitespace-nowrap">{dateTime(c.at)}</td>
              <td><Status value={value}>{text}</Status>{c.message && <span className={`block ${c.outcome === "removed" ? "text-muted" : "text-bad"}`}>{c.message}</span>}{c.path && <span className="block break-all font-mono text-xs text-muted">{c.path}</span>}</td>
              <td className="whitespace-nowrap">{c.size && c.outcome !== "failed" ? bytes(c.size) : ""}</td><td className="whitespace-nowrap">{dateTime(c.verified_at)}</td>
              <td>{c.present && <Act disabled={busy} aria-label={`Check the backup from ${dateTime(c.at)}`} run={() => desktop.call("backup_check", { id: c.id })} done="The backup is complete and undamaged">Check</Act>}</td></tr>); })}</tbody></table></div>
      )}
      {rows.length < copies.length && <Btn className="mt-3" onClick={() => setAll(true)}>Show all {copies.length}</Btn>}
    </Section>
  );
}
