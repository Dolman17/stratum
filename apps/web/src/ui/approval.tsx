import { useState } from "react";
import { patch, post, type S } from "@/lib/api";
import { useAct, useGet, useSession, useToast } from "@/lib/data";
import { bytes, dateTime, label, money } from "@/lib/format";
import { FormBtn, type FieldDef } from "./form";
import { Act, Btn, Dialog, Facts, Load, Note, Status } from "./kit";

const ACTIONS: Record<string, { ask: string; go: string; done: string }> = {
  "email.send": { ask: "Send this email", go: "Send now", done: "Email queued for sending" }, "document.publish": { ask: "Publish this file to Dropbox", go: "Publish now", done: "Publishing" },
  "ai.disclose": { ask: "Send this text to an outside AI provider", go: "Send to provider", done: "Sent to the provider" }, "retention.purge": { ask: "Permanently remove these records", go: "Remove now", done: "Records removed" },
  "calendar.write": { ask: "Change your calendar", go: "Change it now", done: "Calendar change queued" },
  "calendar.sync": { ask: "Keep two calendars in step", go: "Start", done: "Synchronisation started" }, "calendar.remove_copies": { ask: "Delete these calendar copies", go: "Delete the copies now", done: "The copies are being deleted" },
  "hearing.claude": { ask: "Claude's review of one hearing", go: "", done: "" },
  "record.erase": { ask: "Permanently remove this record", go: "Remove now", done: "Permanently removed" },
};
export const actionName = (a: string) => ACTIONS[a]?.ask ?? label(a.replace(".", " "));

function Value({ v }: { v: unknown }) {
  if (Array.isArray(v)) return v.length ? <ul className="list-disc pl-5">{v.map((x, i) => <li key={i}><Value v={x} /></li>)}</ul> : <>None</>;
  if (v && typeof v === "object") return <>{Object.entries(v).map(([k, x]) => <span key={k} className="block"><span className="text-muted">{label(k)}: </span>{k === "size" && typeof x === "number" ? bytes(x) : <Value v={x} />}</span>)}</>;
  return <>{typeof v === "boolean" ? (v ? "Yes" : "No") : v === null || v === "" ? "None" : String(v)}</>;
}

/** Shows exactly what will leave Stratum. Approval covers this content only, and works once. */
export function ApprovalCard({ approval: a, close, onDone }: { approval: S["ApprovalDetail"]; close?: () => void; onDone?: () => void }) {
  const { owner } = useSession();
  const act = useAct();
  const live = a.status === "pending" || a.status === "approved";
  const words = ACTIONS[a.action];
  return (
    <article className="panel p-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2"><h3>{actionName(a.action)}</h3><Status value={a.status} /></div>
      <Facts rows={Object.entries(a.summary).map(([k, v]) => [label(k), typeof v === "string" && v.length > 200 ? <div key={k} className="max-h-72 overflow-y-auto whitespace-pre-wrap rounded border border-line p-3" tabIndex={0} role="group" aria-label={label(k)}>{v}</div> : /cost/.test(k) ? money(v as string) : <Value v={v} />] as const)} />
      <p className="mt-3 text-muted">{live ? `Expires ${dateTime(a.expires_at)}. ` : ""}Content fingerprint <span className="font-mono text-xs">{a.payload_hash.slice(0, 16)}</span></p>
      {a.status === "pending" && (owner ? (
        <div className="mt-4 flex flex-wrap gap-2">
          <Btn kind="primary" onClick={async () => { if (await act(async () => { await post("/approvals/{id}/decide", { id: a.id }, { approve: true, payload_hash: a.payload_hash }); await post("/approvals/{id}/execute", { id: a.id }); }, words?.done)) { close?.(); onDone?.(); } }}>Approve and {words?.go.toLowerCase().replace(" now", "") ?? "continue"}</Btn>
          <Act run={() => post("/approvals/{id}/decide", { id: a.id }, { approve: true, payload_hash: a.payload_hash })} done="Approved">Approve only</Act>
          <Act kind="danger" run={() => post("/approvals/{id}/decide", { id: a.id }, { approve: false, payload_hash: a.payload_hash }).then(close)} done="Rejected">Reject</Act>
        </div>
      ) : <p className="mt-3">The owner decides this request.</p>)}
      {a.status === "approved" && a.action === "hearing.claude" && <p className="mt-3 text-muted">Given with the hearing, and used when its script is prepared. You can withdraw it on the meeting, under Prepare.</p>}
      {a.status === "approved" && a.action !== "hearing.claude" && owner && <Act kind="primary" className="mt-4" run={() => post("/approvals/{id}/execute", { id: a.id }).then(close)} done={words?.done}>{words?.go ?? "Continue"}</Act>}
    </article>
  );
}

const draftFields = (files: { id: string; name: string }[]): FieldDef[] => [
  { name: "recipients", label: "To", type: "tags", required: true, hint: "Separate addresses with commas." }, { name: "cc", label: "Cc", type: "tags" }, { name: "subject", required: true }, { name: "body", label: "Message", type: "textarea", rows: 12, required: true },
  ...files.map((f) => ({ name: `file:${f.id}`, label: `Attach ${f.name}`, type: "check" as const })),
];
const unpack = ({ ...v }: Record<string, unknown>) => {
  const ids = Object.keys(v).filter((k) => k.startsWith("file:") && v[k]).map((k) => k.slice(5));
  for (const k of Object.keys(v)) if (k.startsWith("file:")) delete v[k];
  return { ...v, attachment_version_ids: ids };
};

