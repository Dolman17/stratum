import { useState, type ReactNode } from "react";
import { NavLink, useParams, useSearchParams } from "react-router-dom";
import { del, patch, post, put, type S } from "@/lib/api";
import { useAct, useClients, useGet, useSession, useToast } from "@/lib/data";
import { desktop } from "@/lib/desktop";
import { bytes, dateTime, label } from "@/lib/format";
import { Field, FormBtn } from "@/ui/form";
import { Act, Btn, Dialog, Empty, Facts, Load, Note, PageHead, Section, Status } from "@/ui/kit";
import { SetUpMfa } from "./auth";
import { LocalBackups } from "./desktop-backups";
import { Hotkeys, Leftovers } from "./desktop-settings";
import { AiSettings } from "./settings-ai";
import { Archived, Audit, Governance, Retention } from "./settings-records";

const PARTS: readonly (readonly [string, string, () => ReactNode, boolean])[] = [
  ["account", "Your account", () => <Account />, false], ["desktop", "Windows app", () => <Desktop />, false], ["integrations", "Connections", () => <Integrations />, true], ["ai", "AI and budget", () => <AiSettings />, true],
  ["archived", "Archived records", () => <Archived />, false], ["system", "System health", () => <System />, true], ["jobs", "Background work", () => <Jobs />, true], ["schedules", "Schedules", () => <Schedules />, true], ["workflows", "Stages", () => <Workflows />, true],
  ["people", "People and access", () => <People />, true], ["governance", "Governance sign-off", () => <Governance />, true], ["retention", "Retention and holds", () => <Retention />, true], ["audit", "Audit log", () => <Audit />, true], ["backups", "Backups", () => <Backups />, true],
];
export function Settings() {
  const { part = "account" } = useParams();
  const { owner } = useSession();
  const found = PARTS.find((p) => p[0] === part);
  return (
    <div className="min-[900px]:grid min-[900px]:h-full min-[900px]:grid-cols-[220px_minmax(0,1fr)]">
      <nav aria-label="Settings" className="side-nav border-line p-3 min-[900px]:overflow-y-auto min-[900px]:border-r"><p className="px-3 py-2 text-xl font-semibold">Settings</p>
        <div className="flex flex-wrap min-[900px]:block">{PARTS.filter((p) => owner || !p[3]).map(([id, name]) => <NavLink key={id} to={`/settings/${id}`} className={({ isActive }) => `nav-link ${isActive || part === id ? "active" : ""}`}>{name}</NavLink>)}</div></nav>
      <div className="min-w-0 min-[900px]:overflow-y-auto">{!found ? <Empty>There is no such settings page.</Empty> : found[3] && !owner ? <Empty>Only the owner can open this page.</Empty> : <><PageHead title={found[1]} /><div className="px-6 pb-8">{found[2]()}</div></>}</div>
    </div>
  );
}

