import { Fragment, useState } from "react";
import { Link } from "react-router-dom";
import { patch, post, upload, type S } from "@/lib/api";
import { useAct, useGet } from "@/lib/data";
import { date, dateTime, label, plural } from "@/lib/format";
import { EvidenceDialog } from "@/ui/evidence";
import { Field, FormBtn } from "@/ui/form";
import { Act, Btn, Dialog, Empty, Load, Note, Section, Status } from "@/ui/kit";
import { SourcePreview } from "@/ui/source";
import { AiProgress } from "./ai-progress";

type Row = S["RegisterRow"];
const CLASSES = ["unclassified", "statement", "correspondence", "policy", "template", "record", "report", "outcome", "appeal_grounds", "transcript", "media", "other"] as const;
const WORDS: Record<string, [string, string]> = { discovered: ["waiting", "Found, not read yet"], extracted: ["pending", "Text read"], indexed: ["found", "Searchable, not analysed"], analysed: ["done", "Analysed"], excluded: ["none", "Left out"], failed: ["failed", "Failed"], removed: ["missing", "Removed"] };
const APPLIES = [["not_checked", "Not checked"], ["applies", "It applied at the time"], ["does_not_apply", "It did not apply"], ["uncertain", "Uncertain"]] as const;

/** Every document that this case holds, how far it was read, and what is missing. */
export function Register({ matterId, open }: { matterId: string; open: boolean }) {
  const q = useGet("/matters/{id}/register", { id: matterId }, { poll: 20_000 });
  const [shown, show] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [find, setFind] = useState("");
  return (
    <Section title="Document register" action={open && <Act disabled={!!q.data?.local_ai} run={() => post("/matters/{id}/analyse", { id: matterId })} done="Reading what is left. Its progress is shown below">Analyse what is left</Act>}>
      <AiProgress matterId={matterId} />
      <Load q={q}>{(r) => {
        const rows = r.rows.filter((x) => (!filter || x.status === filter) && (!find || `${x.reference} ${x.title} ${x.path ?? ""}`.toLowerCase().includes(find.toLowerCase())));
        return (
          <>
            <div className="mb-3 flex flex-col gap-2">
              <p role="status"><Status value={r.coverage.complete ? "done" : r.coverage.documents ? "pending" : "none"}>{r.coverage.summary}</Status></p>
              {r.local_ai && <Note>{r.local_ai}. Documents are still read and searchable, but not analysed.</Note>}
              {r.policy_warnings.map((w) => <Note key={w}>{w}</Note>)}
              {r.policies && <Policies p={r.policies} matterId={matterId} open={open} />}
              {r.coverage.missing.length > 0 && <details><summary className="cursor-pointer text-accent">{plural(r.coverage.missing.length, "document")} not fully read</summary><ul className="mt-1 max-w-[80ch]">{r.coverage.missing.map((x) => <li key={x.reference}><span className="font-mono text-[13px]">{x.reference}</span> {x.title}: <span className="text-muted">{x.reason}</span></li>)}</ul></details>}
            </div>
            {r.rows.length > 0 && <div className="mb-3 grid max-w-xl gap-3 sm:grid-cols-2"><Field def={{ name: "find", label: "Find in the register", required: true }} value={find} onChange={(v) => setFind(v as string)} /><Field def={{ name: "filter", label: "Status", none: "Every status", options: Object.entries(WORDS).map(([k, v]) => [k, v[1]] as const) }} value={filter} onChange={(v) => setFilter(v as string)} /></div>}
            {!r.rows.length ? <Empty>No documents yet. Link a Dropbox folder or upload the original files.</Empty> : !rows.length ? <p className="text-muted">No document matches.</p> : (
              <div className="overflow-x-auto"><table className="table min-w-[820px]"><thead><tr><th scope="col">Ref.</th><th scope="col">Document</th><th scope="col">Class</th><th scope="col">Status</th><th scope="col">Your review</th><th scope="col">Cited</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
                <tbody>{rows.map((x) => <Fragment key={x.id}><Line x={x} open={open} on={shown === x.id} toggle={() => show(shown === x.id ? null : x.id)} />{shown === x.id && x.version_id && <tr><td colSpan={7}><div className="max-w-[80ch] rounded border border-line bg-surface p-4"><SourcePreview versionId={x.version_id} /></div></td></tr>}</Fragment>)}</tbody></table></div>
            )}
          </>
        );
      }}</Load>
    </Section>
  );
}

