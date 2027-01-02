import { Check } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link, NavLink, useNavigate, useParams } from "react-router-dom";
import { del, patch, post, type S } from "@/lib/api";
import { useClients, useGet, useSession } from "@/lib/data";
import { bytes, dateTime, label } from "@/lib/format";
import { useAiDone } from "@/ui/ai";
import { DraftCard, NewDraft } from "@/ui/approval";
import { Field, Form, FormBtn } from "@/ui/form";
import { Act, Dialog, Empty, Facts, Load, Note, PageHead, Section, Status } from "@/ui/kit";
import { Panes } from "@/ui/panes";
import { SUBTYPES, type MatterType } from "@/ui/records";

/** A message is assessed once somebody has decided what happens with it: a matter, a reply, or nothing more. Choosing its client alone does not count. */
const TO_ASSESS = ["new", "triaged"];
const ASSESSED = ["linked", "draft", "reviewed", "sent", "closed"];
const STAGE: Record<string, string> = { new: "New", triaged: "Started", linked: "In a matter", draft: "Reply being written", reviewed: "Reviewed", sent: "Replied", closed: "Closed" };
const VIEWS = { todo: ["To assess", TO_ASSESS], done: ["Assessed", ASSESSED], all: ["All", [...TO_ASSESS, ...ASSESSED]] } as const;
const Stage = ({ value }: { value: string }) => <Status value={value}>{STAGE[value] ?? label(value)}</Status>;
const waiting = { status: TO_ASSESS.join(","), q: "", limit: 100 };

export function Intake() {
  const { id } = useParams();
  const [view, setView] = useState<keyof typeof VIEWS>("todo");
  const [stage, setStage] = useState("");
  const [q, setQ] = useState("");
  const { canWrite } = useSession();
  const clients = useClients();
  const list = useGet("/intake", { status: stage || (view === "all" ? "" : VIEWS[view][1].join(",")), q, limit: 100 });
  const go = useNavigate();
  const thread = useGet("/intake/{id}/thread", { id }, { enabled: !!id });
  return (
    <Panes open={!!id} context={id && thread.data ? <Context t={thread.data} /> : undefined}
      list={
        <>
          <PageHead title="Intake" minor={!!id} actions={canWrite && <FormBtn text="Log a call" title="Log an enquiry" action="Log enquiry" creating initial={{ channel: "phone", urgency: "normal" }} fields={[{ name: "client_id", label: "Client", type: "client" }, { name: "channel", options: ["phone", "in_person", "other"], required: true }, { name: "subject", required: true }, { name: "participants", label: "People", type: "tags" }, { name: "urgency", options: ["unknown", "low", "normal", "high"], required: true }, { name: "note", label: "What was said", type: "textarea" }]}
            save={async ({ note, ...v }) => { const e = await post("/intake", undefined, v as never); if (note) await post("/intake/{id}/notes", { id: e.id }, { sender: v.participants?.[0] ?? "Caller", body_text: note }); go(`/intake/${e.id}`); }} />} />
          <div className="grid gap-3 border-b border-line px-4 pb-4"><input className="input" type="search" aria-label="Search intake" placeholder="Search subjects" value={q} onChange={(e) => setQ(e.target.value)} />
            <div role="group" aria-label="Which messages" className="views border-b border-line">{Object.entries(VIEWS).map(([k, [text]]) => <button key={k} type="button" className="view" aria-pressed={view === k} onClick={() => { setView(k as keyof typeof VIEWS); setStage(""); }}>{text}</button>)}</div>
            {view !== "todo" && <select className="input" aria-label="Status" value={stage} onChange={(e) => setStage(e.target.value)}><option value="">Every status</option>{VIEWS[view][1].map((s) => <option key={s} value={s}>{STAGE[s]}</option>)}</select>}</div>
          <Load q={list} empty={q || stage ? <Empty action={(view !== "all" || stage) && <button className="btn" onClick={() => { setView("all"); setStage(""); }}>Look in all messages</button>}>No messages match here.</Empty>
            : <Empty>{view === "todo" ? "Nothing is waiting to be assessed. Messages you have dealt with are under Assessed. New email appears here once Gmail is connected in Settings, or you can log a call." : view === "done" ? "Nothing has been assessed yet." : "No messages yet. Connect Gmail in Settings, or log a call."}</Empty>}>
            {({ items, next_cursor }) => <><nav aria-label="Messages">{items.map((e) => (
              <NavLink key={e.id} to={`/intake/${e.id}`} className="list-item">
                <span className="flex items-baseline justify-between gap-2"><span className={`truncate ${e.status === "new" ? "font-semibold" : ""}`}>{e.subject || "(no subject)"}</span></span>
                <span className="block truncate text-muted">{e.client_id ? clients.name(e.client_id) : "Client not confirmed"}</span>
                <span className="mt-0.5 flex flex-wrap items-center gap-x-3 text-[13px]"><span className="text-muted">{dateTime(e.last_message_at)}</span><Stage value={e.status} />{e.urgency === "high" && <Status value="uncertain">High urgency</Status>}</span>
              </NavLink>
            ))}</nav>{next_cursor && <p className="p-4 text-muted">These are the latest 100. Search to find older ones.</p>}</>}
          </Load>
        </>
      }>
      {!id ? <Empty>Choose a message on the left. You then say who it is from and what happens next, and it moves to Assessed.</Empty> : <Load q={thread}>{(t) => <Thread t={t} />}</Load>}
    </Panes>
  );
}