function Account() {
  const { me, refresh } = useSession();
  const [mfa, setMfa] = useState(false);
  const q = useGet("/auth/sessions");
  const act = useAct();
  return (
    <>
      <Section title="Profile"><Facts rows={[["Name", me.display_name], ["Email", me.email], ["Access", label(me.role)]]} /></Section>
      <Section title="Appearance"><div role="group" aria-label="Theme" className="flex gap-2">{(["dark", "light"] as const).map((t) => <Btn key={t} aria-pressed={(me.preferences.theme ?? "dark") === t} className={(me.preferences.theme ?? "dark") === t ? "!bg-raised" : ""} onClick={() => act(async () => { await patch("/auth/me/preferences", undefined, { theme: t }); await refresh(); })}>{label(t)}</Btn>)}</div></Section>
      <Section title="Sign-in security">
        <p className="mb-3"><Status value={me.mfa_enabled ? "confirmed" : "missing"}>{me.mfa_enabled ? "Two-step sign-in is on" : "Two-step sign-in is off"}</Status></p>
        <div className="flex flex-wrap gap-2">{!me.mfa_enabled && <Btn kind="primary" onClick={() => setMfa(true)}>Turn on two-step sign-in</Btn>}<FormBtn text="Change password" title="Change password" action="Change password" done="Password changed. Other devices were signed out" fields={[{ name: "current", label: "Current password", type: "password", required: true, autoComplete: "current-password" }, { name: "new", label: "New password", type: "password", required: true, autoComplete: "new-password", hint: "Use at least 14 characters. A short sentence works well." }]} save={(v) => post("/auth/password", undefined, v as never)} /></div>
        {mfa && <Dialog title="Two-step sign-in" onClose={() => { setMfa(false); void refresh(); }}><SetUpMfa plain done={async () => { setMfa(false); await refresh(); }} /></Dialog>}
      </Section>
      <Section title="Where you are signed in"><Load q={q}>{(rows) => <ul className="rows">{rows.map((s) => <li key={s.id} className="flex flex-wrap items-center justify-between gap-2 py-2"><span>{s.device_name ?? s.user_agent ?? "Unknown device"}<span className="block text-muted">{label(s.kind)}, last used {dateTime(s.last_seen_at)}</span></span>{s.current ? <Status value="current">This session</Status> : <Act run={() => del("/auth/sessions/{id}", { id: s.id })} done="Signed out there">Sign out</Act>}</li>)}</ul>}</Load></Section>
    </>
  );
}

function Desktop() {
  return desktop.available ? <><Hotkeys /><Leftovers /></> : <><p className="mb-3 max-w-[70ch]">The Windows app records the meeting sound and your microphone, gives you shortcuts that work in any program, and shows the private meeting panel. Install it on your Windows computer, enter this server's address, and approve the computer here.</p><NavLink className="btn" to="/device">Approve a computer</NavLink></>;
}

const SETS: Record<string, string> = { read: "Read only", send: "Read, and send approved email", write: "Read, and save approved files", transcripts: "Meeting transcripts" };
function Integrations() {
  const [params, setParams] = useSearchParams();
  const q = useGet("/integrations");
  const [runs, setRuns] = useState<string | null>(null);
  const toast = useToast();
  return (
    <>
      {params.get("connected") && <div className="mb-4"><Note>{label(params.get("connected")!)} is connected. The first synchronisation has started. <button className="text-accent hover:underline" onClick={() => setParams({})}>Dismiss</button></Note></div>}
      {params.get("error") && <div className="mb-4"><Note bad>{params.get("error")}</Note></div>}
      <p className="mb-5 max-w-[72ch] text-muted">Connections read by default. Sending email or saving a file always needs your approval of that exact item.</p>
      <Load q={q}>{(rows) => <>{rows.map((p) => (
        <Section key={p.provider} title={p.label} action={<Status value={!p.configured ? "missing" : p.accounts.some((a) => a.status === "connected") ? "connected" : "pending"}>{!p.configured ? "Not set up on the server" : p.accounts.some((a) => a.status === "connected") ? "Connected" : "Not connected"}</Status>}>
          {!p.configured ? <p className="max-w-[72ch]">Register an app with {p.label}, use the return address <span className="break-all font-mono text-[13px]">{p.redirect_uri}</span>, and put the client ID and secret in the server's secret files. The operations guide has the steps.</p> : (
            <div className="mb-3 flex flex-wrap gap-2">{Object.entries(p.scope_sets).map(([set, scopes]) => <Act key={set} title={(scopes as string[]).join(" ")} run={async () => { const r = await post("/integrations/{provider}/connect", { provider: p.provider }, { scope_set: set }); window.location.assign(r.url); }}>Connect: {(SETS[set] ?? label(set)).toLowerCase()}</Act>)}</div>)}
          {p.accounts.map((a) => <div key={a.id} className="panel mt-3 p-4"><div className="mb-2 flex flex-wrap justify-between gap-2"><strong>{a.external_account}</strong><Status value={a.status} /></div>
            <Facts rows={[["Can do", Object.entries(a.capabilities).filter(([, v]) => v).map(([k]) => label(k)).join(", ") || "Nothing"], ["Last success", dateTime(a.last_success_at) || "Never"], ["Last problem", a.last_error], p.provider === "google" && ["Email labels", ((a.config.labels as string[]) ?? []).join(", ") || "Inbox"]]} />
            <div className="mt-3 flex flex-wrap gap-2"><Act run={async () => { const r = await post("/integrations/accounts/{id}/sync", { id: a.id }); toast(`Started ${(r as { started: number }).started} of its synchronisations`); }}>Synchronise now</Act><Btn onClick={() => setRuns(runs === a.id ? null : a.id)} aria-expanded={runs === a.id}>History</Btn>
              {p.provider === "google" && <FormBtn text="Choose labels" title="Email labels" action="Save labels" done="Labels saved" initial={a.config} intro="Only email with one of these Gmail labels is read." fields={[{ name: "labels", type: "tags", hint: "Separate with commas. Leave empty for the inbox." }]} save={(v) => patch("/integrations/accounts/{id}", { id: a.id }, { labels: v.labels }, a.version)} />}
              {a.status !== "disconnected" && <Act kind="quiet" run={() => post("/integrations/accounts/{id}/disconnect", { id: a.id })} done="Disconnected" confirm={{ title: `Disconnect ${a.external_account}?`, text: "Stratum forgets its access. Records already imported stay. Also remove Stratum in the provider's own security page.", action: "Disconnect" }}>Disconnect</Act>}</div>
            {runs === a.id && <Runs id={a.id} />}</div>)}
        </Section>
      ))}</>}</Load>
      <Crm />
    </>
  );
}
function Runs({ id }: { id: string }) {
  const q = useGet("/integrations/accounts/{id}/runs", { id });
  return <div className="mt-3"><Load q={q} empty={<p className="text-muted">It has not run yet.</p>}>{(rows) => <ul className="rows">{rows.map((r) => <li key={r.id} className="flex flex-wrap justify-between gap-2 py-1.5"><span>{label(r.stream)}, {dateTime(r.created_at)}{r.error && <span className="block text-bad">{r.error}</span>}</span><Status value={r.status}>{Object.entries(r.stats).map(([k, v]) => `${label(k)} ${String(v)}`).join(", ") || undefined}</Status></li>)}</ul>}</Load></div>;
}
function Crm() {
  const c = useGet("/integrations/crm").data as { detail: string } | undefined;
  return c ? <Section title="CRM"><p className="max-w-[72ch] text-muted">{c.detail}</p></Section> : null;
}

