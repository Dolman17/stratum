import { ArrowDown, ArrowUp, Plus, X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ApiError, get, patch, post, put, type S } from "@/lib/api";
import { explain, useAct, useClients, useGet, useSession, useToast } from "@/lib/data";
import { desktop } from "@/lib/desktop";
import { date, dateTime, label, plural, time } from "@/lib/format";
import { AiProgress } from "./ai-progress";
import { ApproveClaude, ClaudeReview, ClaudeTerms, NAMES, useClaude } from "./hearing-claude";
import { Cites, EvidenceDialog, type Cite } from "@/ui/evidence";
import { Field, FormBtn } from "@/ui/form";
import { Act, Btn, Empty, Facts, Load, Note, Section, Status } from "@/ui/kit";

export type Hearing = S["HearingOut"];
export type Script = S["ScriptOut"];
export type ScriptSection = S["ScriptSection"];
export type Block = S["ScriptBlock"];
type Of = { m: S["MeetingOut"]; open: boolean };

export const HEARING_TYPES = [["disciplinary", "Disciplinary"], ["grievance", "Grievance"], ["appeal", "Appeal"], ["investigation", "Investigation"], ["witness", "Witness interview"], ["capability", "Capability"], ["sickness", "Sickness absence"], ["probation", "Probation"], ["redundancy", "Redundancy consultation"], ["general", "Other hearing"]] as const;
const STATES: Record<string, [string, string]> = {
  not_set_up: ["none", "Not set up as a hearing"], needs_confirmation: ["needs_review", "Needs your confirmation"], scheduled: ["waiting", "Preparation is planned"], preparing: ["running", "Preparing"], ready: ["ready", "Script ready"], incomplete: ["pending", "Script ready, with gaps"],
  failed: ["failed", "Preparation failed"], off: ["none", "Automatic preparation is off"], missed: ["missed", "Not prepared in time"], started: ["active", "Hearing under way"], adjourned: ["on_hold", "Adjourned"], finished: ["done", "Finished"], cancelled: ["none", "Cancelled"], duplicate: ["none", "Copy of another meeting"],
};
export const STEP: Record<string, string> = { queued: "Waiting to start", syncing: "Checking Dropbox for changes", reading: "Reading new documents", writing: "Writing the script" };
export const HearingState = ({ h }: { h: Hearing }) => <Status value={STATES[h.state]?.[0]}>{h.state === "preparing" && h.run ? STEP[h.run.status] ?? "Preparing" : STATES[h.state]?.[1] ?? label(h.state)}</Status>;
export const useHearing = (id: string) => useGet("/meetings/{id}/hearing", { id }, { enabled: !!id });
/** A person's local time of the hearing, when its calendar uses another time zone than London. */
const there = (at: string, zone: string) => (zone && zone !== "Europe/London" ? `, ${new Intl.DateTimeFormat("en-GB", { timeZone: zone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(at))} ${zone.replace("_", " ")}` : "");

/** On a large screen the panel holds everything and leaves the left third for the call. On a smaller one it is a narrow window beside it. */
export function panelSize(s: { availWidth: number; availHeight: number; availLeft?: number; availTop?: number }) {
  if (s.availWidth < 1880) return "width=500,height=860";
  const call = Math.max(640, Math.round(s.availWidth * 0.3));
  return `width=${s.availWidth - call},height=${s.availHeight},left=${(s.availLeft ?? 0) + call},top=${s.availTop ?? 0}`;
}

/** Opens the reading panel: a window that stays on top in the Windows app, an ordinary window in a browser. */
export function OpenPanel({ id }: { id: string }) {
  const toast = useToast();
  return <Btn onClick={() => {
    if (desktop.available) return desktop.call("open_panel", { meetingId: id }).catch((e) => toast(explain(e), true));
    if (!window.open(`/panel?meeting=${id}`, "stratum-panel", `popup,${panelSize(window.screen)}`)) toast("The browser blocked the panel. Allow pop-ups for Stratum, or open it from the Windows app", true);
  }}>Open private panel</Btn>;
}

