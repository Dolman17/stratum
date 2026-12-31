import { Bookmark, Mic, Pause, Play, Square } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { del, patch, post, raw, upload, urlFor, type S } from "@/lib/api";
import { useAct, useClients, useGet, useSession } from "@/lib/data";
import { desktop, type CaptureStatus, type Device, type Spool } from "@/lib/desktop";
import { bytes, clock, date, dateTime, label, time } from "@/lib/format";
import { importRecording } from "@/lib/recording";
import { useAiDone } from "@/ui/ai";
import { DraftCard, NewDraft } from "@/ui/approval";
import { Field, FormBtn } from "@/ui/form";
import { Act, Btn, Empty, Facts, Load, Note, PageHead, Section, Status, Tabs } from "@/ui/kit";
import { Panes } from "@/ui/panes";
import { SourcePreview, type Locator } from "@/ui/source";
import { HearingSetup, OpenPanel, ScriptTab, useHearing } from "./hearing";
import { HearingPanel } from "./hearing-panel";
import { RecordTab } from "./hearing-record";
import { meetingFields } from "./meetings";

type Tab = "prepare" | "script" | "live" | "transcript" | "record" | "minutes";
export function Meeting() {
  const { id } = useParams();
  const q = useGet("/meetings/{id}", { id });
  return q.data ? <View key={id} m={q.data} /> : <Load q={q}>{() => null}</Load>;
}

function View({ m }: { m: S["MeetingOut"] }) {
  const [params, setParams] = useSearchParams();
  const { canWrite } = useSession();
  const clients = useClients();
  const tab = (params.get("tab") as Tab | null) ?? (m.status === "completed" ? "transcript" : m.status === "in_progress" ? "live" : "prepare");
  const open = canWrite && m.status !== "cancelled";
  const hearing = useHearing(m.id).data;
  const chairing = !!hearing && hearing.state !== "not_set_up";
  return (
    <Panes contextName="Evidence to hand" context={<PackPane m={m} open={open} />}>
      <PageHead title={m.title} sub={<span className="flex flex-wrap gap-x-4"><span>{dateTime(m.starts_at)}{m.ends_at && `–${time(m.ends_at)}`}</span><Link to={`/clients/${m.client_id}`}>{clients.name(m.client_id)}</Link>{m.matter_id && <Link to={`/matters/${m.matter_id}?tab=meetings`}>Open matter</Link>}<Status value={m.status} /></span>} />
      <div className="flex flex-wrap gap-2 px-6 pb-3">
        {m.join_url && <a className="btn" href={m.join_url} target="_blank" rel="noreferrer">Join call</a>}
        {open && <FormBtn archive={["/meetings", m.id, m.version]} text="Edit" title="Edit meeting" action="Save meeting" done="Meeting saved" initial={m} fields={[...meetingFields, { name: "matter_id", label: "Matter", type: "matter" }]} save={(v) => patch("/meetings/{id}", { id: m.id }, v, m.version)} />}
        {open && m.status !== "completed" && <Act run={() => post("/meetings/{id}/complete", { id: m.id })} done="Meeting finished">Finish meeting</Act>}
        {open && ["planned", "prepared"].includes(m.status) && <Act kind="quiet" run={() => patch("/meetings/{id}", { id: m.id }, { status: "cancelled" }, m.version)} done="Meeting cancelled" confirm={{ title: "Cancel this meeting?", text: "It stays in the record as cancelled. Stratum does not tell the other people: contact them yourself.", action: "Cancel meeting" }}>Cancel meeting</Act>}
      </div>
      <Tabs name="Meeting stages" value={tab} onChange={(t) => setParams({ tab: t }, { replace: true })} tabs={[["prepare", "Prepare"], ...(chairing || tab === "script" ? [["script", "Script"] as const] : []), ["live", "Live"], ["transcript", "Transcript"], ...(chairing || tab === "record" ? [["record", "Hearing record"] as const] : []), ["minutes", "Minutes and actions"]]} />
      <div className="p-6" role="tabpanel" aria-label={label(tab)}>
        {tab === "prepare" && <Prepare m={m} open={open} />}
        {tab === "script" && <ScriptTab m={m} open={open} />}
        {tab === "record" && <RecordTab m={m} open={open} />}
        {tab === "live" && <Live m={m} open={open} />}
        {tab === "transcript" && <Transcripts m={m} open={open} />}
        {tab === "minutes" && <Minutes m={m} open={open} />}
      </div>
    </Panes>
  );
}
type P = { m: S["MeetingOut"]; open: boolean };