function Thread({ t }: { t: S["ThreadOut"] }) {
  const { canWrite } = useSession();
  const e = t.email;
  const lastIn = [...t.messages].reverse().find((m) => m.direction === "inbound");
  const files = t.attachments.filter((a) => a.source_version_id).map((a) => ({ id: a.source_version_id!, name: a.filename }));
  const reply = { recipients: lastIn ? [/<([^>]+)>/.exec(lastIn.sender)?.[1] ?? lastIn.sender].filter((x) => x.includes("@")) : [], subject: /^re:/i.test(e.subject) ? e.subject : `Re: ${e.subject}`, body: "" };
  const scope = { client_id: e.client_id!, email_id: e.id, matter_id: t.matters[0]?.id };
  const todo = TO_ASSESS.includes(e.status);
  const canReply = canWrite && e.channel === "gmail" && !!e.client_id && !t.drafts.some((d) => d.status !== "sent");
  return (
    <>
      <div className="px-6 pt-4 min-[900px]:hidden"><Link to="/intake">Back to all messages</Link></div>
      <PageHead title={e.subject || "(no subject)"} sub={<span className="flex flex-wrap gap-x-4"><span>{label(e.channel)}</span><Stage value={e.status} /></span>} />
      <div className="p-6 pt-2">
        {todo ? canWrite && <Assess t={t} reply={canReply && <NewDraft scope={scope} initial={reply} files={files} />} /> : <Assessed t={t} />}
        <ol className="mb-8 flex flex-col gap-4">
          {t.messages.map((m) => (
            <li key={m.id} className={`panel p-4 ${m.direction === "outbound" ? "ml-8" : "mr-8"}`}>
              <div className="mb-2 flex flex-wrap justify-between gap-2"><strong className="break-all">{m.sender}</strong><time className="text-muted" dateTime={m.received_at}>{dateTime(m.received_at)}</time></div>
              <div className="max-w-[72ch] whitespace-pre-wrap break-words">{m.body_text}</div>
              {t.attachments.some((a) => a.message_id === m.id) && <ul className="mt-3 flex flex-col gap-1">{t.attachments.filter((a) => a.message_id === m.id).map((a) => <li key={a.id}>{a.source_version_id ? <AttachmentLink a={a} /> : <span>{a.filename} <span className="text-muted">(filed once the client is confirmed)</span></span>}</li>)}</ul>}
            </li>
          ))}
          {!t.messages.length && <li className="text-muted">No messages are recorded in this thread. Add a note of the conversation.</li>}
        </ol>
        {canWrite && e.channel !== "gmail" && <FormBtn text="Add note" title="Add to this conversation" action="Add note" done="Note added" creating initial={{ sender: e.participants[0] }} fields={[{ name: "sender", label: "Who was speaking", required: true }, { name: "received_at", label: "When", type: "datetime" }, { name: "body_text", label: "What was said", type: "textarea", required: true }]} save={(v) => post("/intake/{id}/notes", { id: e.id }, v as never)} />}
        {((e.channel === "gmail" && !(todo && canWrite)) || t.drafts.length > 0) && (
          <Section title="Reply" className="mt-6">
            {!e.client_id ? <p className="text-muted">Confirm which client this belongs to before you reply.</p> : (
              <div className="flex flex-col items-start gap-4 [&>article]:w-full">
                {t.drafts.map((d) => <DraftCard key={d.id} draft={d} files={files} />)}
                {!todo && canReply && <NewDraft scope={scope} initial={reply} files={files} kind="primary" />}
              </div>
            )}
          </Section>
        )}
        {t.suggested_reply && e.client_id && canWrite && !t.drafts.length && (
          <Section title="Suggested reply"><Note>Written by AI from this thread only. It may be wrong. Check it before use.</Note><p className="my-3 max-w-[72ch] whitespace-pre-wrap">{t.suggested_reply}</p><NewDraft text="Use as draft" scope={{ ...scope, ai_generated: true }} initial={{ ...reply, body: t.suggested_reply }} files={files} /></Section>
        )}
      </div>
    </>
  );
}
function AttachmentLink({ a }: { a: S["AttachmentOut"] }) {
  const v = useGet("/source-versions/{id}", { id: a.source_version_id });
  return <span>{v.data ? <Link to={`/sources/${v.data.source.id}`}>{a.filename}</Link> : a.filename} <span className="text-muted">{bytes(a.size)}</span></span>;
}

