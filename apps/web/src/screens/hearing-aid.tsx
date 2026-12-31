import { Search } from "lucide-react";
import { useState, type ReactNode } from "react";
import { get, patch, type S } from "@/lib/api";
import { useAct, useClients, useGet } from "@/lib/data";
import { date, dateTime, duration, isoDay, label, plural, time } from "@/lib/format";
import { Cites, CiteBtn } from "@/ui/evidence";
import { Btn, Facts, Load, Note, Status } from "@/ui/kit";
import { SourcePreview } from "@/ui/source";
import { HEARING_TYPES, typeName, type Block, type Hearing, type Script } from "./hearing";

/** What the chair may need during the hearing besides the script. All of it is already on file for this one case. */
type Meeting = S["MeetingOut"];
type Open = (id: string) => void;
export type Mark = { state?: "covered" | "skipped" | "flagged" | null; note?: string };
export type Place = { order: { b: Block; section: Script["sections"][number] }[]; marks: Record<string, Mark> };

/** Asked for as soon as the panel opens, so that it is still there if the connection drops later. */
export function useCaseFile(m: Meeting) {
  const on = { enabled: !!m.matter_id };
  const scope = { matter_id: m.matter_id, limit: 100 };
  return {
    matter: useGet("/matters/{id}", { id: m.matter_id }, on),
    allegations: useGet("/allegations", scope, on),
    people: useGet("/participants", scope, on),
    deadlines: useGet("/deadlines", { ...scope, state: "open" }, on),
    events: useGet("/chronology", { matter_id: m.matter_id! }, on),
    found: useGet("/matters/{id}/suggestions", { id: m.matter_id, status: "proposed", limit: 200 }, on),
    accepted: useGet("/matters/{id}/suggestions", { id: m.matter_id, status: "accepted", limit: 200 }, on),
    edited: useGet("/matters/{id}/suggestions", { id: m.matter_id, status: "edited", limit: 200 }, on),
    claude: useGet("/meetings/{id}/hearing/claude", { id: m.id }, on),
    register: useGet("/matters/{id}/register", { id: m.matter_id }, on),
    script: useGet("/meetings/{id}/script", { id: m.id }),
  };
}
type File = ReturnType<typeof useCaseFile>;

const NoCase = () => <p className="text-muted">This meeting is not linked to a case, so there is nothing to show. Choose the case with Edit in the meeting.</p>;
const Part = ({ title, children }: { title: string; children: ReactNode }) => <section><h2>{title}</h2>{children}</section>;

// --- The case ------------------------------------------------------------------------------------------------------
const FIRST = ["subject", "complainant", "companion"];
const POINTS = [["conflicting", "conflict", "Accounts that differ"], ["supporting", null, "Points that support an allegation"], ["mitigation", null, "Circumstances to take into account"], [null, "point", "Worth looking at"], ["gap", "gap", "What may be missing"]] as const;