function Prepare({ m, open }: P) {
  const act = useAct();
  const list = m.checklist as { text: string; state: string }[];
  const set = (i: number, state: string) => act(() => patch("/meetings/{id}", { id: m.id }, { checklist: list.map((c, n) => (n === i ? { ...c, state } : c)) }, m.version));
  return (
    <>
      <HearingSetup m={m} open={open} />
      <Section title="Recording and permission" action={open && <FormBtn text="Change" title="Recording and permission" action="Save" done="Saved" initial={m} intro="Tell everyone before you record, and say why. Some meetings should not be recorded at all."
        fields={[{ name: "capture_mode", label: "Capture", required: true, options: [["none", "No recording"], ["recording_only", "Record, then transcribe afterwards"], ["live_transcript", "Record with a live transcript"], ["suggestions", "Live transcript with suggested questions"]] }, { name: "capture_permission", label: "Permission", required: true, options: [["not_requested", "Not asked yet"], ["granted", "Everyone was told and agreed"], ["denied", "Someone refused"]] }, { name: "permission_note", label: "Who agreed, and how", type: "textarea", rows: 3 }]} save={(v) => patch("/meetings/{id}", { id: m.id }, v, m.version)} />}>
        <Facts rows={[["Capture", { none: "No recording", recording_only: "Record, then transcribe afterwards", live_transcript: "Record with a live transcript", suggestions: "Live transcript with suggested questions" }[m.capture_mode]], ["Permission", <Status key="p" value={m.capture_permission === "granted" ? "granted" : m.capture_permission === "denied" ? "denied" : "missing"}>{{ granted: "Everyone was told and agreed", denied: "Someone refused. Do not record", not_requested: "Not asked yet" }[m.capture_permission]}</Status>], ["Detail", m.permission_note]]} />
      </Section>
      <Section title="Checklist" action={open && <FormBtn kind="quiet" text="Add item" title="Add a checklist item" action="Add item" fields={[{ name: "text", label: "Item", required: true }]} save={(v) => patch("/meetings/{id}", { id: m.id }, { checklist: [...list, { text: v.text, state: "open" }] }, m.version)} />}>
        <ul className="rows">{list.map((c, i) => (
          <li key={i} className="flex flex-wrap items-center justify-between gap-3 py-2"><span className={c.state === "not_applicable" ? "text-muted line-through" : ""}>{c.text}</span>
            <select className="input !w-44" aria-label={`Status of: ${c.text}`} disabled={!open} value={c.state} onChange={(e) => void set(i, e.target.value)}><option value="open">To do</option><option value="done">Done</option><option value="not_applicable">Not applicable</option></select></li>
        ))}</ul>
      </Section>
      <Questions m={m} open={open} />
      <Section title="Notes" action={open && <FormBtn text={m.notes ? "Edit notes" : "Write notes"} wide title="Meeting notes" action="Save notes" done="Notes saved" initial={m} fields={[{ name: "notes", type: "textarea", rows: 12 }]} save={(v) => patch("/meetings/{id}", { id: m.id }, v, m.version)} />}>{m.notes ? <p className="max-w-[72ch] whitespace-pre-wrap">{m.notes}</p> : <p className="text-muted">No notes yet.</p>}</Section>
    </>
  );
}

function Questions({ m, open, live, at }: P & { live?: boolean; at?: () => number }) {
  const asked = useAiDone("The local model is preparing questions. Review them in the AI workbench");
  const q = useGet("/questions", { meeting_id: m.id, limit: 200 });
  const allegations = useGet("/allegations", { matter_id: m.matter_id, limit: 100 }, { enabled: !!m.matter_id }).data?.items ?? [];
  const people = useGet("/participants", { matter_id: m.matter_id, limit: 100 }, { enabled: !!m.matter_id }).data?.items ?? [];
  const act = useAct();
  const items = q.data?.items ?? [];
  const fields = [{ name: "text", label: "Question", type: "textarea" as const, rows: 2, required: true }, ...(allegations.length ? [{ name: "allegation_id", label: "About", options: allegations.map((a) => [a.id, `${a.number}. ${a.text.slice(0, 70)}`] as const) }] : []), ...(people.length ? [{ name: "participant_id", label: "For", options: people.map((p) => [p.id, p.name] as const) }] : []), { name: "response", label: "Answer given", type: "textarea" as const, rows: 3 }];
  const swap = (i: number, by: number) => act(async () => { const a = items[i], b = items[i + by]; await patch("/questions/{id}", { id: a.id }, { position: b.position === a.position ? a.position + by : b.position }, a.version); await patch("/questions/{id}", { id: b.id }, { position: a.position }, b.version); });
  return (
    <Section title={live ? "Questions" : "Question outline"} action={open && <><FormBtn kind={live ? "quiet" : undefined} text="Add question" title="Add a question" action="Add question" done="Question added" creating fields={fields.slice(0, -1)} save={(v) => post("/questions", undefined, { ...v, meeting_id: m.id, matter_id: m.matter_id ?? undefined, position: (items.at(-1)?.position ?? 0) + 1 } as never)} />
      {!live && m.matter_id && <Act run={() => post("/meetings/{id}/analyse", { id: m.id }, { task: "meeting_prep", instruction: "" })} done={asked}>Suggest questions</Act>}</>}>
      <Load q={q} empty={<p className="text-muted">No questions yet. Write open questions in the order you plan to ask them.</p>}>{() => (
        <ol className="rows">{items.map((x, i) => (
          <li key={x.id} className="flex items-start gap-3 py-2.5">
            <input type="checkbox" className="mt-1 h-4 w-4 accent-[var(--action)]" aria-label={`Covered: ${x.text}`} disabled={!open} checked={x.covered} onChange={(e) => void act(() => patch("/questions/{id}", { id: x.id }, { covered: e.target.checked, covered_at_ms: e.target.checked && at ? at() : null }, x.version))} />
            <div className="min-w-0 flex-1"><p className={x.covered ? "text-muted" : ""}>{x.text}{x.suggested && <span className="text-warn"> (AI suggestion)</span>}</p>{x.response && <p className="text-muted">Answer: {x.response}</p>}{x.covered_at_ms !== null && x.covered_at_ms !== undefined && <span className="font-mono text-xs text-muted">Asked at {clock(x.covered_at_ms)}</span>}</div>
            {open && <span className="flex">{!live && <><Btn kind="icon" aria-label="Move up" disabled={i === 0} onClick={() => swap(i, -1)}>↑</Btn><Btn kind="icon" aria-label="Move down" disabled={i === items.length - 1} onClick={() => swap(i, 1)}>↓</Btn></>}<FormBtn archive={["/questions", x.id, x.version]} kind="quiet" text="Edit" title="Edit question" action="Save question" initial={x} fields={fields} save={(v) => patch("/questions/{id}", { id: x.id }, v, x.version)} /></span>}
          </li>
        ))}</ol>
      )}</Load>
    </Section>
  );
}