/** The three things to settle for a message, in order, above its text. */
function Assess({ t, reply }: { t: S["ThreadOut"]; reply: ReactNode }) {
  const e = t.email;
  const clients = useClients();
  const reading = useAiDone("The local model is reading this thread");
  const matches = e.match_candidates as { client_id: string; name: string; basis: string }[];
  // A thread that came back because of a new message keeps what was decided before.
  const before = t.matters.length ? "linked" : t.drafts.some((d) => d.status !== "sent") ? "draft" : null;
  const settle = (status: string) => patch("/intake/{id}", { id: e.id }, { status: status as "closed" }, e.version);
  return (
    <section aria-label="Assess this message" className="panel mb-6 px-5 py-2">
      <ol className="rows">
        <Step n={1} done={!!e.client_id} title="Who is it from?">
          {e.client_id ? <p><Link to={`/clients/${e.client_id}`}>{clients.name(e.client_id)}</Link></p> : <>
            <p className="text-muted">{e.match_status === "ambiguous" ? "More than one client could match. Choose the right one." : e.match_status === "suggested" ? "This looks like a client you know. Confirm it, or choose another." : "No client matches the sender."}</p>
            {matches.map((c) => <Act key={c.client_id} run={() => setClient(e, c.client_id)} done="Client confirmed"><span className="text-left">{c.name}<span className="block text-[13px] font-normal text-muted">{c.basis}</span></span></Act>)}
          </>}
          {!t.matters.length && <ChooseClient e={e} />}
        </Step>
        <Step n={2} done={!!e.classification} title="What is it about?" note="Optional">
          {(e.classification || e.urgency !== "unknown") && <p>{[e.classification, e.urgency !== "unknown" && `${label(e.urgency)} urgency`].filter(Boolean).join(", ")}</p>}
          <EditDetails e={e} text={e.classification ? "Change" : "Set type and urgency"} />
          <Act kind="quiet" run={() => post("/intake/{id}/triage", { id: e.id })} done={reading}>Suggest type and reply</Act>
        </Step>
        <Step n={3} title="What happens next?">
          {before && <p className="w-full">{before === "linked" ? <>Already in {t.matters.map((m, i) => <span key={m.id}>{i > 0 && ", "}<Link to={`/matters/${m.id}`}>{m.title}</Link></span>)}.</> : "A reply is already being written below."}</p>}
          {before && <Act kind="primary" run={() => settle(before)} done="Assessed">Mark as assessed</Act>}
          {e.client_id ? <><MatterButtons t={t} primary={!before} />{reply}</> : <p className="w-full text-muted">Choose the client first. You can then create a matter or reply.</p>}
          {!before && <Act run={() => settle("closed")} done="Closed. It is now under Assessed">No action needed</Act>}
        </Step>
      </ol>
    </section>
  );
}
const Step = ({ n, title, note, done, children }: { n: number; title: string; note?: string; done?: boolean; children: ReactNode }) => (
  <li className="grid grid-cols-[24px_minmax(0,1fr)] gap-x-3 py-3">
    <span className={`mt-px grid size-6 place-items-center rounded-full border text-[13px] ${done ? "border-good text-good" : "border-[var(--control)]"}`}>{done ? <Check size={14} role="img" aria-label="Done" /> : n}</span>
    <div><h2 className="text-sm">{title}{note && <span className="ml-2 text-[13px] font-normal text-muted">{note}</span>}</h2><div className="mt-1 flex flex-wrap items-center gap-2">{children}</div></div>
  </li>
);

