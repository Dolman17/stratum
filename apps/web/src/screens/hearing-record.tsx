import { useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { patch, post, put, type S } from "@/lib/api";
import { useAct, useGet } from "@/lib/data";
import { clock, dateTime, label, plural } from "@/lib/format";
import { Field, FormBtn } from "@/ui/form";
import { Act, Btn, Dialog, Empty, Load, Note, Section, Status } from "@/ui/kit";
import { ScriptBlocks, type Block } from "./hearing";

export type HearingRecord = S["RecordOut"];
type Seg = S["RecordSegment"];
type Question = S["RecordQuestion"];
type Entry = S["RecordEntry"];
type Of = { m: S["MeetingOut"]; open: boolean };
const ANSWERED = [["asked", "Asked"], ["partially_addressed", "Partly addressed"], ["volunteered", "Said without being asked"], ["unclear", "Unclear"], ["no_match", "No match found"]] as const;
const TONES: Record<Question["status"], string> = { asked: "done", partially_addressed: "pending", volunteered: "found", unclear: "uncertain", no_match: "none" };
export const Answered = ({ q }: { q: Question }) => <Status value={TONES[q.status]}>{ANSWERED.find(([k]) => k === q.status)![1]}{q.basis === "model" && ", found by the local model"}{q.basis === "you" && ", checked by you"}</Status>;
const MOMENTS = ["objection", "interruption", "concession", "disputed", "commitment", "mitigation", "procedure"] as const;
const byRef = (segs: Seg[]) => new Map(segs.map((s) => [s.ref, s]));

/** The words as they were spoken. Each line shows its speaker, its time when there is one, and its number in the transcript. */
export function Lines({ refs, segs, onLine }: { refs: string[]; segs: Map<string, Seg>; onLine?: (s: Seg) => void }) {
  return <ul className="said">{refs.map((r) => {
    const s = segs.get(r);
    return s && <li key={r}><p className="text-[13px] text-muted">{s.start_ms !== null && s.start_ms !== undefined && <span className="font-mono">{clock(s.start_ms)} </span>}<span className={s.speaker_id ? "" : "text-warn"}>{s.speaker}</span>{s.flag && <span className="text-warn"> ({label(s.flag).toLowerCase()})</span>} {onLine ? <button className="font-mono text-accent hover:underline" aria-label={`Check line ${s.ref} in the transcript`} onClick={() => onLine(s)}>{s.ref}</button> : <span className="font-mono">{s.ref}</span>}</p><p className="whitespace-pre-wrap">{s.text}</p></li>;
  })}</ul>;
}

export type RecordViewName = "questions" | "order" | "transcript";
/** The hearing beneath its script, in the order it happened, or word for word. */
export function RecordViews({ m, r, view, onChoose, include, cite, shown, open }: Of & { r: HearingRecord; view: RecordViewName; include?: Set<string>; onChoose?: (id: string, on: boolean) => void; cite?: (id: string) => void; shown?: string | null }) {
  const segs = useMemo(() => byRef(r.segments ?? []), [r]);
  const script = useGet("/meetings/{id}/script", { id: m.id, version_id: r.script_id ?? undefined }, { enabled: !!r.script_id }).data;
  const [line, setLine] = useState<Seg | null>(null);
  const questions = new Map((r.questions ?? []).map((q) => [q.id, q]));
  const timeline = r.timeline ?? [], gaps = r.gaps ?? [];
  const tick = (id: string, name: string) => onChoose && <label className="mt-1 flex items-center gap-2"><input type="checkbox" className="accent-[var(--action)]" checked={include?.has(id) ?? false} onChange={(e) => onChoose(id, e.target.checked)} aria-label={`Use for the outcome: ${name}`} />Use for the outcome</label>;
  const answer = (b: Block) => {
    const q = questions.get(b.id);
    if (!q) return null;
    const held = new Set([...q.asked, ...q.answer]);
    const more = timeline.filter((e) => e.block_id === q.id && [...e.question, ...e.answer].some((x) => !held.has(x)));
    return (
      <div className="heard" aria-label={`What was heard about: ${q.text}`} role="group">
        <div className="flex flex-wrap items-center justify-between gap-2"><Answered q={q} />{open && <EditQuestion m={m} r={r} q={q} />}</div>
        {q.reason && <p className="text-[13px] text-muted">{q.reason}</p>}
        {q.asked.length > 0 && <><p className="script-kind mt-2">As it was put</p><Lines refs={q.asked} segs={segs} onLine={setLine} /></>}
        {q.answer.length > 0 && <><p className="script-kind mt-2">Answer</p><Lines refs={q.answer} segs={segs} onLine={setLine} /></>}
        {more.map((e) => <div key={e.id}><p className="script-kind mt-2">{e.kind === "follow_up" ? "Follow-up" : "Also about this"}</p><Lines refs={[...e.question, ...e.answer]} segs={segs} onLine={setLine} /></div>)}
        {q.note && <p className="mt-1"><span className="script-kind">Your note</span> {q.note}</p>}
        {tick(q.id, q.text)}
      </div>
    );
  };
  const loose = timeline.filter((e) => !e.block_id);
  return (
    <>
      {view === "questions" && <>
        {script?.sections.map((x) => <section key={x.id} className="mb-7"><h3 className="mb-1 !text-base">{x.title}</h3><ScriptBlocks blocks={x.blocks} map={script.citations} open={cite ?? (() => {})} shown={shown} after={answer} /></section>)}
        {!r.script_id && <p className="mb-4 text-muted">There was no script for this hearing, so the record follows the order of the transcript.</p>}
        {loose.length > 0 && <section className="mb-7"><h3 className="mb-1 !text-base">Also said</h3><p className="mb-2 text-muted">Everything that belongs to no planned question, in the order it was said.</p>{loose.map((e) => <Exchange key={e.id} m={m} r={r} e={e} open={open} segs={segs} onLine={setLine} questions={r.questions ?? []} extra={tick(e.id, `what was said at ${e.id.slice(2)}`)} />)}</section>}
      </>}
      {view === "order" && <ol>{gaps.filter((g) => !g.after).map((g, i) => <li key={i} className="mb-3 text-warn">{g.text}</li>)}{timeline.map((e) => {
        const all = [...e.question, ...e.answer];
        return <li key={e.id}><Exchange m={m} r={r} e={e} open={open} segs={segs} onLine={setLine} questions={r.questions ?? []} about />{gaps.filter((g) => g.after && all.includes(g.after)).map((g, i) => <p key={i} className="mb-3 text-warn">{g.text}</p>)}</li>;
      })}</ol>}
      {view === "transcript" && <><p className="mb-3 text-muted">Every line of the transcript that this record rests on. <Link to={`/meetings/${m.id}?tab=transcript`}>Listen and correct it under Transcript</Link>.</p><Lines refs={(r.segments ?? []).map((s) => s.ref)} segs={segs} onLine={setLine} /></>}
      {line && <CheckLine m={m} r={r} s={line} open={open} onClose={() => setLine(null)} />}
    </>
  );
}

function Exchange({ m, r, e, segs, open, onLine, questions, about, extra }: Of & { r: HearingRecord; e: Entry; segs: Map<string, Seg>; onLine: (s: Seg) => void; questions: Question[]; about?: boolean; extra?: ReactNode }) {
  const q = questions.find((x) => x.id === e.block_id);
  const lines = [...e.question, ...e.answer];
  const cues = Object.fromEntries((e.labels ?? []).map((k) => [`${k.kind} ${k.ref}`, k.due]));
  return (
    <div className="exchange">
      <div className="flex flex-wrap items-center justify-between gap-2"><span className="script-kind">{{ planned: "Planned question", follow_up: "Follow-up question", unplanned: "Question that was not planned", other: "Said" }[e.kind]}{about && q && <span className="normal-case">: {q.text.slice(0, 90)}{q.text.length > 90 && "…"}</span>}</span>
        {open && <FormBtn kind="quiet" text="Change" aria-label={`Change what is said about ${e.id.slice(2)}`} title="Change this part of the record" action="Save" done="Saved as a new version of the record" initial={{ block_id: e.block_id, note: e.note, ...Object.fromEntries(MOMENTS.map((k) => [k, (e.labels ?? []).filter((x) => x.kind === k).map((x) => x.ref).join(", ")])) }} intro="The words themselves come from the transcript. Choose a line number to correct them there."
          fields={[{ name: "block_id", label: "Belongs to the planned question", none: "None", options: questions.map((x) => [x.id, x.text.slice(0, 90)] as const) }, ...MOMENTS.map((k) => ({ name: k, label: label(k), type: "tags" as const, hint: `Lines: ${lines.join(", ")}` })), { name: "note", label: "Your note", type: "textarea", rows: 2 }]}
          save={(v) => patch("/meetings/{id}/record", { id: m.id }, { base: r.number, entry: { id: e.id, block_id: v.block_id, note: v.note, labels: MOMENTS.flatMap((k) => ((v[k] as string[]) ?? []).map((ref) => ({ kind: k, ref, due: cues[`${k} ${ref}`] ?? null }))) } } as never)} />}</div>
      <Lines refs={lines} segs={segs} onLine={onLine} />
      {(e.labels ?? []).length > 0 && <p className="mt-1 flex flex-wrap gap-x-4 text-[13px]">{e.labels.map((k, i) => <span key={i}><span className="text-warn">{label(k.kind)}</span> <span className="text-muted">{k.ref}, {k.who}{k.due && `, by ${k.due}`}</span></span>)}</p>}
      {e.note && <p className="mt-1"><span className="script-kind">Your note</span> {e.note}</p>}
      {extra}
    </div>
  );
}

/** Correct one question of the record: how it went, and which lines show it. */
function EditQuestion({ m, r, q }: { m: S["MeetingOut"]; r: HearingRecord; q: Question }) {
  const [on, set] = useState(false);
  const [status, setStatus] = useState<string>(q.status);
  const [asked, setAsked] = useState(new Set(q.asked));
  const [answer, setAnswer] = useState(new Set(q.answer));
  const [note, setNote] = useState(q.note ?? "");
  const [find, setFind] = useState("");
  const act = useAct();
  const start = () => { setStatus(q.status); setAsked(new Set(q.asked)); setAnswer(new Set(q.answer)); setNote(q.note ?? ""); set(true); };
  const flip = (now: Set<string>, keep: (s: Set<string>) => void, ref: string) => { const next = new Set(now); if (!next.delete(ref)) next.add(ref); keep(next); };
  const save = () => act(() => patch("/meetings/{id}/record", { id: m.id }, { base: r.number, question: { id: q.id, status, asked: [...asked], answer: [...answer], note: note || null } } as never), "Saved as a new version of the record").then((ok) => { if (ok) set(false); });
  return (
    <>
      <Btn kind="quiet" aria-label={`Change the record of: ${q.text}`} onClick={start}>Change</Btn>
      {on && <Dialog wide title="Change the record of this question" onClose={() => set(false)}>
        <p className="mb-3 max-w-[72ch]">{q.text}</p>
        <div className="mb-3 grid gap-3 sm:grid-cols-2"><Field def={{ name: "status", label: "How it went", required: true, options: ANSWERED }} value={status} onChange={(v) => setStatus(v as string)} /><Field def={{ name: "find", label: "Find in the transcript", required: true }} value={find} onChange={(v) => setFind(v as string)} /></div>
        {status !== "no_match" && <div className="max-h-[40dvh] overflow-y-auto rounded border border-line"><table className="table"><thead><tr><th scope="col" className="!pl-3">Asked</th><th scope="col">Answer</th><th scope="col">Line</th></tr></thead><tbody>{(r.segments ?? []).filter((s) => !find || s.text.toLowerCase().includes(find.toLowerCase())).map((s) => (
          <tr key={s.ref}><td className="!pl-3"><input type="checkbox" aria-label={`Asked in line ${s.ref}`} checked={asked.has(s.ref)} onChange={() => flip(asked, setAsked, s.ref)} /></td><td><input type="checkbox" aria-label={`Answered in line ${s.ref}`} checked={answer.has(s.ref)} onChange={() => flip(answer, setAnswer, s.ref)} /></td><td><span className="text-[13px] text-muted">{s.ref} {s.speaker}</span><span className="block">{s.text}</span></td></tr>
        ))}</tbody></table></div>}
        <div className="mt-3"><Field def={{ name: "note", label: "Your note", type: "textarea", rows: 2 }} value={note} onChange={(v) => setNote(v as string)} /></div>
        <div className="mt-4 flex justify-end gap-2"><Btn onClick={() => set(false)}>Cancel</Btn><Btn kind="primary" onClick={save}>Save</Btn></div>
      </Dialog>}
    </>
  );
}

/** One line of the transcript with its neighbours, and a way to correct its words or its speaker. */
function CheckLine({ m, r, s, open, onClose }: Of & { r: HearingRecord; s: Seg; onClose: () => void }) {
  const speakers = useGet("/meetings/{id}/speakers", { id: m.id }).data ?? [];
  const at = (r.segments ?? []).findIndex((x) => x.ref === s.ref);
  const near = (r.segments ?? []).slice(Math.max(0, at - 3), at + 4);
  const [text, setText] = useState(s.text);
  const [who, setWho] = useState<string>(s.speaker_id ?? "");
  const [note, setNote] = useState("");
  const act = useAct();
  const transcript = (r.transcript_ids ?? [])[s.part - 1];
  const save = () => act(() => post("/transcripts/{id}/correct", { id: transcript }, { note, segments: [{ ordinal: Number(s.ref.split(":")[1]), ...(text !== s.text && { text }), ...(who !== (s.speaker_id ?? "") && { speaker_id: who || null }) }] } as never), "Corrected as a new version of the transcript. The record follows shortly").then((ok) => { if (ok) onClose(); });
  return (
    <Dialog wide title={`Line ${s.ref} of the transcript`} onClose={onClose}>
      <Lines refs={near.map((x) => x.ref)} segs={byRef(near)} />
      {open && <div className="mt-4 flex flex-col gap-3 border-t border-line pt-4">
        <Field def={{ name: "text", label: "Words", type: "textarea", rows: 3, required: true }} value={text} onChange={(v) => setText(v as string)} />
        <Field def={{ name: "who", label: "Speaker", none: "Unknown speaker", options: speakers.map((x) => [x.id, x.display_name ?? x.label] as const) }} value={who} onChange={(v) => setWho(v as string)} />
        <Field def={{ name: "note", label: "What was corrected, and how you checked it", required: true }} value={note} onChange={(v) => setNote(v as string)} />
        <p className="text-muted">The original line is kept. What you already reviewed in the record is not overwritten: you are shown the change first.</p>
        <div className="flex justify-end gap-2"><Btn onClick={onClose}>Close</Btn><Btn kind="primary" disabled={note.trim().length < 3 || (text === s.text && who === (s.speaker_id ?? "")) || !text.trim()} onClick={save}>Save correction</Btn></div>
      </div>}
    </Dialog>
  );
}

export const VIEWS = [["questions", "By question"], ["order", "In order"], ["transcript", "Full transcript"]] as const;
export const ViewPicker = ({ view, set }: { view: RecordViewName; set: (v: RecordViewName) => void }) => <div role="group" aria-label="View of the record" className="flex flex-wrap gap-1">{VIEWS.map(([k, t]) => <Btn key={k} aria-pressed={view === k} className={view === k ? "!bg-raised" : ""} onClick={() => set(k)}>{t}</Btn>)}</div>;
export const Counted = ({ r }: { r: HearingRecord }) => {
  const c = r.summary as { segments?: number; with_a_question?: number; without_a_question?: number; unknown_speaker?: number; unconfirmed_speaker?: number };
  return <p className="max-w-[80ch] text-muted">{c.segments} lines, all in this record: {c.with_a_question} with a planned question and {c.without_a_question} without. {!!c.unknown_speaker && `${plural(c.unknown_speaker, "line has", "lines have")} an unknown speaker. `}{!!c.unconfirmed_speaker && "Names of speakers are not confirmed yet."}</p>;
};

// --- The tab on the meeting ----------------------------------------------------------------------------------------
export function RecordTab({ m, open }: Of) {
  const [version, choose] = useState("");
  const q = useGet("/meetings/{id}/record", { id: m.id, version_id: version || undefined }, { keep: true, poll: 20_000 });
  const [view, setView] = useState<RecordViewName>("questions");
  const [choosing, setChoosing] = useState(false);
  const [include, setInclude] = useState<Set<string>>(new Set());
  const act = useAct();
  const build = <Act run={() => post("/meetings/{id}/record", { id: m.id })} done="Building the record">Build again</Act>;
  return (
    <>
      <Load q={q} empty={<Empty>{m.transcript_state === "none" ? "No record yet. Save the transcript in the linked Dropbox folder, or import it under Transcript, and the record is made from it. You do not need any notes." : <>No record yet. {open && build}</>}</Empty>}>{(r) => r.number === null || r.number === undefined ? (
        r.state === "failed" ? <div className="flex flex-col items-start gap-3"><Note bad>{r.detail ?? "The record could not be made"}</Note>{open && build}</div> : <p role="status"><Status value="running">Setting the transcript beside the script</Status></p>
      ) : (() => {
        const latest = r.versions?.[0]?.id === r.id;
        const edit = open && latest && !choosing;
        const p = r.provenance as { without_model?: string; failed?: number };
        return (
          <Section title={`Hearing record, version ${r.number}`} action={<>
            <select className="input !w-auto" aria-label="Version of the record" value={r.id!} onChange={(e) => choose(e.target.value === r.versions?.[0]?.id ? "" : e.target.value)}>{r.versions?.map((v) => <option key={v.id} value={v.id}>Version {v.number}: {{ generated: "made from the transcript", edited: "edited", suggestion: "transcript change accepted" }[v.origin] ?? v.origin}, {dateTime(v.created_at)}</option>)}</select>
            {edit && build}{edit && r.approved_number !== r.number && <Btn kind="primary" onClick={() => { setInclude(new Set()); setChoosing(true); }}>Approve record</Btn>}
            {edit && !!r.approved_number && <ToMinutes m={m} />}</>}>
            <div className="mb-4 flex flex-col gap-2">
              <p><Status value={r.approved_number === r.number ? "approved" : "draft"}>{r.approved_number === r.number ? `Approved ${dateTime(r.approved_at)}` : `Draft for your review${r.approved_number ? `. Version ${r.approved_number} is the approved one` : ""}`}</Status></p>
              <Counted r={r} />
              {(r.gaps ?? []).length > 0 && <Note><span>{[...new Set((r.gaps ?? []).map((g) => g.text))].map((t) => <span key={t} className="block">{t}</span>)}</span></Note>}
              {p.without_model && <Note>{p.without_model}. Questions were matched by their words alone. Build again when the local model is available to find those put in other words.</Note>}
            </div>
            {latest && <RecordProposals m={m} open={open} />}
            {choosing && <div className="panel mb-4 p-4"><h3>Approve this record</h3><p className="mb-3 max-w-[72ch] text-muted">Tick the parts that may be used when an outcome is drafted. The rest stays in the record and is not used. Your private review is never included.</p>
              <div className="flex flex-wrap gap-2"><Btn onClick={() => setInclude(new Set((r.questions ?? []).filter((x) => x.answer.length).map((x) => x.id)))}>Tick every answered question</Btn><Btn kind="quiet" onClick={() => setInclude(new Set())}>Untick all</Btn><span className="ml-auto flex gap-2"><Btn onClick={() => setChoosing(false)}>Cancel</Btn><Btn kind="primary" onClick={() => act(() => post("/meetings/{id}/record/approve", { id: m.id }, { base: r.number, include: [...include] } as never), "Record approved").then((ok) => { if (ok) setChoosing(false); })}>Approve with {plural(include.size, "part")} for the outcome</Btn></span></div></div>}
            {!choosing && <div className="mb-4"><ViewPicker view={view} set={setView} /></div>}
            <div className="script max-w-[80ch]"><RecordViews m={m} r={r} open={edit} view={choosing ? "questions" : view} include={include} onChoose={choosing ? (id, on) => setInclude((now) => { const next = new Set(now); if (on) next.add(id); else next.delete(id); return next; }) : undefined} /></div>
          </Section>
        );
      })()}</Load>
      <ChairReview m={m} open={open} />
    </>
  );
}
function ToMinutes({ m }: { m: S["MeetingOut"] }) {
  const run = () => post("/meetings/{id}/record/minutes", { id: m.id }, { replace: !!m.minutes });
  return <Act run={run} done="Copied to the minutes as a draft" confirm={m.minutes ? { title: "Replace the minutes?", text: "This meeting has minutes already. The approved record takes their place.", action: "Replace minutes" } : undefined}>Copy to minutes</Act>;
}

function RecordProposals({ m, open }: Of) {
  const q = useGet("/meetings/{id}/proposals", { id: m.id, target: "record" });
  return <>{q.data?.map((p) => {
    const after = p.after as { changes: { question: string; before: string | null; after: string; before_text: string; after_text: string }[]; kept: number; lines: number };
    const name = (k: string | null) => ANSWERED.find(([x]) => x === k)?.[1] ?? "Not in the record";
    return (
      <div key={p.id} className="panel mb-5 p-4"><h3>The transcript changed</h3><p className="mb-3 max-w-[72ch] text-muted">{p.reason}. {plural(after.changes.length, "question changes", "questions change")}. {after.kept > 0 && `${plural(after.kept, "question")} that you reviewed ${after.kept === 1 ? "keeps" : "keep"} your choices.`}</p>
        <ul className="rows">{after.changes.map((c, i) => <li key={i} className="py-2"><p className="font-medium">{c.question}</p><div className="grid gap-3 lg:grid-cols-2"><div className="diff-old"><span className="script-kind">Now: {name(c.before)}</span><p>{c.before_text}</p></div><div className="diff-new"><span className="script-kind">With the new transcript: {name(c.after)}</span><p>{c.after_text}</p></div></div></li>)}</ul>
        {open && <div className="mt-3 flex gap-2"><Act kind="primary" run={() => post("/proposals/{id}", { id: p.id }, { action: "accept" })} done="Accepted as a new version">Accept changes</Act><Act run={() => post("/proposals/{id}", { id: p.id }, { action: "dismiss" })} done="Dismissed">Keep the record as it is</Act></div>}</div>
    );
  })}</>;
}

// --- Private -------------------------------------------------------------------------------------------------------
type Item = { id: string; kind: string; text: string; refs: string[]; state: string; note: string | null; yours: boolean };
const POINTS = [["unresolved", "Unresolved"], ["conflict", "Conflicting accounts"], ["unexplored", "Not explored"], ["mitigation", "Mitigation"], ["procedure", "Procedure"], ["action", "Further action"]] as const;
export function ChairReview({ m, open }: Of) {
  const q = useGet("/meetings/{id}/chair-review", { id: m.id });
  const row = q.data;
  const items = (row?.items ?? []) as unknown as Item[];
  const save = (next: Item[], notes = row?.notes) => put("/meetings/{id}/chair-review", { id: m.id }, { items: next, notes } as never, row?.version);
  const set = (id: string, v: Partial<Item>) => save(items.map((x) => (x.id === id ? { ...x, ...v } : x)));
  if (!row && !q.error) return null;
  return (
    <Section title="Your private review" action={open && <><FormBtn text="Add a point" title="Add a point" action="Add" done="Added" creating initial={{ kind: "unresolved" }} fields={[{ name: "kind", options: POINTS, required: true }, { name: "text", label: "Point", type: "textarea", rows: 3, required: true }]} save={(v) => save([...items, { id: `mine-${crypto.randomUUID().slice(0, 8)}`, refs: [], state: "open", note: null, yours: true, ...v } as unknown as Item])} />
      <FormBtn wide text={row?.notes ? "Edit notes" : "Write notes"} title="Private notes" action="Save notes" done="Saved" initial={{ notes: row?.notes }} fields={[{ name: "notes", type: "textarea", rows: 12 }]} save={(v) => save(items, v.notes)} /></>}>
      <p className="mb-3 max-w-[72ch] text-muted">Only for you. It is never copied into minutes, exports, drafts or letters, and no model sees it. These are points to think about, not findings.</p>
      <Load q={q}>{() => <>
        {row?.notes && <p className="mb-4 max-w-[72ch] whitespace-pre-wrap">{row.notes}</p>}
        {POINTS.map(([kind, name]) => { const mine = items.filter((x) => x.kind === kind); return mine.length > 0 && <div key={kind} className="mb-4"><h3>{name}</h3><ul className="rows max-w-4xl">{mine.map((x) => (
          <li key={x.id} className="flex flex-wrap items-start justify-between gap-2 py-2"><span className={`min-w-0 flex-1 basis-72 ${x.state === "open" ? "" : "text-muted"}`}>{x.text}{x.refs.length > 0 && <span className="font-mono text-[13px] text-muted"> {x.refs.slice(0, 6).join(", ")}</span>}{x.state !== "open" && <span className="block text-[13px]">{x.state === "done" ? "Dealt with" : "Set aside"}</span>}{x.note && <span className="block">Note: {x.note}</span>}</span>
            {open && <span className="flex">{x.state === "open" ? <><Act kind="quiet" aria-label={`Dealt with: ${x.text}`} run={() => set(x.id, { state: "done" })}>Dealt with</Act><Act kind="quiet" aria-label={`Set aside: ${x.text}`} run={() => set(x.id, { state: "dismissed" })}>Set aside</Act></> : <Act kind="quiet" aria-label={`Open again: ${x.text}`} run={() => set(x.id, { state: "open" })}>Open again</Act>}<FormBtn kind="quiet" text="Note" aria-label={`Note on: ${x.text}`} title="Note" action="Save" initial={x} fields={[{ name: "note", type: "textarea", rows: 3 }]} save={(v) => set(x.id, { note: v.note })} /></span>}</li>
        ))}</ul></div>; })}
        {!items.length && !row?.notes && <p className="text-muted">Nothing is noted.</p>}</>}</Load>
    </Section>
  );
}