// --- Who chairs, and when it is prepared ---------------------------------------------------------------------------
export function HearingSetup({ m, open }: Of) {
  const q = useHearing(m.id);
  const claude = useClaude(m.client_id, m.matter_id);
  const offered = !!claude?.available && !!m.matter_id;
  const change = (v: object) => patch("/meetings/{id}/hearing", { id: m.id }, v, q.data?.version ?? undefined);
  const confirm = offered && claude ? (
    <ApproveClaude offer={claude} text="Yes, I chair it" run={(v) => change({ chair: "me", ...v })}><Act run={() => change({ chair: "me" })} done="Confirmed, without Claude">Yes, but without Claude</Act></ApproveClaude>
  ) : <Act kind="primary" run={() => change({ chair: "me" })} done="Confirmed">Yes, I chair it</Act>;
  return (
    <Section title="Hearing preparation" action={open && q.data && q.data.state !== "not_set_up" && <>
      <FormBtn text="Change" title="Hearing preparation" action="Save" done="Saved" initial={{ ...q.data, lead_hours: q.data.lead_minutes ? q.data.lead_minutes / 60 : null }} fields={[{ name: "hearing_type", label: "Kind of hearing", required: true, options: HEARING_TYPES }, { name: "chair", label: "Who chairs it", required: true, options: [["me", "I do"], ["someone_else", "Somebody else"], ["undecided", "Not decided yet"]] }, { name: "automation", label: "Prepare by itself", required: true, options: [["default", "As in Settings"], ["on", "Yes, for this hearing"], ["off", "No, not for this hearing"]] }, { name: "lead_hours", label: "How many hours before it starts", type: "number", min: 0.5, step: "0.5", hint: "Leave empty to use the time from Settings." }]}
        save={({ lead_hours, ...v }) => change({ ...v, lead_minutes: lead_hours ? Math.round(Number(lead_hours) * 60) : null })} />
      {q.data.state === "preparing" ? <Act run={() => post("/meetings/{id}/hearing/stop", { id: m.id })} done="Stopped">Stop preparing</Act> : !["started", "adjourned", "finished", "cancelled", "duplicate"].includes(q.data.state) && <Act kind={q.data.script_id ? undefined : "primary"} disabled={!m.matter_id} run={() => post("/meetings/{id}/hearing/prepare", { id: m.id })} done="Preparing now">{q.data.script_id ? "Prepare again" : "Prepare now"}</Act>}</>}>
      <Load q={q}>{(h) => h.state === "not_set_up" ? (
        <div className="flex flex-wrap items-center gap-3"><p className="max-w-[64ch] text-muted">If you chair this meeting, Stratum can prepare a script from the documents of the case before it starts.</p>{open && confirm}</div>
      ) : (
        <div className="flex flex-col gap-3">
          <Facts rows={[["Status", <span key="s"><HearingState h={h} />{h.detail && <span className="block text-muted">{h.detail}</span>}</span>], ["Kind", HEARING_TYPES.find(([k]) => k === h.hearing_type)?.[1]], ["Chair", { me: `You${h.chair_basis === "appointment" ? ", from your appointment on this case" : ", as you confirmed"}`, someone_else: "Somebody else", undecided: "Not confirmed yet" }[h.chair]],
            ["Prepared", h.state === "scheduled" && h.prepare_at ? `On ${dateTime(h.prepare_at)} London time${there(h.prepare_at, h.timezone)}` : h.run?.finished_at ? dateTime(h.run.finished_at) : null], !!h.continues_id && ["Continues", <Link key="c" to={`/meetings/${h.continues_id}`}>The earlier session</Link>]]} />
          {!m.matter_id && <Note>Choose the case first, with Edit above. The script is made from that case only.</Note>}
          {h.chair === "undecided" && open && <div className="flex flex-col gap-2"><span>Do you chair this hearing?</span><div className="flex flex-wrap items-center gap-2">{confirm}<Act run={() => change({ chair: "someone_else" })} done="Saved">No</Act></div></div>}
          {h.chair === "me" && m.matter_id && <AiProgress matterId={m.matter_id} meetingId={m.id} />}
          {h.run && <Preparation run={h.run} />}
          {h.chair === "me" && m.matter_id && <ClaudeReview m={m} open={open} change={change} />}
        </div>
      )}</Load>
    </Section>
  );
}

type Manifest = { reference: string; title: string; version: number; analysed: boolean };
function Preparation({ run }: { run: S["PreparationRunOut"] }) {
  const cover = run.coverage as { summary?: string };
  const papers = run.manifest as unknown as Partial<Manifest>[];
  return (
    <div className="flex flex-col gap-2">
      {run.error && <Note bad>{run.error}</Note>}
      {cover.summary && <p className="text-muted">{cover.summary}.{run.synced_at && ` Dropbox was checked ${dateTime(run.synced_at)}.`}</p>}
      {run.unresolved.length > 0 && <Note><span>Check before the hearing:<span className="mt-1 block">{run.unresolved.map((x, i) => <span key={i} className="block">{String(x)}</span>)}</span></span></Note>}
      {papers.length > 0 && <details><summary className="cursor-pointer text-accent">{plural(papers.length, "document")} used for this script</summary><ul className="mt-1">{papers.map((p, i) => <li key={i}><span className="font-mono text-[13px]">{p.reference}</span> {p.title}{p.version ? `, version ${p.version}` : ""}</li>)}</ul></details>}
    </div>
  );
}