const STATES: Record<S["PolicyRow"]["state"], [string, string]> = {
  applies: ["done", "Applied"], assumed: ["found", "Taken to apply"], replaced: ["none", "Not used"], not_yet: ["none", "Not used"], copy: ["none", "Copy, not used"],
  later: ["pending", "Please check"], part: ["pending", "Please check"], unclear: ["pending", "Please check"], waiting: ["waiting", "Not compared yet"], yours: ["done", "Your decision"],
};
const long = (x: { first: string; last: string }) => (x.first === x.last ? date(x.first) : `${date(x.first)} to ${date(x.last)}`);

/** Which version of each policy applied, why, and where each date stands. */
function Policies({ p, matterId, open }: { p: S["PolicyOverview"]; matterId: string; open: boolean }) {
  const [cite, setCite] = useState<string | null>(null);
  const check = () => post("/matters/{id}/policies/check", { id: matterId });
  return (
    <div className="max-w-[80ch]">
      {open && p.rows.some((x) => x.state === "waiting") && <div className="mb-2"><Act kind="primary" run={check} done="Comparing the dates">Let Stratum work out which applied</Act></div>}
      <details><summary className="cursor-pointer text-accent">{p.summary ?? `${plural(p.rows.length, "policy", "policies")} in this case`}</summary>
        <div className="mt-2 border-l border-line pl-4">
          <p className="text-muted">{p.events_from && p.events_to ? <>The events are dated {long({ first: p.events_from, last: p.events_to })}, from {p.events.map((e, i) => <span key={i}>{i > 0 && ", "}{e.citation_id ? <button className="cite" onClick={() => setCite(e.citation_id)}>{e.reference}</button> : e.reference}</span>)}.</> : "No date of the events was found. Put it in the allegation to compare the policies with it."}{p.by && ` ${p.by} found the dates.`} Nobody has confirmed these. To decide yourself, choose Policy beside the document.</p>
          <ul className="rows my-2">{p.rows.map((x) => <li key={x.id} className="py-2"><p className="flex flex-wrap items-baseline gap-x-3"><span className="font-mono text-[13px]">{x.reference}</span><span className="min-w-0 break-words">{x.title}</span><Status value={STATES[x.state][0]}>{STATES[x.state][1]}</Status></p>
            <p className="text-[13px] text-muted">{x.why}.{x.from_where && ` The date is from ${x.from_where}.`} {x.citation_id && <button className="cite" aria-label={`Show the date in ${x.reference}`} onClick={() => setCite(x.citation_id)}>Show the date</button>}</p></li>)}</ul>
          {open && <Act run={check} done="Comparing the dates again">Compare again</Act>}
        </div></details>
      {cite && <EvidenceDialog id={cite} onClose={() => setCite(null)} />}
    </div>
  );
}