type Sys = {
  database: boolean; redis: boolean; ollama: boolean; scanner: string; scan_policy: string; models: { name: string; size: number }[]; loaded_models: string[]; gpu: { name: string; memory_total_mib: number; memory_used_mib: number; utilisation_percent: number; temperature_c: number; driver: string } | null; gpu_enabled: boolean;
  lease: { workload: string; model: string; held: boolean } | null; queues: { queue: string; waiting: number; oldest_seconds: number }[]; failed_jobs: number; disk: { free: number; total: number; evidence_bytes: number; reserve: number; blocked: boolean; days_left: number | null }; memory_mib: { total: number; available: number }; load: number[]; scheduler_seen_at: string | null; environment: string;
};
function System() {
  const q = useGet("/ops/status", undefined, { poll: 10_000 });
  return <Load q={q}>{(raw) => { const s = raw as unknown as Sys; const stale = !s.scheduler_seen_at || Date.now() - Date.parse(s.scheduler_seen_at) > 180_000; return (
    <div className="max-w-4xl">
      {s.disk.blocked && <div className="mb-4"><Note bad>The disk is nearly full, so uploads and backups have stopped. Free some space or add storage.</Note></div>}
      <Section title="Services"><Facts rows={[["Database", <Status key="1" value={s.database ? "ready" : "failed"} />], ["Queue", <Status key="2" value={s.redis ? "ready" : "failed"} />], ["Scheduler", <Status key="3" value={stale ? "failed" : "ready"}>{stale ? "Not running" : `Seen ${dateTime(s.scheduler_seen_at)}`}</Status>], ["Local AI", <Status key="4" value={s.ollama ? "ready" : "missing"}>{s.ollama ? "Ready" : "Ollama cannot be reached"}</Status>], ["Malware scanner", <Status key="5" value={s.scanner === "ready" ? "ready" : "missing"}>{label(s.scanner)}{s.scan_policy === "optional" && ". Unscanned files can still be opened"}</Status>], ["Environment", label(s.environment)]]} /></Section>
      <Section title="Graphics card">{s.gpu ? <Facts rows={[["Card", s.gpu.name], ["Memory", `${s.gpu.memory_used_mib} of ${s.gpu.memory_total_mib} MiB used`], ["Load", `${s.gpu.utilisation_percent}%, ${s.gpu.temperature_c} °C`], ["Driver", s.gpu.driver], ["In use by", s.lease?.held ? `${label(s.lease.workload)}: ${s.lease.model}` : "Nothing"]]} /> : <p className="text-muted">{s.gpu_enabled ? "The GPU is switched on in the configuration, but none was found here. Check the NVIDIA driver and container toolkit." : "GPU use is off. AI and transcription run on the processor, which is slower."}</p>}</Section>
      <Section title="Computer"><Facts rows={[["Disk free", `${bytes(s.disk.free)} of ${bytes(s.disk.total)}`], ["Evidence stored", bytes(s.disk.evidence_bytes)], ["Disk will last", s.disk.days_left === null ? "Not enough history to say" : s.disk.days_left > 1825 ? "More than five years at the current rate" : `About ${s.disk.days_left} days at the current rate`], ["Memory available", `${bytes((s.memory_mib.available ?? 0) * 1048576)} of ${bytes((s.memory_mib.total ?? 0) * 1048576)}`], ["Processor load", s.load.map((x) => x.toFixed(2)).join(", ")]]} /></Section>
      <Section title="Waiting work">{s.queues.length ? <Facts rows={s.queues.map((x) => [label(x.queue), `${x.waiting}, oldest ${Math.round(x.oldest_seconds / 60)} min`] as const)} /> : <p className="text-muted">Nothing is waiting.</p>}{s.failed_jobs > 0 && <p className="mt-2"><NavLink to="/settings/jobs">{s.failed_jobs} failed {s.failed_jobs === 1 ? "job needs" : "jobs need"} attention</NavLink></p>}</Section>
    </div>
  ); }}</Load>;
}