// --- Meetings that may be hearings -----------------------------------------------------------------------------------
export function Hearings() {
  const q = useGet("/hearings");
  const { canWrite } = useSession();
  const clients = useClients();
  if (!q.data?.hearings.length && !q.data?.to_confirm.length) return q.error ? <Section title="Hearings"><Load q={q}>{() => null}</Load></Section> : null;
  const { hearings, to_confirm } = q.data;
  return (
    <Section title="Hearings">
      {to_confirm.length > 0 && <div className="mb-4"><h3 className="mb-1">Are these hearings that you chair?</h3><ul className="rows">{to_confirm.map((x) => (
        <li key={x.meeting_id ?? x.event_id} className="flex flex-wrap items-center justify-between gap-3 py-2.5"><span><span className="font-medium">{x.meeting_id ? <Link to={`/meetings/${x.meeting_id}`}>{x.title}</Link> : x.title}</span><span className="block text-muted">{dateTime(x.starts_at)}{x.client_id && `, ${clients.name(x.client_id)}`}{!x.meeting_id && ", in your calendar"}</span></span>
          {canWrite && <span className="flex gap-2"><ConfirmHearing x={x} />{x.meeting_id && <Act kind="quiet" run={() => decide(x.meeting_id!, { chair: "someone_else" })} done="Saved">Not mine to chair</Act>}</span>}</li>
      ))}</ul></div>}
      {hearings.length > 0 && <div className="overflow-x-auto"><table className="table min-w-[560px]"><thead><tr><th scope="col">When</th><th scope="col">Hearing</th><th scope="col">Script</th></tr></thead><tbody>{hearings.map((h) => (
        <tr key={h.meeting_id}><td className="whitespace-nowrap font-mono text-[13px]">{date(h.starts_at)} {time(h.starts_at)}</td><td><Link className="font-medium" to={`/meetings/${h.meeting_id}`}>{h.title}</Link><span className="block text-muted">{HEARING_TYPES.find(([k]) => k === h.hearing_type)?.[1]}</span></td><td><HearingState h={h} />{h.proposals > 0 && <Link className="block" to={`/meetings/${h.meeting_id}?tab=script`}>{plural(h.proposals, "suggested change")}</Link>}{h.state === "scheduled" && <span className="block text-muted">{dateTime(h.prepare_at)}</span>}</td></tr>
      ))}</tbody></table></div>}
    </Section>
  );
}
const decide = async (id: string, v: object) => patch("/meetings/{id}/hearing", { id }, v, (await get("/meetings/{id}/hearing", { id })).version ?? undefined);
function ConfirmHearing({ x }: { x: S["Candidate"] }) {
  const needs = [...(x.client_id ? [] : [{ name: "client_id", label: "Client", type: "client" as const, required: true }]), ...(x.matter_id ? [] : [{ name: "matter_id", label: "Case", type: "matter" as const, required: true }])];
  const claude = useClaude(x.client_id, x.matter_id);
  return <FormBtn kind="primary" text="Yes, I chair it" aria-label={`Yes, I chair it: ${x.title}`} title={x.title} action="Confirm" done="Confirmed. Preparation follows your settings" initial={{ client_id: x.client_id, hearing_type: "disciplinary", claude: true, claude_names: claude?.names ?? [] }} intro="Stratum prepares a script from the documents of this one case. Nothing is written to your calendar."
    fields={[...needs, { name: "hearing_type", label: "Kind of hearing", options: HEARING_TYPES, required: true }, ...(claude?.available ? [{ name: "claude", label: claude.reads ? "Let Claude prepare this hearing" : "Let Claude review this hearing too", type: "check" as const, hint: <ClaudeTerms offer={claude} /> }, { ...NAMES, when: (v: { claude?: boolean }) => !!v.claude }] : [])]}
    save={async ({ hearing_type, claude: wanted, claude_names, client_id, matter_id }) => {
      let id = x.meeting_id;
      const scope = { client_id: client_id ?? x.client_id, matter_id: matter_id ?? x.matter_id };
      if (!id) id = (await post("/calendar-events/{id}/meeting", { id: x.event_id! }, { ...scope, meeting_type: hearing_type === "appeal" ? "appeal" : "hearing" } as never)).id;
      else if (needs.length) await patch("/meetings/{id}", { id }, scope as never, (await get("/meetings/{id}", { id })).version);
      await decide(id, { chair: "me", hearing_type, ...(claude?.available && wanted ? { claude: true, claude_names } : {}) });
    }} />;
}