/** What was decided, the way back, and the next message that is waiting. */
function Assessed({ t }: { t: S["ThreadOut"] }) {
  const e = t.email;
  const { canWrite } = useSession();
  const next = useGet("/intake", waiting, { enabled: canWrite }).data?.items.find((x) => x.id !== e.id);
  if (!canWrite) return null;
  return (
    <section aria-label="Assessed" className="panel mb-6 flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-3">
      <p className="flex items-center gap-2"><Check size={16} className="text-good" aria-hidden />Assessed</p>
      <Act kind="quiet" run={() => patch("/intake/{id}", { id: e.id }, { status: "triaged" }, e.version)} done="Back under To assess">Assess again</Act>
      {next && <Link className="ml-auto min-w-0 truncate" to={`/intake/${next.id}`}>Next to assess: {next.subject || "(no subject)"}</Link>}
    </section>
  );
}

const setClient = (e: S["EmailDetail"], client_id: string) => post("/intake/{id}/client", { id: e.id }, { client_id }, e.version);
const ChooseClient = ({ e }: { e: S["EmailDetail"] }) => (
  <FormBtn kind={e.client_id ? "quiet" : undefined} text={e.client_id ? "Change client" : e.match_candidates.length ? "Choose another client" : "Choose client"} title="Which client is this?" action="Confirm client" done="Client confirmed" initial={{ client_id: e.client_id }} fields={[{ name: "client_id", label: "Client", type: "client", required: true }]} save={(v) => setClient(e, v.client_id)} />
);
const EditDetails = ({ e, text }: { e: S["EmailDetail"]; text: string }) => (
  <FormBtn archive={["/intake", e.id, e.version]} text={text} title="Edit details" action="Save details" done="Details saved" initial={e} fields={[{ name: "classification", label: "Type of enquiry" }, { name: "urgency", options: ["unknown", "low", "normal", "high"], required: true }]} save={(v) => patch("/intake/{id}", { id: e.id }, v, e.version)} />
);
function MatterButtons({ t, primary }: { t: S["ThreadOut"]; primary?: boolean }) {
  const e = t.email;
  const [converting, convert] = useState(false);
  return (
    <>
      <button className={`btn ${primary ? "btn-primary" : ""}`} onClick={() => convert(true)}>Create matter</button>
      <FormBtn text="Link to matter" title="Link to an existing matter" action="Link to matter" done="Linked" initial={{ client_id: e.client_id }} fields={[{ name: "matter_id", label: "Matter", type: "matter", required: true }]} save={(v) => post("/intake/{id}/matters/{matter_id}", { id: e.id, matter_id: v.matter_id })} />
      {converting && <Convert e={e} close={() => convert(false)} first={t.messages[0]?.body_text} />}
    </>
  );
}