function Jobs() {
  const [status, set] = useState("");
  const q = useGet("/ops/jobs", { status, limit: 100 }, { poll: 10_000 });
  return (<>
    <div className="mb-4 max-w-56"><Field def={{ name: "status", none: "Every status", options: ["queued", "running", "succeeded", "failed", "dead", "cancelled"] }} value={status} onChange={(v) => set(v as string)} /></div>
    <Load q={q} empty={<Empty>No background work matches.</Empty>}>{({ items }) => <div className="overflow-x-auto"><table className="table min-w-[640px]"><thead><tr><th scope="col">Work</th><th scope="col">Status</th><th scope="col">Tries</th><th scope="col">Created</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead><tbody>{items.map((j) => <tr key={j.id}><td>{label(j.kind.replace(/[._]/g, " "))}<span className="block text-muted">{label(j.queue)}</span>{j.error && <span className="block text-bad">{j.error}</span>}</td><td><Status value={j.status}>{j.status === "dead" ? "Gave up" : undefined}</Status></td><td className="font-mono">{j.attempts} of {j.max_attempts}</td><td className="whitespace-nowrap text-muted">{dateTime(j.created_at)}</td><td>{["dead", "failed", "cancelled"].includes(j.status) && <Act run={() => post("/ops/jobs/{id}/retry", { id: j.id })} done="Queued again">Try again</Act>}{j.status === "queued" && <Act kind="quiet" run={() => post("/ops/jobs/{id}/cancel", { id: j.id })} done="Cancelled">Cancel</Act>}</td></tr>)}</tbody></table></div>}</Load>
  </>);
}

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
function Schedules() {
  const q = useGet("/ops/schedules");
  return <><p className="mb-4 text-muted">Times are London time, and follow the clock changes.</p><Load q={q}>{(rows) => <ul className="rows max-w-3xl">{rows.map((s) => <li key={s.name} className="flex flex-wrap items-center justify-between gap-2 py-2.5"><span>{s.label}<span className="block text-muted">{!s.enabled ? "Off" : s.every ? `Every ${s.every} minutes` : `${s.weekday === null ? "Every day" : `Every ${DAYS[s.weekday]}`} at ${s.at}`}{s.last_run ? `, last ran ${dateTime(s.last_run)}` : ", has not run yet"}</span></span>
    <FormBtn text="Change" aria-label={`Change ${s.label}`} title={s.label} action="Save schedule" done="Schedule saved" initial={{ ...s, weekday: s.weekday === null ? "" : String(s.weekday) }} fields={[{ name: "enabled", label: "Run this", type: "check" }, ...(s.every ? [{ name: "every", label: "Every how many minutes", type: "number" as const, min: 5, required: true }] : [{ name: "at", label: "Time (24-hour, for example 07:00)", required: true }]), ...(s.weekday !== null ? [{ name: "weekday", label: "Day", required: true, options: DAYS.map((d, i) => [String(i), d] as const) }] : [])]} save={(v) => put("/ops/schedules/{name}", { name: s.name }, { ...v, ...(v.weekday !== undefined && { weekday: Number(v.weekday) }) } as never)} /></li>)}</ul>}</Load></>;
}