export function CaseView({ m, h, file, cite, shown, ask }: { m: Meeting; h: Hearing; file: File; cite: Open; shown: string | null; ask: (section: string) => void }) {
  const clients = useClients();
  if (!m.matter_id) return <div className="aid"><NoCase /></div>;
  const check = [...(h.run?.unresolved ?? []).map(String)];
  const sections = file.script.data?.sections ?? [];
  const people = [...(file.people.data?.items ?? [])].sort((a, b) => Number(FIRST.includes(b.role)) - Number(FIRST.includes(a.role)));
  const matter = file.matter.data;
  return (
    <div className="aid">
      {check.length > 0 && <section><Note><span className="font-medium">Check before you rely on it</span>{check.map((x) => <span key={x} className="block">{x}</span>)}</Note></section>}
      <Part title="What is alleged or raised">
        <Load q={file.allegations}>{({ items = [] }) => items.length ? <ol className="rows">{items.map((a) => {
          const section = sections.find((x) => x.id === `issue-${a.id}` && x.blocks.length);
          return (
            <li key={a.id} className="grid grid-cols-[28px_minmax(0,1fr)] py-2.5"><span className="font-serif text-lg font-semibold leading-6 text-accent">{a.number}</span>
              <div><p>{a.text}</p><p className="flex flex-wrap items-center gap-x-4 text-[13px] text-muted">{a.policy_reference && <span>Policy: {a.policy_reference}</span>}{a.status !== "open" && <span>{label(a.status)}</span>}{section && <button className="min-h-6 text-accent hover:underline" onClick={() => ask(section.id)}>Go to the questions</button>}</p></div></li>
          );
        })}</ol> : <p className="text-muted">Nothing is recorded under Allegations in this case.</p>}</Load>
      </Part>
      <Part title="Who is involved">
        <Load q={file.people}>{() => people.length ? <ul className="rows">{people.map((p) => (
          <li key={p.id} className="py-2.5"><p><span className="font-medium">{p.name}</span> <span className="text-muted">{p.role === "subject" ? "The person this is about" : label(p.role)}</span></p>
            {p.adjustments && <p><span className="font-medium text-warn">Adjustments:</span> {p.adjustments}</p>}{p.notes && <p className="text-[13px] text-muted">{p.notes}</p>}</li>
        ))}</ul> : <p className="text-muted">Nobody is recorded under People in this case.</p>}</Load>
      </Part>
      <Points file={file} cite={cite} shown={shown} />
      <Part title="What happened, in order"><Load q={file.events}>{(all) => <Events items={Array.isArray(all) ? all : []} />}</Load></Part>
      <Part title="About this hearing">
        <Facts rows={[["Kind", HEARING_TYPES.find(([k]) => k === h.hearing_type)?.[1]], ["Client", clients.name(m.client_id)], ["Case", matter && `${matter.reference}, ${matter.title}`], ["Planned", `${dateTime(m.starts_at)}${m.ends_at ? ` to ${time(m.ends_at)}` : ""}`], ["Your role", matter?.role], ["Summary", matter?.summary]]} />
        {!!file.deadlines.data?.items?.length && <><h3 className="mb-1 mt-4">Dates to keep in mind</h3><ul className="rows">{file.deadlines.data.items.map((d) => <li key={d.id} className="py-2"><p>{d.title}</p><p className="text-[13px] text-muted">{dateTime(d.due_at)}, {label(d.basis).toLowerCase()}{!d.verified_at && <span className="text-warn">, date not verified</span>}</p></li>)}</ul></>}
      </Part>
    </div>
  );
}

/** What analysis found on both sides. Each point opens its passage or says that it has none, and says whether a person has checked it. */
function Points({ file, cite, shown }: { file: File; cite: Open; shown: string | null }) {
  const claude = file.claude.data?.status === "completed" ? file.claude.data : undefined;
  const own = [file.accepted, file.edited, file.found].flatMap((q) => q.data?.items ?? []);
  const more = [file.accepted, file.edited, file.found].some((q) => q.data?.next_cursor);
  const failed = [file.accepted, file.found, file.claude].find((q) => q.error && !q.data);
  const groups = POINTS.map(([kind, theirs, title]) => ({ title, own: own.filter((x) => x.kind === kind), claude: (claude?.points ?? []).filter((x) => x.kind === theirs) })).filter((g) => g.own.length || g.claude.length);
  return (
    <Part title="Points in the evidence">
      <p className="text-[13px] text-muted">Found by AI, to help you listen for both sides. Check each one against its source.</p>
      {failed && <p className="mt-1 text-warn">Some points could not be loaded: {failed.error?.message}</p>}
      {!groups.length && !failed && <p className="mt-1 text-muted">Nothing has been found in the documents yet.</p>}
      {groups.map((g) => (
        <details key={g.title} open={g.title === POINTS[0][2]}><summary>{g.title} <span className="font-normal text-muted">({g.own.length + g.claude.length})</span></summary>
          <ul className="pb-3">
            {g.claude.map((p, i) => <li key={i} className="py-1.5"><p>{p.text} <Cites ids={p.citations} map={claude!.citations} open={cite} shown={shown} /></p>{!p.supported && <p className="text-[13px] text-warn">Unsupported: no source in this case shows it</p>}</li>)}
            {g.own.map((x) => <li key={x.id} className="py-1.5"><p>{x.text} {x.citation_id && <CiteBtn id={x.citation_id} label={x.reference} on={shown === x.citation_id} open={cite} />}</p>
              <p className="text-[13px] text-muted">{x.who && `${x.who}. `}{x.status === "proposed" ? <span className="text-warn">You have not checked this yet</span> : "You accepted this"}{!x.citation_id && <span className="text-warn">. Unsupported: no source is linked</span>}</p></li>)}
          </ul></details>
      ))}
      {more && <p className="mt-2 text-[13px] text-muted">There are more. They are in the case, under Documents.</p>}
    </Part>
  );
}