// --- Live ---------------------------------------------------------------------------------------------------------
export function useCapture() {
  const [s, set] = useState<CaptureStatus | null>(null);
  useEffect(() => {
    if (!desktop.available) return;
    void desktop.call<CaptureStatus>("capture_status").then(set, () => {});
    let off = () => {};
    void desktop.on<CaptureStatus>("capture", set).then((f) => (off = f));
    return () => off();
  }, []);
  return s;
}

function Live({ m, open }: P) {
  const capture = useCapture();
  const mine = capture?.meeting_id === m.id && capture.state !== "idle" ? capture : null;
  const [started, setStarted] = useState<number | null>(() => Number(sessionStorage.getItem(`timer.${m.id}`)) || null);
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick((n) => n + 1), 1000); return () => clearInterval(t); }, []);
  const at = () => (mine ? mine.elapsed_ms : started ? Date.now() - started : 0);
  return (
    <>
      <div className="mb-6 flex flex-wrap items-center gap-4">
        <time className="font-mono text-3xl" aria-label="Time since the start">{clock(at())}</time>
        {!mine && (started ? <Btn onClick={() => { sessionStorage.removeItem(`timer.${m.id}`); setStarted(null); }}>Reset timer</Btn> : <Btn disabled={!open} onClick={() => { const now = Date.now(); sessionStorage.setItem(`timer.${m.id}`, String(now)); setStarted(now); }}>Start timer</Btn>)}
        <AddBookmark m={m} open={open} at={at} />
        <OpenPanel id={m.id} />
      </div>
      {desktop.available ? <Recorder m={m} open={open} status={capture} /> : <div className="mb-6"><Note>Recording both sides of a call needs the Stratum Windows app. In a browser you can keep time, add bookmarks, tick off questions, and import a recording afterwards.</Note></div>}
      <div className="grid gap-x-10 xl:grid-cols-2"><Questions m={m} open={open} live at={at} /><div><LiveTranscript m={m} /><Bookmarks m={m} open={open} /></div></div>
    </>
  );
}

function AddBookmark({ m, open, at }: P & { at: () => number }) {
  const [text, set] = useState("");
  const act = useAct();
  const add = async () => { if (await act(() => post("/meetings/{id}/bookmarks", { id: m.id }, { at_ms: at(), label: text.trim() || "Bookmark" }), "Bookmark added")) set(""); };
  return <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); void add(); }}><input className="input !w-56" aria-label="Bookmark name" placeholder="Bookmark this moment" value={text} disabled={!open} onChange={(e) => set(e.target.value)} /><Btn type="submit" disabled={!open}><Bookmark size={15} aria-hidden />Add bookmark</Btn></form>;
}
function Bookmarks({ m, open, seek }: P & { seek?: (ms: number) => void }) {
  const q = useGet("/meetings/{id}/bookmarks", { id: m.id });
  return <Section title="Bookmarks"><Load q={q} empty={<p className="text-muted">No bookmarks yet.</p>}>{(rows) => <ul className="rows">{rows.map((b) => <li key={b.id} className="flex items-center gap-3 py-1.5">{seek ? <button className="font-mono text-accent hover:underline" onClick={() => seek(b.at_ms)}>{clock(b.at_ms)}</button> : <span className="font-mono text-muted">{clock(b.at_ms)}</span>}<span className="flex-1">{b.label}</span>{open && <Act kind="quiet" aria-label={`Remove bookmark ${b.label}`} run={() => del("/meetings/{id}/bookmarks/{bookmark_id}", { id: m.id, bookmark_id: b.id })}>Remove</Act>}</li>)}</ul>}</Load></Section>;
}
function LiveTranscript({ m }: { m: S["MeetingOut"] }) {
  const wants = m.capture_mode === "live_transcript" || m.capture_mode === "suggestions";
  const q = useGet("/meetings/{id}/live", { id: m.id }, { poll: wants && m.status === "in_progress" ? 3000 : false });
  return (
    <Section title="Live transcript"><Load q={q}>{(l) => (
      <>
        {!l.available ? <p className="text-muted">{wants ? `Not available now: ${l.reason}. The recording is transcribed after the meeting instead.` : "Turned off for this meeting. Change it under Prepare."}</p> : <p className="mb-2 text-muted">Unchecked text, about {Math.round(l.delay_s)} seconds behind{l.not_transcribed > 0 && `. ${l.not_transcribed} parts could not be read live`}.</p>}
        <ol className="max-h-96 space-y-2 overflow-y-auto" aria-live="off">{l.segments.map((s, i) => <li key={i}><span className="font-mono text-xs text-muted">{clock(Number(s.start_ms))} {label(String(s.speaker ?? s.track ?? ""))}</span><p>{String(s.text)}</p></li>)}</ol>
      </>
    )}</Load></Section>
  );
}