function Workflows() {
  const q = useGet("/workflows", { limit: 100 });
  const fields = [{ name: "stages", type: "textarea" as const, rows: 10, required: true, hint: "One stage on each line, in order." }];
  const read = (v: string) => v.split("\n").map((x) => x.trim().toLowerCase().replace(/\s+/g, "_")).filter(Boolean);
  return (
    <Section title="Stages for each kind of matter" action={<FormBtn text="Add stages" title="Stages for a kind of matter" action="Save stages" done="Stages saved" creating initial={{ subtype: "general" }} fields={[{ name: "matter_type", label: "Kind of matter", required: true, options: ["advisory", "er_case", "assignment", "retained"] }, { name: "subtype", label: "Type within it", required: true, hint: "For example grievance. Use general for all others." }, ...fields]} save={(v) => post("/workflows", undefined, { ...v, subtype: String(v.subtype).trim().toLowerCase().replace(/\s+/g, "_"), stages: read(v.stages) } as never)} />}>
      <p className="mb-4 max-w-[72ch] text-muted">Changes apply to later stage moves. The history of each matter is kept.</p>
      <Load q={q} empty={<Empty>The built-in stages are in use. Add your own for any kind of matter.</Empty>}>{({ items }) => <ul className="rows max-w-4xl">{items.map((w) => <li key={w.id} className="flex flex-wrap items-start justify-between gap-2 py-2.5"><span><strong>{label(w.matter_type)}, {label(w.subtype)}</strong><span className="block text-muted">{(w.stages as string[]).map((x) => label(x)).join(", ")}</span></span><FormBtn archive={["/workflows", w.id, w.version]} text="Edit" title={`Stages: ${label(w.subtype)}`} action="Save stages" done="Stages saved" initial={{ stages: (w.stages as string[]).map((x) => label(x)).join("\n") }} fields={fields} save={(v) => patch("/workflows/{id}", { id: w.id }, { stages: read(v.stages) } as never, w.version)} /></li>)}</ul>}</Load>
    </Section>
  );
}