function Line({ x, open, on, toggle }: { x: Row; open: boolean; on: boolean; toggle: () => void }) {
  const act = useAct();
  const change = (v: object, done?: string) => act(() => patch("/case-documents/{id}", { id: x.id }, v, x.version), done);
  const [status, words] = WORDS[x.status] ?? ["none", label(x.status)];
  const out = x.status === "excluded";
  const recording = x.mime ? /^(audio|video)\//.test(x.mime) : false;
  return (
    <tr>
      <td className="whitespace-nowrap font-mono text-[13px]">{x.source_id ? <Link to={`/sources/${x.source_id}`} aria-label={`${x.reference}, open the document`}>{x.reference}</Link> : x.reference}</td>
      <td className="max-w-[340px]"><span className="break-words">{x.title}</span>
        {x.path && x.path !== x.title && <span className="block break-all text-[13px] text-muted">{x.path}</span>}
        <span className="block text-[13px] text-muted">{x.version_number ? `Version ${x.version_number}${x.versions > 1 ? ` of ${x.versions}` : ""}` : "No version stored"}{x.pages ? `, ${plural(x.pages, "page")}` : ""}{x.duplicate_of.length > 0 && `, same content as ${x.duplicate_of.join(", ")}`}</span>
        {(x.classification === "policy") && <span className="block text-[13px] text-muted">{x.policy_version ? `Policy version ${x.policy_version}` : "Policy version not known"}, {x.applies_from ? `in effect from ${date(x.applies_from)}` : "start date not recorded"}. {x.applicability === "not_checked" ? "Not checked by you" : APPLIES.find(([k]) => k === x.applicability)?.[1]}{x.applicability_note && `: ${x.applicability_note}`}</span>}</td>
      <td><select className="input !w-36" aria-label={`Class of ${x.reference}`} disabled={!open} value={x.classification} onChange={(e) => void change({ classification: e.target.value })}>{CLASSES.map((c) => <option key={c} value={c}>{label(c)}</option>)}</select></td>
      <td className="max-w-[240px]"><Status value={status}>{words}</Status>{x.reason && <span className="block text-[13px] text-warn">{x.reason}</span>}{x.quality !== null && x.quality !== undefined && <span className="block text-[13px] text-muted">Read from a scan, {Math.round(x.quality)}% sure</span>}{x.analysed_at && <span className="block text-[13px] text-muted">{x.analysed_by}, {dateTime(x.analysed_at)}{x.analysed_parts && `, ${x.analysed_parts} parts`}</span>}</td>
      <td><label className="flex items-start gap-2 whitespace-nowrap"><input type="checkbox" className="mt-1 accent-[var(--action)]" disabled={!open || !x.version_id} checked={x.reviewed_current} onChange={(e) => void change({ reviewed: e.target.checked })} aria-label={`Reviewed ${x.reference}`} />{x.reviewed_at ? date(x.reviewed_at) : "Not reviewed"}</label>{x.reviewed_at && !x.reviewed_current && <span className="block text-[13px] text-warn">Changed since then</span>}</td>
      <td className="font-mono">{x.citations}</td>
      <td><div className="flex flex-wrap justify-end">
        {x.version_id && <Btn kind="quiet" aria-expanded={on} aria-label={`${on ? "Close" : "Preview"} ${x.reference}`} onClick={toggle}>{on ? "Close" : "Preview"}</Btn>}
        {open && x.classification === "policy" && <FormBtn kind="quiet" text="Policy" aria-label={`Policy details of ${x.reference}`} title={`Which policy is ${x.reference}?`} action="Save" done="Saved" initial={x} intro="Stratum works this out from the dates. What you say here counts first, also for the other versions of this policy." fields={[{ name: "policy_version", label: "Version" }, { name: "applies_from", label: "In effect from", type: "date" }, { name: "applicability", label: "Did it apply at the time of the events?", required: true, options: APPLIES }, { name: "applicability_note", label: "How you know", type: "textarea", rows: 2 }]} save={(v) => patch("/case-documents/{id}", { id: x.id }, v, x.version)} />}
        {open && recording && !x.analysed_at && x.version_id && <FormBtn kind="quiet" text="Transcribe" aria-label={`Transcribe ${x.reference}`} title="Turn this recording into text?" action="Transcribe" done="Transcription is queued" intro="This runs on your own server. Only go ahead when the people in the recording know about it and you may use it." fields={[{ name: "permission_note", label: "Who agreed, or why it may be used", type: "textarea", rows: 2, required: true }]} save={(v) => post("/source-versions/{id}/transcribe", { id: x.version_id! }, v as never)} />}
        {open && !out && <Act kind="quiet" aria-label={`${x.retry ? "Try again" : "Read again"}: ${x.reference}`} run={() => post("/case-documents/{id}/reprocess", { id: x.id })} done="Reading it again">{x.retry ? "Try again" : "Read again"}</Act>}
        {open && (out ? <Act kind="quiet" aria-label={`Include ${x.reference}`} run={() => patch("/case-documents/{id}", { id: x.id }, { excluded: false }, x.version)} done="Included again">Include</Act>
          : <FormBtn kind="quiet" text="Leave out" aria-label={`Leave out ${x.reference}`} title={`Leave out ${x.reference}?`} action="Leave out" done="Left out" intro="It is no longer searched or used for this case. The file stays, and references that were already made still open." fields={[{ name: "exclusion_reason", label: "Why?" }]} save={(v) => patch("/case-documents/{id}", { id: x.id }, { ...v, excluded: true }, x.version)} />)}
      </div></td>
    </tr>
  );
}