function Recorder({ m, open, status }: P & { status: CaptureStatus | null }) {
  const [devices, setDevices] = useState<Device[]>([]);
  const [mic, setMic] = useState("");
  const [loop, setLoop] = useState("");
  const [told, setTold] = useState(false);
  const [levels, setLevels] = useState<{ microphone: number; loopback: number } | null>(null);
  const [spools, setSpools] = useState<Spool[]>([]);
  const act = useAct();
  const refresh = () => void desktop.call<Spool[]>("spools").then(setSpools, () => {});
  useEffect(() => {
    void desktop.call<Device[]>("list_devices").then((d) => { setDevices(d); setMic(d.find((x) => x.kind === "microphone" && x.is_default)?.id ?? ""); setLoop(d.find((x) => x.kind === "loopback" && x.is_default)?.id ?? ""); }, () => {});
  }, []);
  useEffect(refresh, [status?.state]);
  const run = (command: string, args?: Record<string, unknown>, done?: string) => () => act(() => desktop.call(command, args), done).then(refresh);
  const active = status && status.state !== "idle" && status.state !== "failed";
  const pick = (kind: Device["kind"], v: string, set: (v: string) => void, text: string) => <Field def={{ name: kind, label: text, options: devices.filter((d) => d.kind === kind).map((d) => [d.id, d.name] as const) }} value={v} onChange={(x) => set(x as string)} />;
  return (
    <Section title="Recording" className="panel p-5">
      {status?.message && <div className="mb-4"><Note bad={status.state === "failed"}>{status.message}</Note></div>}
      {active ? (
        <div className="flex flex-col gap-4">
          <p role="status" className="flex items-center gap-2 text-lg"><Mic size={18} className={status.state === "recording" ? "text-bad" : "text-muted"} aria-hidden /><strong>{{ recording: "Recording", paused: "Paused. Nothing is being recorded", finishing: "Closing the recording", uploading: "Uploading" }[status.state as string]}</strong><span className="font-mono">{clock(status.elapsed_ms)}</span></p>
          <Levels levels={status.levels} />
          <p className="text-muted">{bytes(status.pending_bytes)} encrypted on this computer, waiting to upload. {bytes(status.free_disk_bytes)} free{status.low_disk && ". Disk space is low: free some space soon"}.</p>
          <div className="flex gap-2">{status.state === "recording" && <Btn onClick={run("capture_pause")}><Pause size={15} aria-hidden />Pause</Btn>}{status.state === "paused" && <Btn onClick={run("capture_resume")}><Play size={15} aria-hidden />Resume</Btn>}{["recording", "paused"].includes(status.state) && <Btn kind="primary" onClick={run("capture_stop", undefined, "Recording stopped. It is uploading")}><Square size={15} aria-hidden />Stop recording</Btn>}</div>
        </div>
      ) : (
        <div className="flex flex-col gap-4">
          <div className="grid gap-4 md:grid-cols-2">{pick("microphone", mic, setMic, "Your microphone")}{pick("loopback", loop, setLoop, "Call audio (what you hear)")}</div>
          {levels && <Levels levels={levels} />}
          <label className="flex items-start gap-2"><input type="checkbox" className="mt-1 accent-[var(--action)]" checked={told} onChange={(e) => setTold(e.target.checked)} />I have just told everyone present that I am recording, and nobody objected.</label>
          <div className="flex flex-wrap gap-2"><Btn disabled={!mic && !loop} onClick={() => desktop.call<typeof levels>("test_audio", { microphone: mic || null, loopback: loop || null }).then(setLevels)}>Test sound for three seconds</Btn>
            <Btn kind="primary" disabled={!open || !told || (!mic && !loop) || m.capture_permission !== "granted" || m.capture_mode === "none"} onClick={run("capture_start", { meetingId: m.id, microphone: mic || null, loopback: loop || null, consent: told }, "Recording started")}><Mic size={15} aria-hidden />Start recording</Btn></div>
          {(m.capture_permission !== "granted" || m.capture_mode === "none") && <p className="text-warn">Choose a capture mode and record permission under Prepare first.</p>}
        </div>
      )}
      {spools.length > 0 && !active && <div className="mt-5"><h3 className="mb-1">Unfinished recordings on this computer</h3><ul className="rows">{spools.map((s) => <li key={s.upload_key} className="flex flex-wrap items-center justify-between gap-2 py-2"><span>{label(s.track)}, {dateTime(s.started_at)}, {bytes(s.bytes)}{!s.complete && " (stopped unexpectedly)"}</span><span className="flex gap-2"><Btn onClick={run("spool_resume", { uploadKey: s.upload_key }, "Uploading")}>Finish upload</Btn><Act kind="danger" run={() => desktop.call("spool_discard", { uploadKey: s.upload_key }).then(refresh)} done="Recording deleted from this computer" confirm={{ title: "Delete this recording?", text: "It has not reached Stratum. Deleting it here loses it for good.", action: "Delete recording" }}>Delete</Act></span></li>)}</ul></div>}
    </Section>
  );
}
const Levels = ({ levels }: { levels: { microphone: number; loopback: number } }) => <div className="grid max-w-md gap-2">{(["microphone", "loopback"] as const).map((k) => <label key={k} className="grid grid-cols-[110px_1fr_70px] items-center gap-3">{k === "microphone" ? "Microphone" : "Call audio"}<meter min={0} max={1} value={levels[k]} className="h-3 w-full" /><span className="text-muted">{levels[k] < 0.01 ? "Silent" : "Sound"}</span></label>)}</div>;