// --- The script ----------------------------------------------------------------------------------------------------
const TYPES = [["say", "Read aloud"], ["question", "Question"], ["follow_up", "Follow-up question"], ["prompt", "Private prompt"]] as const;
export const typeName = (t: Block["type"]) => TYPES.find(([k]) => k === t)![1];
const BASIS: Record<string, string> = { unverified: "Not verified. Ask it as an open question", yours: "Your words", case_record: "From the case record" };

export function ScriptBlocks({ blocks, map, open, shown, after }: { blocks: Block[]; map: Record<string, Cite>; open: (id: string) => void; shown?: string | null; after?: (b: Block) => ReactNode }) {
  return <>{blocks.map((b) => (
    <div key={b.id} className="script-block" data-type={b.type}>
      <p className="script-kind">{typeName(b.type)}{BASIS[b.basis!] && <span className={b.basis === "unverified" ? "text-warn" : ""}>. {BASIS[b.basis!]}</span>}</p>
      <p className="words whitespace-pre-wrap">{b.text} <Cites ids={b.citations ?? []} map={map} open={open} shown={shown} /></p>
      {after?.(b)}
    </div>
  ))}</>;
}

export function ScriptTab({ m, open }: Of) {
  const hearing = useHearing(m.id);
  const [version, choose] = useState("");
  const q = useGet("/meetings/{id}/script", { id: m.id, version_id: version || undefined }, { keep: true });
  const versions = useGet("/meetings/{id}/script/versions", { id: m.id }).data ?? [];
  const [editing, edit] = useState<Script | null>(null);
  const [cite, setCite] = useState<string | null>(null);
  const h = hearing.data;
  return (
    <>
      <div className="mb-4 flex flex-wrap items-center gap-3">{h && <HearingState h={h} />}<OpenPanel id={m.id} />{open && h?.state === "finished" && <Reconvene m={m} />}</div>
      {h?.detail && <p className="mb-4 max-w-[72ch] text-muted">{h.detail}</p>}
      {!editing && !version && q.data && <Proposals m={m} open={open} script={q.data} cite={setCite} />}
      <Load q={q} empty={<Empty>There is no script yet. Under Prepare, confirm that you chair this hearing, then choose Prepare now.</Empty>}>{(s) => editing ? (
        <Editor key={editing.id} m={m} from={editing} live={h?.state === "started" || h?.state === "adjourned"} close={() => edit(null)} cite={setCite} />
      ) : (
        <Section title={`Script, version ${s.number}`} action={<>
          <select className="input !w-auto" aria-label="Script version" value={version || s.id} onChange={(e) => choose(e.target.value === h?.script_id ? "" : e.target.value)}>{versions.map((v) => <option key={v.id} value={v.id}>Version {v.number}: {{ generated: "prepared", outline: "outline only", edited: "edited", suggestion: "suggestion accepted", amendment: "changed during the hearing", restored: "restored" }[v.origin] ?? v.origin}, {dateTime(v.created_at)}</option>)}</select>
          {open && s.current && <Btn kind="primary" onClick={() => edit(s)}>Edit script</Btn>}
          {open && !s.current && <Act run={async () => { await post("/meetings/{id}/script/restore", { id: m.id }, { base: versions[0]?.number, version_id: s.id } as never); choose(""); }} done="Restored as a new version">Use this version again</Act>}</>}>
          {s.used_at_start && <p className="mb-3 text-muted">This is the version that was in use when the hearing started.</p>}
          {s.note && <p className="mb-3 text-muted">{s.note}</p>}
          <div className="script max-w-[76ch]">{s.sections.map((x) => <section key={x.id} className="mb-7"><h3 className="mb-1 !text-base">{x.title}</h3>{x.summary && <p className="mb-2 text-muted">{x.summary}</p>}<ScriptBlocks blocks={x.blocks} map={s.citations} open={setCite} shown={cite} /></section>)}</div>
        </Section>
      )}</Load>
      {cite && <EvidenceDialog id={cite} onClose={() => setCite(null)} />}
    </>
  );
}