function Events({ items }: { items: S["ChronologyItem"][] }) {
  const [open, setOpen] = useState<string | null>(null);
  if (!items.length) return <p className="text-muted">The chronology of this case is empty.</p>;
  return (
    <ol className="rows">{items.map((e) => (
      <li key={e.id} className="py-2.5"><p className="flex flex-wrap items-baseline gap-x-3 text-[13px]"><time dateTime={e.occurred_at} className="font-medium text-accent">{e.precision === "approximate" && "About "}{e.precision === "exact" ? dateTime(e.occurred_at) : date(e.occurred_at)}</time><Status value={e.verification} /></p><p>{e.text}</p>
        {e.source_version_id ? <button className="min-h-6 text-[13px] text-accent hover:underline" aria-expanded={open === e.id} onClick={() => setOpen(open === e.id ? null : e.id)}>{open === e.id ? "Hide source" : "Show source"}</button> : <p className="text-[13px] text-warn">No source recorded</p>}
        {open === e.id && e.source_version_id && <div className="mt-2 rounded border border-line bg-surface p-3"><SourcePreview stay versionId={e.source_version_id} locator={e.locator} quote={(e.locator as { quote?: string }).quote} /></div>}</li>
    ))}</ol>
  );
}

// --- The documents -------------------------------------------------------------------------------------------------
const KINDS = [["all", "All"], ["script", "In the script"], ["policy", "Policies"]] as const;
export function EvidenceView({ m, file, cite, shown, titled }: { m: Meeting; file: File; cite: Open; shown: string | null; titled?: boolean }) {
  const [term, setTerm] = useState("");
  const [kind, setKind] = useState<(typeof KINDS)[number][0]>("all");
  const [open, setOpen] = useState<string | null>(null);
  if (!m.matter_id) return <div className="aid"><NoCase /></div>;
  const passages = Object.values(file.script.data?.citations ?? {});
  const near = term.trim().toLowerCase();
  return (
    <div className="aid">
      <h2 className={titled ? "!mb-2" : "sr-only"}>Documents of this case</h2>
      <label className="relative block"><span className="sr-only">Find a document by its number, name or kind</span><Search size={15} className="absolute left-3 top-2.5 text-muted" aria-hidden /><input className="input !pl-9" type="search" placeholder="Find E5, statement, policy" value={term} onChange={(e) => setTerm(e.target.value)} /></label>
      <div role="group" aria-label="Which documents" className="my-3 flex flex-wrap gap-1.5">{KINDS.map(([k, text]) => <Btn key={k} aria-pressed={kind === k} className={kind === k ? "!bg-[var(--select)]" : ""} onClick={() => setKind(k)}>{text}</Btn>)}</div>
      <Load q={file.register}>{(r) => {
        const used = (ref: string) => passages.filter((c) => c.reference === ref);
        const rows = (r.rows ?? []).filter((x) => x.evidence && (kind === "all" || (kind === "policy" ? x.classification === "policy" : used(x.reference).length > 0)) && `${x.reference} ${x.title} ${label(x.classification)}`.toLowerCase().includes(near));
        return (
          <>
            {r.coverage && !r.coverage.complete && <div className="mb-3"><Note>{r.coverage.summary}. What was not read is not in the script.</Note></div>}
            {(r.policy_warnings ?? []).map((x) => <div key={x} className="mb-3"><Note>{x}</Note></div>)}
            <p role="status" className="text-[13px] text-muted">{plural(rows.length, "document")}</p>
            <ul className="rows">{rows.map((x) => (
              <li key={x.id} className="py-3"><p className="flex items-baseline gap-2"><span className="font-mono text-[13px] font-medium text-accent">{x.reference}</span><span className="min-w-0 break-words font-medium">{x.title}</span></p>
                <p className="text-[13px] text-muted">{[x.classification !== "unclassified" && label(x.classification), x.pages && plural(x.pages, "page"), x.policy_version && `version ${x.policy_version}`, x.applies_from && `from ${date(x.applies_from)}`].filter(Boolean).join(", ")}</p>
                {x.classification === "policy" && x.applicability !== "applies" && <p className="text-[13px] text-warn">{{ not_checked: "You have not confirmed that this version applied at the time", does_not_apply: "You marked this as not applying", uncertain: "You marked it as uncertain whether this applied" }[x.applicability]}</p>}
                {x.reason && <p className="text-[13px] text-warn">{x.reason}</p>}
                {used(x.reference).length > 0 && <p className="mt-1.5 flex flex-wrap gap-1.5">{used(x.reference).map((c) => <button key={c.id} className="cite !font-sans" aria-pressed={shown === c.id} aria-label={`${x.reference}, ${c.where || "whole document"}${c.quote ? `: ${c.quote.slice(0, 80)}` : ""}`} title={c.quote} onClick={() => cite(c.id)}>{c.where || "Whole document"}</button>)}</p>}
                {x.version_id && <button className="mt-1 min-h-6 text-[13px] text-accent hover:underline" aria-expanded={open === x.id} aria-label={`${open === x.id ? "Close the text" : "Read the whole text"} of ${x.reference}`} onClick={() => setOpen(open === x.id ? null : x.id)}>{open === x.id ? "Close the text" : "Read the whole text"}</button>}
                {open === x.id && x.version_id && <div className="mt-2 max-h-[60vh] overflow-y-auto rounded border border-line bg-surface p-3" tabIndex={0} role="group" aria-label={`Text of ${x.reference}`}><SourcePreview stay full versionId={x.version_id} /></div>}</li>
            ))}</ul>
            {!rows.length && <p className="mt-2 text-muted">{near || kind !== "all" ? "No document of this case matches." : "No documents are in the register of this case."}</p>}
          </>
        );
      }}</Load>
    </div>
  );
}