/** The small always-on-top window of the Windows app. */
export function PrivatePanel() {
  const [params] = useSearchParams();
  const id = params.get("meeting") ?? "";
  const { canWrite } = useSession();
  const q = useGet("/meetings/{id}", { id }, { enabled: !!id });
  const hearing = useHearing(id);
  const capture = useCapture();
  const [t0] = useState(() => Number(sessionStorage.getItem(`timer.${id}`)) || Date.now());
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick((n) => n + 1), 1000); return () => clearInterval(t); }, []);
  const at = () => (capture?.meeting_id === id ? capture.elapsed_ms : Date.now() - t0);
  const recording = capture && ["recording", "paused"].includes(capture.state) && <p role="status" className={capture.state === "recording" ? "text-bad" : "text-warn"}>{label(capture.state)}</p>;
  if (q.data && hearing.data && hearing.data.state !== "not_set_up") {
    const m = q.data;
    return <HearingPanel m={m} h={hearing.data} open={canWrite} time={recording && <span className="flex items-center gap-1.5">{recording}<span className="tabular-nums text-muted">{clock(at())}</span></span>} more={<><AddBookmark m={m} open={canWrite} at={at} /><div className="mt-5"><Questions m={m} open={canWrite} live at={at} /><LiveTranscript m={m} /><Bookmarks m={m} open={canWrite} /></div></>} />;
  }
  return (
    <main className="h-full overflow-y-auto p-4">
      <Load q={q} empty={<Empty>Open this panel from a meeting.</Empty>}>{(m) => (
        <>
          <div className="mb-2 flex items-center justify-between gap-3"><h1 className="truncate !text-base">{m.title}</h1><time className="font-mono text-lg">{clock(at())}</time></div>
          {recording}
          <p className="mb-4 text-[13px] text-muted">Windows is asked to hide this panel from screen sharing. That is not guaranteed: check with a test share first.</p>
          <AddBookmark m={m} open={canWrite} at={at} />
          <div className="mt-5"><Questions m={m} open={canWrite} live at={at} /><LiveTranscript m={m} /></div>
        </>
      )}</Load>
    </main>
  );
}