function Reconvene({ m }: { m: S["MeetingOut"] }) {
  return <FormBtn text="Reconvene" title="Plan a further session" action="Plan session" done="Planned as a meeting of its own" intro="The new session has its own script and record, and links back to this one. Stratum does not write to your calendar or tell anybody." initial={{ join_url: m.join_url }} fields={[{ name: "starts_at", label: "Starts", type: "datetime", required: true, hint: "London time." }, { name: "ends_at", label: "Ends", type: "datetime" }, { name: "join_url", label: "Link to join", type: "url" }]} save={(v) => post("/meetings/{id}/hearing/reconvene", { id: m.id }, v as never)} />;
}

/** Changes that new evidence calls for. Nothing goes into the script until the chair accepts it. */
export function Proposals({ m, open, script, cite }: Of & { script: Script; cite: (id: string) => void }) {
  const q = useGet("/meetings/{id}/proposals", { id: m.id, target: "script" });
  if (!q.data?.length) return null;
  const decide = (id: string, action: "accept" | "dismiss", text?: string) => post("/proposals/{id}", { id }, { action, base: script.number, text } as never);
  return (
    <Section title={plural(q.data.length, "suggested change")}><ul className="rows">{q.data.map((p) => {
      const before = p.before as Partial<Block>, after = p.after as Partial<Block & ScriptSection>;
      const where = script.sections.find((s) => s.id === p.section_id)?.title;
      return (
        <li key={p.id} className="py-3">
          <p className="font-medium">{{ add: p.block_id ? "Add a question" : `Add a section: ${after.title}`, remove: "Remove", revise: "Change" }[p.kind]}{where && p.block_id && <span className="font-normal text-muted"> in {where}</span>}</p>
          <p className="mb-2 text-muted">{p.reason}</p>
          <div className="grid max-w-[100ch] gap-3 lg:grid-cols-2">
            {p.kind !== "add" && <div className="diff-old"><span className="script-kind">Now</span><p>{before.text} <Cites ids={before.citations ?? []} map={p.citations ?? {}} open={cite} /></p></div>}
            {p.kind !== "remove" && <div className="diff-new"><span className="script-kind">Suggested</span>{after.blocks ? <ScriptBlocks blocks={after.blocks} map={p.citations ?? {}} open={cite} /> : <p>{after.text} <Cites ids={after.citations ?? []} map={p.citations ?? {}} open={cite} /></p>}</div>}
          </div>
          {open && <div className="mt-2 flex flex-wrap gap-2"><Act run={() => decide(p.id, "accept")} done="Added to the script as a new version">{p.kind === "remove" ? "Remove it" : "Accept"}</Act>
            {p.block_id && p.kind !== "remove" && <FormBtn text="Edit" title="Use your own words" action="Accept" done="Added to the script as a new version" initial={after} fields={[{ name: "text", type: "textarea", rows: 4, required: true }]} save={(v) => decide(p.id, "accept", v.text)} />}
            <Act kind="quiet" run={() => decide(p.id, "dismiss")} done="Dismissed. It will not be suggested again">Dismiss</Act></div>}
        </li>
      );
    })}</ul></Section>
  );
}