// --- What if -------------------------------------------------------------------------------------------------------
/** Standard wording, the same for every hearing. Not made by AI, not advice, and never a statement that the law requires something. */
const SITUATIONS: [string, string, string][] = [
  ["They ask for a break", "Of course. Let us take a break. We will start again at the time we agree now, and please do not discuss this hearing with anybody who may be a witness.", "Choose Adjourn under Script. When you start again, say the time and who is present."],
  ["They are upset or unwell", "There is no hurry. Would you like a break, or would you prefer to stop for today?", "Do not press for an answer. Note what you offered and what they chose. Consider whether another date or an adjustment is needed."],
  ["The companion answers for them", "You are welcome to speak on their behalf and to confer with them. I do need to hear the answer to this question from them.", "Offer a short break so that they can talk in private."],
  ["New evidence is brought up", "Thank you. I have not seen this before. Please tell me what it is, where it comes from and why it matters.", "Note it, and ask for a copy. Consider adjourning so that everybody has time to read it."],
  ["A new allegation comes up", "That is not one of the matters in the invitation, so I will not deal with it today.", "Note it and go back to the matters in the invitation. Take advice on whether it needs a separate step."],
  ["Somebody objects to you or to the process", "Thank you for telling me. Please explain your concern, and I will note it.", "Write down the words. Do not argue the point. If it could affect your independence or the fairness of the hearing, adjourn and take advice."],
  ["They do not want to answer", "You do not have to answer. I would like to give you the chance to, because I can only consider what I have been told.", "Ask once more in other words, then move on. Note the question, and that no answer was given."],
  ["They mention their health, or say they were treated unfairly", "Thank you for telling me. I will note that, and I will consider what needs to happen next. Is there anything you need today so that you can take part?", "It may need a separate process, or an adjustment. Consider a break, and take advice before you go on if you are not sure."],
  ["The call drops or somebody leaves", "We have lost somebody from the call. I am pausing until everybody is back.", "Note the time. When they return, say what was being discussed and ask the last question again."],
  ["You think that somebody is recording", "Before we go on: is anybody recording this meeting?", "Note the answer. Check what was agreed and what the policy says before you continue."],
  ["They ask what the outcome will be", "I have not made a decision. I will consider everything that was said today before I do.", "Do not suggest which way you are leaning. Say when and how they can expect to hear."],
];
export const WhatIf = () => (
  <div className="aid"><h2>If something happens</h2><p className="text-[13px] text-muted">General wording to adapt, the same for every hearing. It is not legal advice. Your policy and the facts come first.</p>
    <div className="mt-2">{SITUATIONS.map(([when, say, then]) => (
      <details key={when} name="what-if"><summary>{when}</summary><div className="script pb-3"><div className="script-block" data-type="say"><p className="script-kind">You could say</p><p className="words">{say}</p></div><div className="script-block" data-type="prompt"><p className="script-kind">For you only</p><p className="words">{then}</p></div></div></details>
    ))}</div>
  </div>
);