// --- What the local model found ------------------------------------------------------------------------------------
const KINDS = ["chronology", "person", "allegation", "account", "supporting", "conflicting", "gap", "policy", "correspondence", "deadline", "action", "mitigation"] as const;
export function Suggestions({ matterId, open }: { matterId: string; open: boolean }) {
  const [kind, set] = useState("");
  const [cite, setCite] = useState<string | null>(null);
  const q = useGet("/matters/{id}/suggestions", { id: matterId, kind, limit: 100 }, { keep: true });
  const allegations = useGet("/allegations", { matter_id: matterId, limit: 100 }).data?.items ?? [];
  if (!kind && q.isSuccess && !q.data?.items.length) return null;
  return (
    <Section title="Found in the documents, for you to decide" action={<div className="w-52"><select className="input" aria-label="Kind of finding" value={kind} onChange={(e) => set(e.target.value)}><option value="">Every kind</option>{KINDS.map((k) => <option key={k} value={k}>{label(k)}</option>)}</select></div>}>
      <p className="mb-2 max-w-[72ch] text-muted">The local model proposes these. Each one quotes a document. Nothing goes into the case until you accept it.</p>
      <Load q={q} empty={<p className="text-muted">Nothing of this kind.</p>}>{({ items, next_cursor }) => <><ul className="rows">{items.map((x) => (
        <li key={x.id} className="flex flex-wrap items-start justify-between gap-3 py-2.5">
          <div className="min-w-0 flex-1 basis-80"><p className="max-w-[72ch]">{x.who && <strong>{x.who}: </strong>}{x.text}</p><p className="mt-0.5 flex flex-wrap gap-x-3 text-muted"><span>{label(x.kind)}</span>{x.date && <span>{date(x.date)}</span>}{x.is_claim && <span className="text-warn">What somebody says, not an established fact</span>}{x.citation_id && <button className="cite" onClick={() => setCite(x.citation_id!)} title={x.source ?? undefined}>{x.reference}</button>}</p></div>
          {open && <div className="flex flex-wrap gap-1"><Act run={() => post("/suggestions/{id}", { id: x.id }, { action: "accept" })} done="Added to the case">Accept</Act>
            <FormBtn kind="quiet" text="Edit" title="Edit, then accept" action="Accept" done="Added to the case" initial={x} fields={[{ name: "text", type: "textarea", rows: 3, required: true }, ...(["chronology", "deadline"].includes(x.kind) ? [{ name: "date", type: "date" as const }] : []), ...(["supporting", "conflicting", "account"].includes(x.kind) && allegations.length ? [{ name: "allegation_id", label: "About", options: allegations.map((a) => [a.id, `${a.number}. ${a.text.slice(0, 70)}`] as const) }] : [])]} save={(v) => post("/suggestions/{id}", { id: x.id }, { ...v, action: "accept" } as never)} />
            <Act kind="quiet" run={() => post("/suggestions/{id}", { id: x.id }, { action: "dismiss" })} done="Dismissed">Dismiss</Act></div>}
        </li>
      ))}</ul>{next_cursor && <p className="mt-2 text-muted">More are shown once these are decided, or choose one kind.</p>}</>}</Load>
      {cite && <EvidenceDialog id={cite} onClose={() => setCite(null)} />}
    </Section>
  );
}