function People() {
  const { me } = useSession();
  const q = useGet("/auth/users");
  return (
    <Section title="People" action={<FormBtn text="Add person" title="Add a person" action="Add person" done="Person added. Now give them access to clients" creating initial={{ role: "readonly" }} fields={[{ name: "display_name", label: "Name", required: true }, { name: "email", type: "email", required: true }, { name: "role", label: "Access", required: true, options: [["member", "Can edit the clients you choose"], ["readonly", "Can read the clients you choose"]] }, { name: "password", label: "First password", type: "password", required: true, autoComplete: "new-password", hint: "At least 14 characters. They must turn on two-step sign-in." }]} save={(v) => post("/auth/users", undefined, v as never)} />}>
      <p className="mb-3 max-w-[72ch] text-muted">Stratum is made for one consultant. Anyone you add sees only the clients and matters that you give them.</p>
      <Load q={q}>{(rows) => <ul className="rows max-w-4xl">{rows.map((u) => <li key={u.id} className="py-3"><div className="flex flex-wrap items-start justify-between gap-2"><span><strong>{u.display_name}</strong><span className="block text-muted">{u.email}, {label(u.role)}, two-step sign-in {u.mfa_enabled ? "on" : "off"}</span></span>{u.id !== me.id && <Act run={() => post("/auth/users/{id}/active", { id: u.id, active: !u.is_active })} done={u.is_active ? "Access stopped" : "Access restored"}>{u.is_active ? "Stop access" : "Restore access"}</Act>}</div>{u.role !== "owner" && <Grants id={u.id} />}</li>)}</ul>}</Load>
    </Section>
  );
}
function Grants({ id }: { id: string }) {
  const q = useGet("/auth/users/{id}/access", { id });
  const clients = useClients();
  return <div className="mt-2 pl-4"><Load q={q} empty={<p className="text-muted">Cannot see any client yet.</p>}>{(rows: S["GrantOut"][]) => <ul>{rows.map((g) => <li key={g.id} className="flex items-center gap-3">{clients.name(g.client_id)}{g.matter_id ? ", one matter" : ", everything"}<Act kind="quiet" run={() => del("/auth/users/{id}/access/{grant_id}", { id, grant_id: g.id })} done="Access removed">Remove</Act></li>)}</ul>}</Load>
    <FormBtn kind="quiet" text="Give access" title="Give access" action="Give access" done="Access given" creating fields={[{ name: "client_id", label: "Client", type: "client", required: true }, { name: "matter_id", label: "Only this matter", type: "matter" }]} save={(v) => post("/auth/users/{id}/access", { id }, v as never)} /></div>;
}

function Backups() {
  const q = useGet("/ops/backups", undefined, { poll: 15_000 });
  const elsewhere = (b: S["BackupRunOut"]) => (b.verification.copies as { device: string | null; at: string }[] | undefined) ?? [];
  return (
    <>
      {desktop.available ? <LocalBackups /> : <p className="max-w-[72ch]">The Stratum Windows app can remind you every day and save a checked copy of a backup on your computer. In that app, open Settings, Backups.</p>}
      <Section title="On the server" className={desktop.available ? "" : "mt-5"} action={<><Act run={() => post("/ops/backups", { drill: true })} done="Restore test started">Test a restore</Act><Act kind={desktop.available ? undefined : "primary"} run={() => post("/ops/backups")} done="Backup started">{desktop.available ? "Back up on the server only" : "Back up now"}</Act></>}>
        <p className="mb-4 max-w-[72ch] text-muted">The server also makes its own backup every night. Backups are encrypted. They can only be opened with the master key, which is not inside them. Keep a copy of that key away from the server.</p>
        <Load q={q} empty={<Empty>No backup has run yet.</Empty>}>{(rows) => <div className="overflow-x-auto"><table className="table min-w-[640px]"><thead><tr><th scope="col">Started</th><th scope="col">Kind</th><th scope="col">Result</th><th scope="col">Size</th><th scope="col">Copy elsewhere</th></tr></thead><tbody>{rows.map((b) => { const copies = elsewhere(b); return <tr key={b.id}><td className="whitespace-nowrap">{dateTime(b.created_at)}</td><td>{b.kind === "backup" ? "Backup" : "Restore test"}</td><td><Status value={b.status} />{b.error && <span className="block text-bad">{b.error}</span>}{b.filename && <span className="block break-all font-mono text-xs text-muted">{b.filename}</span>}</td><td>{b.size ? bytes(b.size) : ""}</td><td>{b.kind === "backup" && (b.offhost || copies.length ? <Status value="done">Yes</Status> : <Status value="missing">No</Status>)}{copies.map((c) => <span key={c.at} className="block text-muted">{c.device ?? "A computer"}</span>)}</td></tr>; })}</tbody></table></div>}</Load>
      </Section>
    </>
  );
}