const fresh = () => `own-${crypto.randomUUID().slice(0, 8)}`;
const swap = <T,>(list: T[], i: number, by: number) => { const out = [...list]; [out[i], out[i + by]] = [out[i + by], out[i]]; return out; };
function Editor({ m, from, live, close, cite }: { m: S["MeetingOut"]; from: Script; live: boolean; close: () => void; cite: (id: string) => void }) {
  const [sections, set] = useState<ScriptSection[]>(from.sections);
  const [stale, setStale] = useState("");
  const toast = useToast();
  const act = useAct();
  const dirty = JSON.stringify(sections) !== JSON.stringify(from.sections);
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  const change = (i: number, v: Partial<ScriptSection>) => set((all) => all.map((s, n) => (n === i ? { ...s, ...v } : s)));
  const blocks = (i: number, f: (b: Block[]) => Block[]) => set((all) => all.map((s, n) => (n === i ? { ...s, blocks: f(s.blocks) } : s)));
  const save = async () => {
    try {
      await put("/meetings/{id}/script", { id: m.id }, { base: from.number, sections: sections.map((s) => ({ ...s, blocks: s.blocks.filter((b) => b.text.trim()) })) } as never);
      await act(async () => {}, live ? "Saved as a change made during the hearing" : "Saved as a new version");
      close();
    } catch (e) {
      if (e instanceof ApiError && e.code === "newer_version") setStale(e.message); else toast(explain(e), true);
    }
  };
  return (
    <Section title={`Editing version ${from.number}`} action={<><Btn onClick={close}>{dirty ? "Discard changes" : "Close"}</Btn><Btn kind="primary" disabled={!dirty} onClick={save}>Save new version</Btn></>}>
      {live && <div className="mb-3"><Note>The hearing is under way. Saving records this as a change made during it. The version that you started with is kept.</Note></div>}
      {stale && <div className="mb-3"><Note bad>{stale}. Your text is still here: copy what you need before you discard it.</Note></div>}
      {sections.map((s, i) => (
        <fieldset key={s.id} className="mb-6 rounded border border-line p-4"><legend className="sr-only">{s.title}</legend>
          <div className="mb-3 flex items-end gap-2"><div className="flex-1"><Field def={{ name: `t${s.id}`, label: "Section", required: true }} value={s.title} onChange={(v) => change(i, { title: v as string })} /></div>
            <Btn kind="icon" aria-label={`Move ${s.title} up`} disabled={i === 0} onClick={() => set(swap(sections, i, -1))}><ArrowUp size={16} aria-hidden /></Btn><Btn kind="icon" aria-label={`Move ${s.title} down`} disabled={i === sections.length - 1} onClick={() => set(swap(sections, i, 1))}><ArrowDown size={16} aria-hidden /></Btn><Btn kind="icon" aria-label={`Remove ${s.title}`} disabled={sections.length === 1} onClick={() => set(sections.filter((_, n) => n !== i))}><X size={16} aria-hidden /></Btn></div>
          <ul className="flex flex-col gap-3">{s.blocks.map((b, n) => (
            <li key={b.id} className="grid gap-2 sm:grid-cols-[150px_minmax(0,1fr)_auto]">
              <select className="input" aria-label={`Kind of part ${n + 1} in ${s.title}`} value={b.type} onChange={(e) => blocks(i, (all) => all.map((x) => (x.id === b.id ? { ...x, type: e.target.value as Block["type"] } : x)))}>{TYPES.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>
              <div><textarea className="input" rows={Math.min(8, Math.max(2, Math.ceil(b.text.length / 85)))} aria-label={`Words of part ${n + 1} in ${s.title}`} value={b.text} onChange={(e) => blocks(i, (all) => all.map((x) => (x.id === b.id ? { ...x, text: e.target.value } : x)))} />
                {!!b.citations?.length && <span className="mt-1 flex flex-wrap items-center gap-1.5">{b.citations.map((c) => <span key={c} className="inline-flex items-center"><Cites ids={[c]} map={from.citations} open={cite} /><button className="px-1 text-muted hover:text-ink" aria-label={`Remove reference ${from.citations[c]?.reference ?? ""}`} onClick={() => blocks(i, (all) => all.map((x) => (x.id === b.id ? { ...x, citations: x.citations!.filter((y) => y !== c) } : x)))}>×</button></span>)}</span>}</div>
              <span className="flex"><Btn kind="icon" aria-label={`Move part ${n + 1} up`} disabled={n === 0} onClick={() => blocks(i, (all) => swap(all, n, -1))}><ArrowUp size={16} aria-hidden /></Btn><Btn kind="icon" aria-label={`Move part ${n + 1} down`} disabled={n === s.blocks.length - 1} onClick={() => blocks(i, (all) => swap(all, n, 1))}><ArrowDown size={16} aria-hidden /></Btn><Btn kind="icon" aria-label={`Remove part ${n + 1}`} onClick={() => blocks(i, (all) => all.filter((x) => x.id !== b.id))}><X size={16} aria-hidden /></Btn></span>
            </li>
          ))}</ul>
          <Btn kind="quiet" className="mt-2" onClick={() => blocks(i, (all) => [...all, { id: fresh(), type: "question", text: "", basis: "yours", citations: [], edited: true }])}><Plus size={14} aria-hidden />Add a part</Btn>
        </fieldset>
      ))}
      <Btn onClick={() => set([...sections, { id: fresh(), title: "New section", kind: "own", blocks: [{ id: fresh(), type: "question", text: "", basis: "yours", citations: [], edited: true }] }])}><Plus size={14} aria-hidden />Add a section</Btn>
    </Section>
  );
}