type Answer = { answer?: { text: string; claim: boolean; citation_id: string; reference: string }[]; missing?: string[]; notes?: string[]; read?: number; documents?: number; coverage?: string; model?: string };
export function AskCase({ matterId, open }: { matterId: string; open: boolean }) {
  const [text, set] = useState("");
  const [cite, setCite] = useState<string | null>(null);
  const q = useGet("/matters/{id}/questions", { id: matterId }, { poll: 15_000 });
  const act = useAct();
  const ask = async () => { if (await act(() => post("/matters/{id}/questions", { id: matterId }, { question: text.trim() }), "The local model is looking")) set(""); };
  return (
    <Section title="Ask about this case">
      {open && <form className="mb-3 flex max-w-3xl items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (text.trim().length > 2) void ask(); }}><div className="flex-1"><Field def={{ name: "question", label: "Your question", required: true, hint: "Answers come only from the documents of this case, on your own server, and every line shows its passage." }} value={text} onChange={(v) => set(v as string)} /></div><Btn type="submit" className="mb-6" disabled={text.trim().length < 3}>Ask</Btn></form>}
      <Load q={q} empty={null}>{(rows) => <ul className="rows max-w-4xl">{rows.map((x, i) => {
        const r = x.result as Answer;
        return (
          <li key={x.id} className="py-2.5"><details open={i === 0}><summary className="cursor-pointer font-medium">{x.question}</summary>
            <div className="mt-2">{x.status === "succeeded" ? <>
              {r.answer?.length ? <ul className="space-y-1.5">{r.answer.map((a, n) => <li key={n} className="max-w-[76ch]">{a.text} {a.claim && <span className="text-warn">(what somebody says) </span>}<button className="cite" onClick={() => setCite(a.citation_id)}>{a.reference}</button></li>)}</ul> : <p>No passage in the documents answers this.</p>}
              {!!r.missing?.length && <p className="mt-2 text-muted">Not found: {r.missing.join("; ")}</p>}
              <p className="mt-2 text-[13px] text-muted">{[r.read ? `${plural(r.read, "passage")} from ${plural(r.documents ?? 0, "document")} read` : null, ...(r.notes ?? []), r.coverage].filter(Boolean).join(". ")}</p>
            </> : ["dead", "failed", "cancelled"].includes(x.status) ? <Note bad>{x.error ?? "This question was not answered"}. Ask it again.</Note> : <Status value={x.status}>Waiting for the local model</Status>}</div></details></li>
        );
      })}</ul>}</Load>
      {cite && <EvidenceDialog id={cite} onClose={() => setCite(null)} />}
    </Section>
  );
}

// --- Transcripts that were found or uploaded -----------------------------------------------------------------------
type Fit = { meeting_id: string; title: string; starts_at: string; signs: string[]; has_transcript: boolean };
export function CaseTranscripts({ matterId, open }: { matterId: string; open: boolean }) {
  const q = useGet("/matters/{id}/transcripts", { id: matterId });
  const act = useAct();
  const pick = () => {
    const input = Object.assign(document.createElement("input"), { type: "file", accept: ".vtt,.srt,.docx,.txt" });
    input.onchange = () => { const f = input.files?.[0]; if (f) void act(() => upload("/matters/{id}/transcripts", { id: matterId }, f, f.name), "Transcript received"); };
    input.click();
  };
  const [choosing, choose] = useState<S["TranscriptIntakeOut"] | null>(null);
  return (
    <Section title="Hearing transcripts" action={open && <Btn onClick={pick}>Upload transcript</Btn>}>
      <Load q={q} empty={<p className="max-w-[72ch] text-muted">None yet. A transcript that is saved anywhere in the linked folder, or uploaded here, is matched to its hearing by what is in it.</p>}>{(rows) => <ul className="rows">{rows.map((x) => (
        <li key={x.id} className="flex flex-wrap items-start justify-between gap-3 py-2.5">
          <div className="min-w-0"><p className="break-all">{x.title}</p>{x.reason && <p className="max-w-[72ch] text-muted">{x.reason}</p>}</div>
          <span className="flex items-center gap-3"><Status value={{ needs_choice: "needs_review", imported: "done", duplicate: "none", generated: "none", dismissed: "none" }[x.state]}>{{ needs_choice: "Choose the hearing", imported: x.relation === "part" ? `Imported as part ${x.part}` : "Imported", duplicate: "Already imported", generated: "Made by Stratum", dismissed: "Not a hearing" }[x.state]}</Status>
            {x.meeting_id && x.state !== "needs_choice" && <Link to={`/meetings/${x.meeting_id}?tab=record`}>Open hearing</Link>}{open && x.state === "needs_choice" && <Btn kind="primary" onClick={() => choose(x)}>Choose</Btn>}</span>
        </li>
      ))}</ul>}</Load>
      {choosing && <ChooseHearing x={choosing} matterId={matterId} onClose={() => choose(null)} />}
    </Section>
  );
}
function ChooseHearing({ x, matterId, onClose }: { x: S["TranscriptIntakeOut"]; matterId: string; onClose: () => void }) {
  const meetings = useGet("/meetings", { matter_id: matterId, limit: 100 }).data?.items ?? [];
  const fits = x.candidates as unknown as Fit[];
  const [id, set] = useState(fits[0]?.meeting_id ?? "");
  const [relation, relate] = useState<"whole" | "part" | "corrected">("whole");
  const [part, setPart] = useState("2");
  const act = useAct();
  const send = (body: { meeting_id: string | null; relation?: "whole" | "part" | "corrected"; part?: number }, done: string) => act(() => post("/transcripts/intake/{id}", { id: x.id }, { relation: "whole", part: 1, ...body }), done).then((ok) => { if (ok) onClose(); });
  const has = fits.find((f) => f.meeting_id === id)?.has_transcript;
  return (
    <Dialog title="Which hearing is this?" onClose={onClose}>
      <p className="mb-3 break-all font-medium">{x.title}</p>
      <div className="flex flex-col gap-4">
        <fieldset><legend className="mb-1 font-medium">Hearing</legend>{meetings.map((y) => { const f = fits.find((z) => z.meeting_id === y.id); return <label key={y.id} className="flex items-start gap-2 py-1"><input type="radio" name="hearing" className="mt-1 accent-[var(--action)]" checked={id === y.id} onChange={() => set(y.id)} /><span>{y.title}, {dateTime(y.starts_at)}{f && f.signs.length > 0 && <span className="block text-muted">{f.signs.join(". ")}</span>}{f?.has_transcript && <span className="block text-warn">Has a transcript already</span>}</span></label>; })}{!meetings.length && <p className="text-muted">This case has no meetings. Plan the hearing first.</p>}</fieldset>
        <fieldset><legend className="mb-1 font-medium">What it is</legend>{([["whole", has ? "The whole hearing, in place of the present transcript" : "The whole hearing"], ["part", "One part of the hearing"], ["corrected", "A corrected version of the present transcript"]] as const).map(([k, t]) => <label key={k} className="flex items-center gap-2 py-0.5"><input type="radio" name="relation" className="accent-[var(--action)]" checked={relation === k} onChange={() => relate(k)} />{t}</label>)}
          {relation === "part" && <div className="mt-2 max-w-40"><Field def={{ name: "part", label: "Part number", type: "number", min: 1, required: true }} value={part} onChange={(v) => setPart(v as string)} /></div>}</fieldset>
        <div className="flex flex-wrap justify-end gap-2"><Btn kind="quiet" className="mr-auto" onClick={() => send({ meeting_id: null }, "Set aside")}>Not a hearing transcript</Btn><Btn onClick={onClose}>Cancel</Btn><Btn kind="primary" disabled={!id} onClick={() => send({ meeting_id: id, relation, part: relation === "part" ? Number(part) || 1 : 1 }, "Transcript added to the hearing")}>Use for this hearing</Btn></div>
      </div>
    </Dialog>
  );
}