export function NewDraft({ scope, initial, text = "Write reply", files = [], kind }: { scope: { client_id: string; matter_id?: string | null; email_id?: string; advice_id?: string; ai_generated?: boolean }; initial: Record<string, unknown>; text?: string; files?: { id: string; name: string }[]; kind?: "primary" }) {
  return <FormBtn kind={kind} wide text={text} title="Email draft" action="Save draft" done="Draft saved" creating initial={initial} fields={draftFields(files)} save={(v) => post("/drafts", undefined, { ...unpack(v), ...scope, matter_id: scope.matter_id ?? undefined } as never)} />;
}

export function DraftCard({ draft: d, files = [] }: { draft: S["DraftDetail"]; files?: { id: string; name: string }[] }) {
  const { owner, canWrite } = useSession();
  const [asked, setAsked] = useState(false);
  const toast = useToast();
  const approval = useGet("/approvals/{id}", { id: d.approval_id }, { enabled: !!d.approval_id && ["reviewed", "approved"].includes(d.status) });
  const editable = canWrite && !["sending", "sent", "uncertain"].includes(d.status);
  return (
    <article className="panel p-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2"><h3>{d.subject || "(no subject)"}</h3><Status value={d.status} /></div>
      <Facts rows={[["To", d.recipients.join(", ") || "Nobody yet"], !!d.cc.length && ["Cc", d.cc.join(", ")], !!d.attachment_version_ids.length && ["Attachments", files.filter((f) => d.attachment_version_ids.includes(f.id)).map((f) => f.name).join(", ") || String(d.attachment_version_ids.length)], !!d.sent_at && ["Sent", dateTime(d.sent_at)]]} />
      <div className="mt-3 max-w-[72ch] whitespace-pre-wrap">{d.body}</div>
      {d.ai_generated && <p className="mt-3 text-muted">Started from an AI suggestion. Check every statement before you send it.</p>}
      {d.status === "uncertain" && <div className="mt-4 flex flex-col items-start gap-3"><Note bad>Google did not confirm whether this email was sent. Look in your Gmail Sent folder before you do anything else.</Note>
        {owner && <div className="flex flex-wrap gap-2"><Act run={() => post("/drafts/{id}/resolve", { id: d.id }, { resend: false })} done="Checking with Gmail">Check with Gmail</Act><Act kind="danger" run={() => post("/drafts/{id}/resolve", { id: d.id }, { resend: true })} done="Sending again" confirm={{ title: "Send this email again?", text: "Only continue if you have looked in the Sent folder and the email is not there. Otherwise the recipient gets it twice.", action: "Send again" }}>It was not sent. Send again</Act></div>}</div>}
      {editable && d.status !== "reviewed" && d.status !== "approved" && (
        <div className="mt-4 flex flex-wrap gap-2">
          <Btn kind="primary" onClick={async () => { try { await post("/drafts/{id}/request-approval", { id: d.id }, undefined, d.version); setAsked(true); } catch (e) { toast((e as Error).message, true); } finally { await approval.refetch().catch(() => {}); } }}>Review and send</Btn>
          <FormBtn wide text="Edit" title="Edit draft" action="Save draft" done="Draft saved" initial={{ ...d, ...Object.fromEntries(d.attachment_version_ids.map((x) => [`file:${x}`, true])) }} fields={draftFields(files)} save={(v) => patch("/drafts/{id}", { id: d.id }, unpack(v) as never, d.version)} />
          <Act kind="quiet" run={() => post("/drafts/{id}/archive", { id: d.id }, undefined, d.version)} done="Draft removed">Remove draft</Act>
        </div>
      )}
      {(asked || approval.data) && d.approval_id && !["sent", "sending"].includes(d.status) && <div className="mt-4"><Load q={approval}>{(a) => <ApprovalCard approval={a} />}</Load>{editable && <FormBtn wide kind="quiet" text="Change the draft" title="Edit draft" action="Save draft" done="Draft saved. It needs approval again" intro="Any change cancels the approval." initial={d} fields={draftFields(files)} save={(v) => patch("/drafts/{id}", { id: d.id }, unpack(v) as never, d.version)} />}</div>}
    </article>
  );
}

/** Asks for permanent removal. The preview lists everything that goes, and nothing is removed until it is approved. */
export function EraseBtn({ kind, id, name, onDone }: { kind: string; id: string; name: string; onDone?: () => void }) {
  const act = useAct();
  const [approval, setApproval] = useState<S["ApprovalDetail"] | null>(null);
  return (<>
    <Btn kind="danger" aria-label={`Remove permanently: ${name}`} onClick={async () => { await act(async () => setApproval(await post("/ops/erase/request", undefined, { kind, id }))); }}>Remove permanently</Btn>
    {approval && <Dialog wide title="Approve permanent removal" onClose={() => setApproval(null)}>
      <p className="mb-4 max-w-[65ch]">This cannot be undone. Check the list before you approve it.</p>
      <ApprovalCard approval={approval} close={() => setApproval(null)} onDone={onDone} />
    </Dialog>}
  </>);
}
