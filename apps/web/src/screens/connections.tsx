import { useEffect, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import { del, patch, post, put, type S } from "@/lib/api";
import { useAct, useGet, useToast } from "@/lib/data";
import { desktop } from "@/lib/desktop";
import { dateTime, label } from "@/lib/format";
import { FormBtn, type FieldDef } from "@/ui/form";
import { Act, Btn, Facts, Load, Note, Section, Status } from "@/ui/kit";

type Provider = S["stratum__routers__operations__ProviderOut"];
type Waiting = { provider: string; label: string; before: string; until: number };

export function Outside({ href, children }: { href: string; children: ReactNode }) {
  return <a href={href} target="_blank" rel="noreferrer" className="text-accent underline">{children}</a>;
}
function Copied({ text }: { text: string }) {
  const act = useAct();
  return <span className="mt-1 flex flex-wrap items-center gap-2"><span className="break-all font-mono text-[13px] text-text">{text}</span><Btn aria-label="Copy the return address" onClick={() => void act(async () => navigator.clipboard.writeText(text), "Copied")}>Copy</Btn></span>;
}

const STEPS: Record<string, (back: ReactNode) => ReactNode[]> = {
  google: (back) => [
    <>In <Outside href="https://console.cloud.google.com/projectcreate">Google Cloud</Outside>, make a project.</>,
    <>Turn on the <Outside href="https://console.cloud.google.com/apis/library/gmail.googleapis.com">Gmail API</Outside> and the <Outside href="https://console.cloud.google.com/apis/library/calendar-json.googleapis.com">Google Calendar API</Outside> for it.</>,
    <>On the consent screen, add your own email address as a test user. While the app is in testing, Google asks you to connect again every seven days. To avoid that, publish the app: Google then warns once that it has not checked the app, which is expected for one that only you use.</>,
    <>In <Outside href="https://console.cloud.google.com/apis/credentials">Credentials</Outside>, make an OAuth client ID of the type Web application. Add this authorised redirect address: {back}</>,
  ],
  dropbox: (back) => [
    <>In the <Outside href="https://www.dropbox.com/developers/apps">Dropbox App Console</Outside>, make an app with scoped access to the full Dropbox. Stratum still reads only the folders that you choose for each client.</>,
    <>On the Permissions tab, tick account_info.read, files.metadata.read and files.content.read. Tick files.content.write only if you will save approved files to Dropbox. Submit the change.</>,
    <>On the Settings tab, add this redirect address: {back}</>,
    <>Copy the App key and App secret from the same tab.</>,
  ],
  microsoft: (back) => [
    <>In <Outside href="https://entra.microsoft.com">Microsoft Entra</Outside>, open App registrations and register an application. Choose Web, and add this redirect address: {back}</>,
    <>In API permissions, add these delegated Microsoft Graph permissions: offline_access, User.Read, OnlineMeetings.Read and OnlineMeetingTranscript.Read.All. An administrator must approve the last one.</>,
    <>In Certificates and secrets, make a client secret and copy its value, not its ID. Note when it expires.</>,
  ],
  microsoft_calendar: (back) => [
    <>This is for a personal Microsoft account, such as Outlook.com or Microsoft 365 Family. It is separate from Microsoft Teams and changes nothing there.</>,
    <>In <Outside href="https://entra.microsoft.com">Microsoft Entra</Outside>, open App registrations and register an application. Microsoft may first ask you to make a free directory. For supported account types, choose one that includes personal Microsoft accounts.</>,
    <>Choose Web, and add this redirect address: {back}</>,
    <>In API permissions, add these delegated Microsoft Graph permissions: offline_access, User.Read and Calendars.Read. No administrator is needed.</>,
    <>In Certificates and secrets, make a client secret and copy its value, not its ID. Enter its last day here too, and Stratum reminds you before it ends.</>,
  ],
};
const NAMES: Record<string, [string, string]> = { google: ["Client ID", "Client secret"], dropbox: ["App key", "App secret"], microsoft: ["Application (client) ID", "Client secret value"], microsoft_calendar: ["Application (client) ID", "Client secret value"] };

function SetUp({ p }: { p: Provider }) {
  const [id, secret] = NAMES[p.provider] ?? ["Client ID", "Client secret"];
  const here = desktop.base() || window.location.origin;
  const back = new URL(p.redirect_uri).origin;
  const kept = p.source === "app";
  const fields: FieldDef[] = [
    { name: "client_id", label: id, required: true },
    { name: "client_secret", label: secret, type: "password", required: !kept, autoComplete: "new-password", hint: kept ? `Saved ${dateTime(p.saved_at)}. Leave empty to keep it.` : "Stored encrypted. Stratum never shows it again." },
    ...(p.provider === "microsoft" ? [{ name: "tenant", label: "Tenant", hint: "Your tenant ID or domain. Leave as organizations if you are not sure." }] : []),
    ...(p.provider.startsWith("microsoft") ? [{ name: "secret_expires_on", label: "Last day of the secret", type: "date" as const, hint: "Optional. Stratum reminds you 30 days and 7 days before." }] : []),
  ];
  return (
    <>
      <FormBtn wide kind={p.configured ? undefined : "primary"} text={p.configured ? `Change ${p.label} setup` : `Set up ${p.label}`} title={`Set up ${p.label}`} action="Save" done={`${p.label} is set up. Now connect your account`} fields={fields} initial={{ client_id: p.client_id, tenant: p.tenant, secret_expires_on: p.secret_expires_on }}
        intro={<ol className="list-decimal space-y-2 pl-5">{STEPS[p.provider]?.(<Copied text={p.redirect_uri} />).map((step, n) => <li key={n}>{step}</li>)}<li>Paste the details here.</li></ol>}
        save={(v) => put("/integrations/{provider}/setup", { provider: p.provider }, { client_id: v.client_id, client_secret: v.client_secret ?? undefined, tenant: v.tenant ?? undefined, ...(p.provider.startsWith("microsoft") && { secret_expires_on: v.secret_expires_on || null }) })} />
      {back !== here && <div className="basis-full"><Note bad>{p.label} returns to {back}, but you are using {here}. The server has the wrong address in its settings, so connecting will not finish until that is corrected during installation.</Note></div>}
    </>
  );
}

const SETS: Record<string, string> = { read: "Read only", send: "Read, and send approved email", write: "Read, and save approved files", transcripts: "Meeting transcripts", calendar: "Calendar only", calendar_write: "Calendar, read and change" };
export function Connections() {
  const [params, setParams] = useSearchParams();
  const [runs, setRuns] = useState<string | null>(null);
  const toast = useToast();
  const [waiting, wait] = useState<Waiting | null>(null);
  const q = useGet("/integrations", undefined, { poll: waiting ? 2000 : false });
  const mark = (p: Provider) => p.accounts.map((a) => `${a.id} ${a.status} ${a.version}`).join();
  const current = q.data?.find((p) => p.provider === waiting?.provider);
  const calendars = useGet("/calendars").data;
  const finished = !!waiting && !!current && mark(current) !== waiting.before && current.accounts.some((a) => a.status === "connected");
  useEffect(() => {
    if (!waiting) return;
    if (finished) { wait(null); toast(`${waiting.label} is connected. The first synchronisation has started`); return; }
    const timer = setTimeout(() => wait(null), Math.max(0, waiting.until - Date.now()));
    return () => clearTimeout(timer);
  }, [waiting, finished, toast]);
  const connect = async (p: Provider, set: string) => {
    const { url } = await post("/integrations/{provider}/connect", { provider: p.provider }, { scope_set: set, desktop: desktop.available });
    if (!desktop.available) return window.location.assign(url);
    await desktop.call("open_sign_in", { url });
    wait({ provider: p.provider, label: p.label, before: mark(p), until: Date.now() + 10 * 60_000 });
  };
  return (
    <>
      {params.get("connected") && <div className="mb-4"><Note>{q.data?.find((p) => p.provider === params.get("connected"))?.label ?? label(params.get("connected"))} is connected. The first synchronisation has started. <button className="text-accent hover:underline" onClick={() => setParams({})}>Dismiss</button></Note></div>}
      {params.get("error") && <div className="mb-4"><Note bad>{params.get("error")}</Note></div>}
      <p className="mb-5 max-w-[72ch] text-muted">Connections read by default. Sending email or saving a file always needs your approval of that exact item.</p>
      <Load q={q}>{(rows) => <>{rows.map((p) => (
        <Section key={p.provider} title={p.label} action={<Status value={!p.configured ? "missing" : p.accounts.some((a) => a.status === "connected") ? "connected" : "pending"}>{!p.configured ? "Not set up" : p.accounts.some((a) => a.status === "connected") ? "Connected" : "Not connected"}</Status>}>
          {waiting?.provider === p.provider && <div className="mb-3"><Note>Finish signing in to {p.label} in your browser. This page updates by itself. <button className="text-accent hover:underline" onClick={() => wait(null)}>Stop waiting</button></Note></div>}
          {!p.configured && <p className="mb-3 max-w-[72ch]">{p.label} needs an application that you register once. It is free, and Set up shows each step.</p>}
          <div className="mb-3 flex flex-wrap gap-2">
            {p.configured && Object.entries(p.scope_sets).map(([set, scopes]) => <Act key={set} title={(scopes as string[]).join(" ")} run={() => connect(p, set)}>Connect: {(SETS[set] ?? label(set)).toLowerCase()}</Act>)}
            <SetUp p={p} />
            {p.source === "app" && <Act kind="quiet" run={() => del("/integrations/{provider}/setup", { provider: p.provider })} done="Setup removed" confirm={{ title: `Remove the ${p.label} setup?`, text: "Stratum forgets the client ID and secret. Connected accounts stop synchronising. Records already imported stay.", action: "Remove setup" }}>Remove setup</Act>}
          </div>
          {p.accounts.map((a) => <div key={a.id} className="panel mt-3 p-4"><div className="mb-2 flex flex-wrap justify-between gap-2"><strong>{a.external_account}</strong><Status value={a.status} /></div>
            <Facts rows={[["Can do", Object.entries(a.capabilities).filter(([, v]) => v).map(([k]) => label(k)).join(", ") || "Nothing"], ["Last success", dateTime(a.last_success_at) || "Never"], ["Last problem", a.last_error], p.provider === "google" && !!a.capabilities.mail_read && ["Email labels", ((a.config.labels as string[]) ?? []).join(", ") || "Inbox"]]} />
            <Calendars rows={calendars?.filter((c) => c.account_id === a.id)} />
            <div className="mt-3 flex flex-wrap gap-2"><Act run={async () => { const r = await post("/integrations/accounts/{id}/sync", { id: a.id }); toast(`Started ${(r as { started: number }).started} of its synchronisations`); }}>Synchronise now</Act><Btn onClick={() => setRuns(runs === a.id ? null : a.id)} aria-expanded={runs === a.id}>History</Btn>
              {p.provider === "google" && !!a.capabilities.mail_read && <FormBtn text="Choose labels" title="Email labels" action="Save labels" done="Labels saved" initial={a.config} intro="Only email with one of these Gmail labels is read." fields={[{ name: "labels", type: "tags", hint: "Separate with commas. Leave empty for the inbox." }]} save={(v) => patch("/integrations/accounts/{id}", { id: a.id }, { labels: v.labels }, a.version)} />}
              {a.status !== "disconnected" && <Act kind="quiet" run={() => post("/integrations/accounts/{id}/disconnect", { id: a.id })} done="Disconnected" confirm={{ title: `Disconnect ${a.external_account}?`, text: "Stratum forgets its access. Records already imported stay. Also remove Stratum in the provider's own security page.", action: "Disconnect" }}>Disconnect</Act>}</div>
            {runs === a.id && <Runs id={a.id} />}</div>)}
        </Section>
      ))}</>}</Load>
      <Crm />
    </>
  );
}
const ACCESS: Record<string, string> = { owner: "Yours", writer: "You can change it", reader: "Read only", free_busy: "Free and busy times only" };
function Calendars({ rows }: { rows?: S["CalendarOut"][] }) {
  if (!rows?.length) return null;
  return (
    <div className="mt-3">
      <h3 className="font-semibold">Calendars</h3>
      <p className="max-w-[72ch] text-muted">Stratum reads events only from the calendars that you choose. It can change only test calendars, and only after you allow that in Calendar sync. Until every item in Governance sign-off is confirmed, choose only calendars with made-up events.</p>
      <ul className="rows">{rows.map((c) => (
        <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-1.5"><span className="min-w-0 break-words">{c.name}{c.is_primary && " (main calendar)"}</span>
          <span className="flex flex-wrap items-center gap-3"><span className="text-muted">{c.missing_since ? `No longer listed since ${dateTime(c.missing_since)}` : ACCESS[c.access]}{c.is_read && ", read by Stratum"}{c.is_test && ", test calendar"}</span>
            {(c.is_test || c.access === "owner" && !c.is_primary && !c.missing_since) && <Act aria-label={`${c.is_test ? "Stop using" : "Use"} ${c.name} as a test calendar`} run={() => patch("/calendars/{id}", { id: c.id }, { is_test: !c.is_test }, c.version)} done={c.is_test ? `${c.name} is no longer a test calendar` : `${c.name} is a test calendar`}
              confirm={c.is_test ? undefined : { title: `Use ${c.name} as a test calendar?`, text: "Only do this for a calendar that holds nothing but made-up events. Once you allow it in Calendar sync, Stratum can add, change and delete events in it.", action: "Use as test calendar" }}>{c.is_test ? "Not a test calendar" : "Use as test calendar"}</Act>}
            {(c.is_read || c.access !== "free_busy" && !c.missing_since) && <Act aria-label={`${c.is_read ? "Stop reading" : "Read"} ${c.name}`} run={() => patch("/calendars/{id}", { id: c.id }, { is_read: !c.is_read }, c.version)} done={c.is_read ? `Stopped reading ${c.name}. Its events are hidden, not deleted` : `Reading ${c.name}`}>{c.is_read ? "Stop reading" : "Read"}</Act>}</span></li>))}
      </ul>
    </div>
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