// --- Notes ---------------------------------------------------------------------------------------------------------
export function NotesView({ m, open, place, go, more, text, setText }: { m: Meeting; open: boolean; place: Place | null; go: (block: string) => void; more: ReactNode; text: string; setText: (v: string) => void }) {
  const act = useAct();
  const back = (place?.order ?? []).filter((x) => { const k = place!.marks[x.b.id]; return k?.state === "flagged" || k?.state === "skipped" || k?.note; });
  const save = async () => {
    const line = `[${isoDay() === isoDay(m.starts_at) ? "" : `${date(new Date().toISOString())}, `}${time(new Date().toISOString())}] ${text.trim()}`;
    // The newest notes are read first, so that nothing written in the main window is lost.
    if (await act(async () => { const now = await get("/meetings/{id}", { id: m.id }); await patch("/meetings/{id}", { id: m.id }, { notes: now.notes ? `${now.notes}\n${line}` : line }, now.version); }, "Note saved")) setText("");
  };
  return (
    <div className="aid">
      <Part title="Notes">
        {open && <form className="mt-1" onSubmit={(e) => { e.preventDefault(); void save(); }}><textarea className="input" rows={3} aria-label="A note with the time" placeholder="Saved with the time" value={text} onChange={(e) => setText(e.target.value)} /><Btn type="submit" kind="primary" className="mt-2" disabled={!text.trim()}>Save note</Btn></form>}
        {m.notes ? <p className="mt-3 max-h-64 overflow-y-auto whitespace-pre-wrap" tabIndex={0} role="group" aria-label="Notes so far">{m.notes}</p> : <p className="mt-3 text-muted">No notes yet. They are kept with the meeting, and are optional.</p>}
      </Part>
      <Part title="To come back to">
        {back.length ? <ul className="rows">{back.map(({ b, section }) => { const k = place!.marks[b.id]; return (
          <li key={b.id} className="py-2.5"><p className="text-[13px] text-muted">{k.state && <span className={k.state === "flagged" ? "font-medium text-warn" : "font-medium"}>{label(k.state)}. </span>}{typeName(b.type)} in {section.title}</p><p>{b.text.length > 160 ? `${b.text.slice(0, 160)}…` : b.text}</p>{k.note && <p className="text-muted">Note: {k.note}</p>}<button className="min-h-6 text-[13px] text-accent hover:underline" aria-label={`Go to this part: ${b.text.slice(0, 60)}`} onClick={() => go(b.id)}>Go to this part</button></li>
        ); })}</ul> : <p className="text-muted">Parts of the script that you flag, skip or write a note on are listed here.</p>}
      </Part>
      <section aria-label="Bookmarks, your own questions and live transcript">{more}</section>
    </div>
  );
}

/** How long the hearing has run. Breaks are included, because Stratum keeps no time for them. */
export const since = (from: string, to: number) => duration(Math.max(0, Math.floor((to - Date.parse(from)) / 60_000)) * 60);