/** Facts about the thread. Once it is assessed, later changes are made here too. */
function Context({ t }: { t: S["ThreadOut"] }) {
  const reading = useAiDone("The local model is reading this thread");
  const e = t.email;
  const { canWrite } = useSession();
  const clients = useClients();
  const later = canWrite && !TO_ASSESS.includes(e.status);
  return (
    <div className="px-4 pb-6 pt-2">
      <Section title={<span className="text-sm">Client</span>}>
        {e.client_id ? <p className="mb-2"><Link to={`/clients/${e.client_id}`}>{clients.name(e.client_id)}</Link></p> : <p className="mb-2 text-muted">Not confirmed.</p>}
        {later && !t.matters.length && <ChooseClient e={e} />}
      </Section>
      <Section title={<span className="text-sm">Details</span>}>
        <Facts rows={[["Type", e.classification], ["Basis", e.classification_basis], ["Urgency", label(e.urgency)], ["People", e.participants.join("\n")]]} />
        {e.duplicate_of_id && <p className="mt-2"><Link to={`/intake/${e.duplicate_of_id}`}>This may repeat an earlier thread</Link></p>}
        {later && <div className="mt-3 flex flex-wrap gap-2">
          <EditDetails e={e} text="Edit details" />
          <Act run={() => post("/intake/{id}/triage", { id: e.id })} done={reading}>Suggest type and reply</Act>
          {e.status !== "closed" && <Act run={() => patch("/intake/{id}", { id: e.id }, { status: "closed" }, e.version)} done="Thread closed">Close thread</Act>}
        </div>}
        {t.suggestion_job_id && <p className="mt-3"><Link to={`/ai/${t.suggestion_job_id}`}>See the AI suggestions</Link></p>}
      </Section>
      <Section title={<span className="text-sm">Matters</span>}>
        {t.matters.length ? <ul className="rows">{t.matters.map((m) => <li key={m.id} className="flex items-start justify-between gap-2 py-2"><span><Link to={`/matters/${m.id}`}>{m.title}</Link><span className="block font-mono text-[13px] text-muted">{m.reference}</span></span>{canWrite && <Act kind="quiet" aria-label={`Unlink ${m.title}`} run={() => del("/intake/{id}/matters/{matter_id}", { id: e.id, matter_id: m.id })} done="Unlinked">Unlink</Act>}</li>)}</ul> : <p className="text-muted">Not linked to a matter.</p>}
        {later && e.client_id && <div className="mt-3 flex flex-wrap gap-2"><MatterButtons t={t} /></div>}
      </Section>
    </div>
  );
}

function Convert({ e, close, first }: { e: S["EmailDetail"]; close: () => void; first?: string }) {
  const [type, setType] = useState<MatterType>("advisory");
  const go = useNavigate();
  return (
    <Dialog title="Create a matter from this thread" onClose={close}>
      <div className="mb-4"><Field def={{ name: "type", label: "Kind of work", required: true, options: ["advisory", "er_case", "assignment", "retained"] }} value={type} onChange={(v) => setType(v as MatterType)} /></div>
      <Form key={type} action="Create matter" onCancel={close} initial={{ title: e.subject, subtype: SUBTYPES[type][0] }} fields={[{ name: "subtype", label: "Subject area", options: SUBTYPES[type], required: true }, { name: "title", required: true }, { name: "summary", type: "textarea", rows: 3 }, ...(type === "advisory" ? [{ name: "question", label: "The question to answer", type: "textarea" as const, rows: 3, hint: first ? `They wrote: ${first.slice(0, 140)}…` : undefined }] : [])]}
        save={async (v) => { const r = await post("/intake/{id}/convert", { id: e.id }, { ...v, type } as never); go(`/matters/${r.matter.id}`); }} />
    </Dialog>
  );
}