// --- Transcript ---------------------------------------------------------------------------------------------------
function Transcripts({ m, open }: P) {
  const list = useGet("/meetings/{id}/transcripts", { id: m.id });
  const recs = useGet("/meetings/{id}/recordings", { id: m.id }).data ?? [];
  const [chosen, choose] = useState("");
  const [part, setPart] = useState<number | null>(null);
  const act = useAct();
  const picker = useRef<HTMLInputElement>(null);
  const textPicker = useRef<HTMLInputElement>(null);
  const importAudio = (file?: File) => file && act(async () => { setPart(0); try { await importRecording(m.id, file, CHUNK, setPart); } finally { setPart(null); } }, "Recording stored. Transcription is queued");
  const id = chosen || list.data?.[0]?.id;
  return (
    <>
      {["provider_denied", "provider_missing", "awaiting_provider"].includes(m.transcript_state) && <div className="mb-5"><Note>{{ provider_denied: "Microsoft refused access to the Teams transcript. Ask the organiser for the file, or import your own recording.", provider_missing: "Teams has no transcript for this meeting. Import a transcript file or a recording.", awaiting_provider: "Stratum is waiting for Teams to finish the transcript." }[m.transcript_state as string]}</Note></div>}
      {open && <div className="mb-6 flex flex-wrap items-center gap-2">
        <input ref={textPicker} type="file" hidden accept=".vtt,.srt,.docx,.txt" aria-label="Transcript file" onChange={(e) => { const f = e.target.files?.[0]; if (f) void act(() => upload("/meetings/{id}/import-transcript", { id: m.id }, f, f.name), "Transcript imported"); e.target.value = ""; }} />
        <input ref={picker} type="file" hidden accept="audio/*,video/mp4,video/webm,.m4a,.flac" aria-label="Recording file" onChange={(e) => { void importAudio(e.target.files?.[0]); e.target.value = ""; }} />
        <Btn onClick={() => textPicker.current?.click()}>Import transcript</Btn><Btn onClick={() => picker.current?.click()} disabled={part !== null}>Import recording</Btn>
        {part !== null && <label className="flex items-center gap-2">Uploading<progress value={part} max={1} />{Math.round(part * 100)}%</label>}
      </div>}
      {recs.length > 0 && <Section title="Recordings"><ul className="rows">{recs.map((r) => <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-2"><span>{r.filename}<span className="text-muted">, {label(r.track)}{r.duration_ms && `, ${clock(r.duration_ms)}`}{r.sample_rate && `, ${(r.sample_rate / 1000).toFixed(1)} kHz`}</span></span><span className="flex items-center gap-3"><Status value={r.status} />{open && r.status === "verified" && <Act run={() => post("/recordings/{id}/transcribe", { id: r.id })} done="Transcription queued">Transcribe again</Act>}</span></li>)}</ul></Section>}
      <Load q={list} empty={<Empty>No transcript yet. Import a file from Teams or another service, or import a recording to transcribe on this server.</Empty>}>{(versions) => (
        <Section title="Transcript" action={<select className="input !w-auto" aria-label="Transcript version" value={id} onChange={(e) => choose(e.target.value)}>{versions.map((v) => <option key={v.id} value={v.id}>Version {v.number}: {{ model: "transcribed here", live: "live", import: "imported", microsoft: "from Teams", correction: "corrected" }[v.origin]}</option>)}</select>}>
          {id && <Editor key={id} id={id} m={m} open={open} recs={recs} saved={() => choose("")} newest={id === versions[0].id} />}
        </Section>
      )}</Load>
      <Speakers m={m} open={open} />
    </>
  );
}
const CHUNK = 4 * 1024 * 1024;

export function useMedia(versionId?: string | null) {
  const [src, set] = useState<string>();
  useEffect(() => {
    if (!versionId) return set(undefined);
    if (!desktop.available) return set(urlFor("/source-versions/{id}/content", { id: versionId }));
    let url = "";
    let gone = false;
    void raw("GET", "/source-versions/{id}/content", { params: { id: versionId }, headers: { Accept: "*/*" } }).then((r) => r.blob()).then((b) => { if (!gone) { url = URL.createObjectURL(b); set(url); } }).catch(() => {});
    return () => { gone = true; if (url) URL.revokeObjectURL(url); };
  }, [versionId]);
  return src;
}

function Editor({ id, m, open, recs, saved, newest }: P & { id: string; recs: S["RecordingOut"][]; saved: () => void; newest: boolean }) {
  const q = useGet("/transcripts/{id}", { id });
  const speakers = useGet("/meetings/{id}/speakers", { id: m.id }).data ?? [];
  const audio = useRef<HTMLAudioElement>(null);
  const [now, setNow] = useState(-1);
  const [edits, setEdits] = useState<Record<number, { text?: string; speaker_id?: string | null; flag?: string | null }>>({});
  const [editing, edit] = useState(false);
  const [params] = useSearchParams();
  const t = q.data;
  const rec = recs.find((r) => r.id === t?.recording_id) ?? recs.find((r) => r.normalised_version_id || r.source_version_id);
  const src = useMedia(rec?.normalised_version_id ?? rec?.source_version_id);
  const current = useMemo(() => t?.segments.find((s) => now >= s.start_ms && now < s.end_ms)?.ordinal, [t, now]);
  const seek = (ms: number) => { if (audio.current) { audio.current.currentTime = ms / 1000; void audio.current.play().catch(() => {}); } };
  const wanted = Number(params.get("at") ?? -1);
  const change = (n: number, v: object) => setEdits((e) => ({ ...e, [n]: { ...e[n], ...v } }));
  const dirty = Object.keys(edits).length;
  return (
    <Load q={q}>{(x) => (
      <>
        <p className="mb-3 text-muted">{x.is_verbatim ? "Word for word, subject to checking." : "A paraphrase, not a word-for-word record."}{x.model && ` Transcribed by ${x.model}. Names, numbers and overlapping speech are often wrong.`}{x.note && ` ${x.note}`} <Act kind="quiet" className="!min-h-0 !p-0" run={() => import("@/lib/api").then((a) => a.download("/source-versions/{id}/content", { id: x.evidence_version_id, download: true }))} disabled={!x.evidence_version_id}>Download text</Act></p>
        {src && (
          // eslint-disable-next-line jsx-a11y/media-has-caption -- the transcript beside the player is the caption
          <audio ref={audio} src={src} controls preload="metadata" className="sticky top-2 z-10 mb-4 w-full max-w-2xl" onTimeUpdate={(e) => setNow(e.currentTarget.currentTime * 1000)} aria-label="Meeting recording" />
        )}
        {open && newest && <div className="mb-3 flex flex-wrap gap-2">{editing ? <>
          <FormBtn kind="primary" disabled={!dirty} text={`Save ${dirty || ""} corrected ${dirty === 1 ? "line" : "lines"}`} title="Save as a new version" action="Save corrections" done="Saved as a new version. The earlier one is kept" fields={[{ name: "note", label: "What was corrected, and how you checked it", type: "textarea", rows: 2, required: true }]} save={async (v) => { await post("/transcripts/{id}/correct", { id }, { note: v.note, segments: Object.entries(edits).map(([ordinal, e]) => ({ ordinal: Number(ordinal), ...e })) } as never); edit(false); setEdits({}); saved(); }} />
          <Btn onClick={() => { edit(false); setEdits({}); }}>Discard corrections</Btn></> : <Btn onClick={() => edit(true)}>Correct transcript</Btn>}</div>}
        <ol>{x.segments.map((s) => {
          const e = edits[s.ordinal] ?? {};
          const on = s.ordinal === current || (wanted >= s.start_ms && wanted < s.end_ms);
          const flag = e.flag === undefined ? s.flag : e.flag;
          return (
            <li key={s.ordinal} ref={(el) => { if (el && now < 0 && wanted >= s.start_ms && wanted < s.end_ms) el.scrollIntoView?.({ block: "center" }); }} aria-current={on ? "true" : undefined} className={`grid grid-cols-[64px_minmax(0,1fr)] gap-3 border-l-[3px] py-2 pl-3 ${on ? "border-accent bg-[var(--select)]" : "border-transparent"}`}>
              {src ? <button className="self-start font-mono text-[13px] text-accent hover:underline" aria-label={`Play from ${clock(s.start_ms)}`} onClick={() => seek(s.start_ms)}>{clock(s.start_ms)}</button> : <span className="font-mono text-[13px] text-muted">{clock(s.start_ms)}</span>}
              {editing ? (
                <div className="grid gap-2 md:grid-cols-[180px_minmax(0,1fr)_140px]">
                  <select className="input" aria-label="Speaker" value={(e.speaker_id === undefined ? s.speaker_id : e.speaker_id) ?? ""} onChange={(ev) => change(s.ordinal, { speaker_id: ev.target.value || null })}><option value="">Unknown speaker</option>{speakers.map((p) => <option key={p.id} value={p.id}>{p.display_name ?? p.label}</option>)}</select>
                  <textarea className="input" aria-label={`Words at ${clock(s.start_ms)}`} rows={2} value={e.text ?? s.text} onChange={(ev) => change(s.ordinal, { text: ev.target.value })} />
                  <select className="input" aria-label="Flag" value={flag ?? ""} onChange={(ev) => change(s.ordinal, { flag: ev.target.value || null })}><option value="">Clear</option><option value="inaudible">Inaudible</option><option value="uncertain">Uncertain</option><option value="overlap">Overlap</option></select>
                </div>
              ) : <div><strong>{s.speaker}</strong>{flag && <span className="ml-3 text-warn">{label(flag)}</span>}{!flag && s.confidence !== null && s.confidence < 0.5 && <span className="ml-3 text-warn">Low confidence</span>}<p className="max-w-[72ch]">{s.text}</p></div>}
            </li>
          );
        })}</ol>
        <div className="mt-8"><Bookmarks m={m} open={open} seek={src ? seek : undefined} /></div>
      </>
    )}</Load>
  );
}

function Speakers({ m, open }: P) {
  const q = useGet("/meetings/{id}/speakers", { id: m.id });
  const people = useGet("/participants", { matter_id: m.matter_id, limit: 100 }, { enabled: !!m.matter_id }).data?.items ?? [];
  return (
    <Section title="Speakers" action={open && <FormBtn text="Add speaker" title="Add a speaker" action="Add speaker" fields={[{ name: "label", label: "Label", required: true }]} save={(v) => post("/meetings/{id}/speakers", { id: m.id }, { label: v.label })} />}>
      <Load q={q} empty={<p className="text-muted">No speakers yet.</p>}>{(rows) => <ul className="rows">{rows.map((s) => <li key={s.id} className="flex flex-wrap items-center justify-between gap-2 py-2"><span>{s.display_name ?? s.label}{s.display_name && s.display_name !== s.label && <span className="text-muted"> (heard as {s.label})</span>}</span><span className="flex items-center gap-3"><Status value={s.confirmed ? "confirmed" : "pending"}>{s.confirmed ? "Confirmed" : "Not confirmed"}</Status>{open && <FormBtn text="Name" aria-label={`Name ${s.label}`} title={`Who is ${s.label}?`} action="Save speaker" done="Speaker saved" initial={s} fields={[{ name: "display_name", label: "Name", required: true }, ...(people.length ? [{ name: "participant_id", label: "Person in this matter", options: people.map((p) => [p.id, p.name] as const) }] : []), { name: "confirmed", label: "I recognise the voice or checked with the speaker", type: "check" as const }]} save={(v) => patch("/speakers/{id}", { id: s.id }, v as never)} />}</span></li>)}</ul>}</Load>
    </Section>
  );
}

function Minutes({ m, open }: P) {
  const reading = useAiDone("The local model is reading the transcript. Review the results in the AI workbench");
  const drafting = useAiDone("The local model is drafting minutes. Review them in the AI workbench");
  const jobs = useGet("/ai/jobs", { client_id: m.client_id, matter_id: m.matter_id, limit: 50 }).data?.items.filter((j) => j.target.id === m.id) ?? [];
  const drafts = useGet("/drafts", { client_id: m.client_id, limit: 100 }).data?.items.filter((d) => d.subject === `Minutes: ${m.title}`) ?? [];
  const analyse = (task: "minutes" | "meeting_extract") => () => post("/meetings/{id}/analyse", { id: m.id }, { task, instruction: "" });
  return (
    <>
      <Section title="Minutes" action={open && <><FormBtn wide text={m.minutes ? "Edit minutes" : "Write minutes"} title="Minutes" action="Save minutes" done="Minutes saved" initial={m} fields={[{ name: "minutes", type: "textarea", rows: 18 }]} save={(v) => patch("/meetings/{id}", { id: m.id }, v, m.version)} /><Act run={analyse("minutes")} done={drafting}>Draft from transcript</Act></>}>
        {m.minutes ? <div className="prose max-w-[72ch] whitespace-pre-wrap">{m.minutes}</div> : <Empty>No minutes yet. Write them, or draft them from the transcript and check every line.</Empty>}
        {open && m.minutes && !drafts.length && <div className="mt-4"><NewDraft text="Email minutes" scope={{ client_id: m.client_id!, matter_id: m.matter_id }} initial={{ subject: `Minutes: ${m.title}`, body: m.minutes }} /></div>}
        <div className="mt-4 flex flex-col gap-4">{drafts.map((d) => <DraftCard key={d.id} draft={d} />)}</div>
      </Section>
      <Section title="Statements, actions and contradictions" action={open && <Act run={analyse("meeting_extract")} done={reading}>Find in transcript</Act>}>
        {jobs.length ? <ul className="rows">{jobs.map((j) => <li key={j.id} className="flex flex-wrap items-center justify-between gap-2 py-2"><Link to={`/ai/${j.id}`}>{label(j.task)}, {dateTime(j.created_at)}</Link><Status value={j.status} /></li>)}</ul> : <p className="text-muted">Nothing has been extracted. Suggested actions become tasks only when you tick them.</p>}
      </Section>
    </>
  );
}

type Pack = { matter?: { reference: string; title: string }; allegations?: { id: string; number: number; text: string; supports: number; contradicts: number }[]; evidence?: { id: string; allegation_id: string; relation: string; quote: string; source_version_id: string; locator: Locator }[]; gaps?: { text: string }[]; policies?: { title: string; version: number; source_version_id: string }[]; terms?: Record<string, string> | null;
  scope?: "matter" | "client"; meetings?: { id: string; title: string; starts_at: string; status: string; has_minutes: boolean; has_transcript: boolean }[]; tasks?: { id: string; title: string; state: string; due_at?: string | null; waiting_for?: string | null }[];
  commitments?: { id: string; text: string; direction: string; due_at: string | null }[]; emails?: { id: string; subject: string; last_message_at: string }[]; documents?: { id: string; title: string; status: string }[]; files?: { id: string; title: string; source_version_id: string }[] };
const Part = ({ title, children }: { title: string; children: ReactNode[] | undefined }) => (children?.length ? <Section title={<span className="text-sm">{title}</span>}><ul className="rows">{children.map((x, i) => <li key={i} className="break-words py-1.5">{x}</li>)}</ul></Section> : null);
function PackPane({ m, open }: P) {
  const q = useGet("/meetings/{id}/pack", { id: m.id });
  const [shown, show] = useState("");
  return (
    <div className="px-4 pb-6 pt-2">
      {open && <Act run={() => post("/meetings/{id}/prepare", { id: m.id })} done="Pack prepared">{q.data ? "Update pack" : "Prepare pack"}</Act>}
      <Load q={q} empty={<p className="mt-3 text-muted">No pack yet. Preparing one gathers what is already on file: allegations, evidence and gaps, open actions, earlier meetings, correspondence, documents and policies.</p>}>{(pack) => {
        const c = pack.content as Pack;
        return (
          <>
            <p className="mb-4 mt-2 text-muted">Prepared {dateTime(pack.created_at)}.{c.scope === "matter" && " Everything except the client policies is from this matter."}{c.scope === "client" && " This meeting has no matter, so only what the client has outside its matters is here."}</p>
            {c.allegations?.map((a) => (
              <Section key={a.id} title={<span className="text-sm">Allegation {a.number}</span>}>
                <p className="mb-2">{a.text}</p>
                <ul className="rows">{c.evidence?.filter((e) => e.allegation_id === a.id).map((e) => <li key={e.id} className="py-2"><button className="text-left hover:underline" aria-expanded={shown === e.id} onClick={() => show(shown === e.id ? "" : e.id)}><span className={e.relation === "contradicts" ? "text-warn" : "text-muted"}>{label(e.relation)}: </span>“{e.quote}”</button>{shown === e.id && <div className="mt-2 rounded border border-line p-3"><SourcePreview versionId={e.source_version_id} quote={e.quote} locator={e.locator} /></div>}</li>)}</ul>
              </Section>
            ))}
            {!!c.gaps?.length && <Section title={<span className="text-sm">Gaps to explore</span>}><ul className="space-y-1">{c.gaps.map((g, i) => <li key={i}><Status value="missing"><span className="whitespace-normal">{g.text}</span></Status></li>)}</ul></Section>}
            <Part title="Open actions">{c.scope && [
              ...(c.tasks ?? []).map((t) => <span key={t.id}>{t.title}<span className="block text-muted">{[t.state === "waiting" ? `Waiting${t.waiting_for ? ` for ${t.waiting_for}` : ""}` : "To do", t.due_at && `due ${date(t.due_at)}`].filter(Boolean).join(", ")}</span></span>),
              ...(c.commitments ?? []).map((x) => <span key={x.id}>{x.text}<span className="block text-muted">{[x.direction === "ours" ? "We promised" : "They promised", x.due_at && `due ${date(x.due_at)}`].filter(Boolean).join(", ")}</span></span>)]}</Part>
            <Part title="Earlier meetings">{c.meetings?.map((x) => <span key={x.id}><Link to={`/meetings/${x.id}${x.has_minutes ? "?tab=minutes" : x.has_transcript ? "?tab=transcript" : ""}`}>{x.title}</Link><span className="block text-muted">{date(x.starts_at)}{x.has_minutes ? ", minutes" : x.has_transcript ? ", transcript" : ""}</span></span>)}</Part>
            <Part title="Recent correspondence">{c.emails?.map((x) => <span key={x.id}><Link to={`/intake/${x.id}`}>{x.subject || "(no subject)"}</Link><span className="block text-muted">{date(x.last_message_at)}</span></span>)}</Part>
            <Part title="Documents">{c.scope && [...(c.documents ?? []).map((x) => <span key={x.id} className="flex flex-wrap justify-between gap-2"><Link to={`/documents/${x.id}`}>{x.title}</Link><Status value={x.status} /></span>), ...(c.files ?? []).map((x) => <Link key={x.id} to={`/sources/${x.id}`}>{x.title}</Link>)]}</Part>
            {!!c.policies?.length && <Section title={<span className="text-sm">Policies in force</span>}><ul className="rows">{c.policies.map((p) => <li key={p.source_version_id} className="py-1.5"><button className="text-accent hover:underline" aria-expanded={shown === p.source_version_id} onClick={() => show(shown === p.source_version_id ? "" : p.source_version_id)}>{p.title}, version {p.version}</button>{shown === p.source_version_id && <div className="mt-2"><SourcePreview versionId={p.source_version_id} /></div>}</li>)}</ul></Section>}
          </>
        );
      }}</Load>
    </div>
  );
}
