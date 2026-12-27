import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { download, patch, post, raw, type S } from "@/lib/api";
import { explain, useAct, useClients, useGet, useSession } from "@/lib/data";
import { bytes, dateTime, label } from "@/lib/format";
import { useAiDone } from "@/ui/ai";
import { ApprovalCard } from "@/ui/approval";
import { Field, FormBtn } from "@/ui/form";
import { Act, Btn, Dialog, Load, Loading, Note, PageHead, Section, Status } from "@/ui/kit";
import { Panes } from "@/ui/panes";
import { RichText } from "@/ui/richtext";
import { DOC_TYPES, useTemplates } from "./documents";

export function DocumentEditor() {
  const { id } = useParams();
  const q = useGet("/documents/{id}/full", { id });
  return <Load q={q}>{(d) => <Editor key={d.current.id} d={d} />}</Load>;
}

function Editor({ d }: { d: S["DocumentFull"] }) {
  const checking = useAiDone("The local model is checking the text. See the AI workbench");
  const doc = d.document;
  const { canWrite, owner } = useSession();
  const clients = useClients();
  const act = useAct();
  const [content, setContent] = useState<object>(d.current.content);
  const [vars, setVars] = useState<Record<string, unknown>>(d.current.variables);
  const [view, setView] = useState<"edit" | "preview" | "compare">(d.word_template || !canWrite ? "preview" : "edit");
  const dirty = JSON.stringify(content) !== JSON.stringify(d.current.content) || JSON.stringify(vars) !== JSON.stringify(d.current.variables);
  useEffect(() => { if (!dirty) return; const warn = (e: BeforeUnloadEvent) => e.preventDefault(); window.addEventListener("beforeunload", warn); return () => window.removeEventListener("beforeunload", warn); }, [dirty]);
  const save = () => act(() => post("/documents/{id}/versions", { id: doc.id }, { content: d.word_template ? undefined : content, variables: vars } as never, doc.version), "Saved as a new version");
  const fields = d.fields as { name: string; label: string; required: boolean }[];
  return (
    <Panes contextName="Fields and approval" context={
      <div className="px-4 pb-6 pt-2">
        {fields.length > 0 && <Section title={<span className="text-sm">Fields</span>}><div className="flex flex-col gap-3">{fields.map((f) => <Field key={f.name} def={{ name: f.name, label: f.label || label(f.name), required: f.required }} value={vars[f.name]} error={d.missing.includes(f.name) && !vars[f.name] ? "Still empty" : undefined} onChange={(v) => setVars({ ...vars, [f.name]: v })} />)}</div>{canWrite && <Btn className="mt-3" disabled={!dirty} onClick={save}>Save fields</Btn>}</Section>}
        <Status_ d={d} dirty={dirty} />
        <Exports d={d} />
        <Versions d={d} owner={owner} />
        {canWrite && <FormBtn text="Rename or archive" title="Document details" action="Save details" done="Details saved" archive={["/documents", doc.id, doc.version]} initial={doc} fields={[{ name: "title", required: true }, { name: "doc_type", label: "Type", options: DOC_TYPES, required: true }]} save={(v) => patch("/documents/{id}", { id: doc.id }, v, doc.version)} />}
      </div>
    }>
      <PageHead title={doc.title} sub={<span className="flex flex-wrap gap-x-4"><Link to={`/clients/${doc.client_id}`}>{clients.name(doc.client_id)}</Link>{doc.matter_id && <Link to={`/matters/${doc.matter_id}?tab=documents`}>Open matter</Link>}<span>Version {doc.current_number}</span><Status value={doc.status} /></span>} />
      <div className="px-6 pb-8">
        <div className="sticky top-0 z-10 mb-4 flex flex-wrap items-center gap-2 bg-canvas py-2 pr-44 min-[1240px]:pr-0">
          <div role="group" aria-label="View" className="flex gap-1">{(["edit", "preview", "compare"] as const).filter((v) => v !== "edit" || (!d.word_template && canWrite)).map((v) => <Btn key={v} aria-pressed={view === v} className={view === v ? "!bg-raised" : ""} onClick={() => setView(v)}>{{ edit: "Edit", preview: "Page preview", compare: "Compare versions" }[v]}</Btn>)}</div>
          {canWrite && <Btn kind="primary" disabled={!dirty} onClick={save}>Save version</Btn>}
          {dirty && <span className="text-warn">Changes not saved</span>}
          {canWrite && <Act kind="quiet" disabled={dirty} run={() => post("/documents/{id}/check", { id: doc.id })} done={checking}>Check consistency</Act>}
        </div>
        {d.current.ai_generated && <div className="mb-4"><Note>This version contains AI-written text. It stays a draft until a person has reviewed and approved it.</Note></div>}
        {d.word_template && <div className="mb-4"><Note>This document uses a Word template, so its layout is fixed. Fill in the fields, then check the page preview.</Note></div>}
        {view === "edit" && <RichText page value={content} onChange={setContent} label={`Text of ${doc.title}`} />}
        {view === "preview" && (dirty ? <Note>Save your changes first. The preview shows the last saved version.</Note> : <Preview id={doc.id} />)}
        {view === "compare" && <Compare id={doc.id} last={doc.current_number} />}
      </div>
    </Panes>
  );
}

function Preview({ id }: { id: string }) {
  const [src, set] = useState<string>();
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    let url = "";
    let gone = false;
    raw("GET", "/documents/{id}/preview.pdf", { params: { id }, headers: { Accept: "application/pdf" } }).then((r) => r.blob()).then((b) => { if (!gone) { url = URL.createObjectURL(b); set(url); } }, (e) => !gone && setError(e));
    return () => { gone = true; if (url) URL.revokeObjectURL(url); };
  }, [id]);
  if (error) return <Note bad>{explain(error)}</Note>;
  return src ? <iframe title="Page preview" src={src} className="h-[calc(100dvh-230px)] w-full rounded border border-line bg-white" /> : <Loading what="Making the pages" />;
}

type Row = { op: string; text?: string; parts?: { op: string; text: string }[] };
function Compare({ id, last }: { id: string; last: number }) {
  const [before, setBefore] = useState(Math.max(1, last - 1));
  const [after, setAfter] = useState(last);
  const q = useGet("/documents/{id}/compare", { id, before, after });
  const pick = (name: string, v: number, set: (n: number) => void) => <label className="flex items-center gap-2">{name}<select className="input !w-auto" value={v} onChange={(e) => set(Number(e.target.value))}>{Array.from({ length: last }, (_, i) => <option key={i} value={i + 1}>Version {i + 1}</option>)}</select></label>;
  return (
    <>
      <div className="mb-4 flex flex-wrap items-center gap-4">{pick("From", before, setBefore)}{pick("To", after, setAfter)}<span><ins className="bg-[var(--select)]">Added</ins> <del className="text-bad">Removed</del></span></div>
      <Load q={q}>{(rows) => <Diff rows={rows as Row[]} />}</Load>
    </>
  );
}
export const Diff = ({ rows }: { rows: Row[] }) => (
  <div className="prose panel max-w-[82ch] p-6">{rows.map((r, i) => <p key={i} className="!mb-2 whitespace-pre-wrap">{(r.parts ?? [{ op: r.op, text: r.text ?? "" }]).map((p, n) => (p.op === "added" ? <ins key={n} className="bg-[var(--select)]">{p.text}</ins> : p.op === "removed" ? <del key={n} className="text-bad">{p.text}</del> : <span key={n}>{p.text}</span>))}</p>)}</div>
);

function Status_({ d, dirty }: { d: S["DocumentFull"]; dirty: boolean }) {
  const { owner, canWrite } = useSession();
  const doc = d.document;
  const templates = useTemplates();
  const waiting = [...(!d.template_approved ? ["Choose an approved template"] : []), ...(d.missing.length ? [`Fill in ${d.missing.length} empty ${d.missing.length === 1 ? "field" : "fields"}`] : []), ...(/\[TO CONFIRM/.test(d.current.text) ? ["Replace every [TO CONFIRM] in the text"] : []), ...(doc.status === "draft" ? ["Mark it as reviewed"] : [])];
  const done = ["approved", "exported", "published"].includes(doc.status);
  return (
    <Section title={<span className="text-sm">Approval</span>}>
      {done ? <Status value="approved">Version {doc.approved_number} approved {dateTime(doc.approved_at)}</Status> : waiting.length ? <><p className="mb-1 text-muted">Before approval:</p><ul className="space-y-1">{waiting.map((w) => <li key={w}><Status value="missing"><span className="whitespace-normal">{w}</span></Status></li>)}</ul></> : <Status value="ready">Ready for approval</Status>}
      <div className="mt-3 flex flex-wrap gap-2">
        {canWrite && doc.status === "draft" && <Act disabled={dirty} run={() => post("/documents/{id}/review", { id: doc.id }, undefined, doc.version)} done="Marked as reviewed">Mark reviewed</Act>}
        {owner && doc.status === "reviewed" && <Act kind="primary" disabled={dirty} run={() => post("/documents/{id}/approve", { id: doc.id }, undefined, doc.version)} done="Document approved" confirm={{ title: "Approve this document?", text: `You approve version ${doc.current_number} as the final text. Any later edit returns the document to draft.`, action: "Approve document" }}>Approve document</Act>}
        {canWrite && !d.template_approved && <FormBtn text="Choose template" title="Choose the template" action="Use template" done="Template set" intro="Your text is kept." fields={[{ name: "template", options: templates.map((t) => [t.id, t.name] as const), required: true }]} save={async (v) => { const { get } = await import("@/lib/api"); const ok = (await get("/templates/{id}/versions", { id: v.template })).find((x) => x.status === "approved"); if (!ok) throw new Error("That template has no approved version"); return post("/documents/{id}/template", { id: doc.id }, { template_version_id: ok.id }, doc.version); }} />}
      </div>
    </Section>
  );
}

function Exports({ d }: { d: S["DocumentFull"] }) {
  const { canWrite } = useSession();
  const act = useAct();
  const q = useGet("/documents/{id}/exports", { id: d.document.id });
  const [approval, setApproval] = useState<S["ApprovalDetail"] | null>(null);
  const roots = useGet("/folder-roots", { client_id: d.document.client_id, limit: 20 }).data?.items.filter((r) => r.writeback_allowed) ?? [];
  const final = ["approved", "exported", "published"].includes(d.document.status);
  return (
    <Section title={<span className="text-sm">Export</span>}>
      {!final && <p className="mb-2 text-muted">Until approval, exports carry a draft watermark.</p>}
      {canWrite && <div className="mb-2 flex gap-2">{(["docx", "pdf"] as const).map((format) => <Act key={format} run={async () => { const e = await post("/documents/{id}/exports", { id: d.document.id }, { format }); await download("/exports/{id}/file", { id: e.id }, `document.${format}`); }} done="Exported">Export {format === "docx" ? "Word" : "PDF"}</Act>)}</div>}
      {!!q.data?.length && <ul className="rows">{q.data.map((e) => <li key={e.id} className="py-2"><p>{e.format === "docx" ? "Word" : "PDF"}{e.watermark && ", draft"} <span className="text-muted">{bytes(e.size)}, {dateTime(e.created_at)}</span></p>{e.published_path && <p className="break-all text-muted">Published to {e.published_path}</p>}
        <span className="flex flex-wrap"><Btn kind="quiet" onClick={() => act(() => download("/exports/{id}/file", { id: e.id }))}>Download</Btn>{canWrite && !e.watermark && !e.published_path && (roots.length > 0 ? <FormBtn kind="quiet" text="Publish to Dropbox" title="Publish to Dropbox" action="Ask for approval" intro="Nothing is written until you approve the exact file and place." initial={{ path: `${roots[0].path}/${d.document.title.replace(/[\\/:*?"<>|]/g, "")}.${e.format}` }} fields={[{ name: "path", label: "Save as", required: true, hint: `Below ${roots.map((r) => r.path).join(" or ")}. An existing file is never overwritten.` }]} save={async (v) => setApproval(await post("/exports/{id}/request-publish", { id: e.id }, { path: v.path }))} /> : <span className="self-center text-muted">To publish, allow a Dropbox folder on the client's page.</span>)}</span></li>)}</ul>}
      {approval && <Dialog wide title="Approve publishing" onClose={() => setApproval(null)}><ApprovalCard approval={approval} close={() => setApproval(null)} /></Dialog>}
    </Section>
  );
}

function Versions({ d }: { d: S["DocumentFull"]; owner: boolean }) {
  const q = useGet("/documents/{id}/versions", { id: d.document.id });
  const { canWrite } = useSession();
  return <Section title={<span className="text-sm">Versions</span>}><Load q={q}>{(rows) => <ul className="rows">{rows.map((v) => <li key={v.id} className="flex items-start justify-between gap-2 py-1.5"><span>Version {v.number}{v.ai_generated && ", AI text"}<span className="block text-muted">{dateTime(v.created_at)}{v.note && `, ${v.note}`}</span></span>{canWrite && v.number !== d.document.current_number && <Act kind="quiet" run={() => post("/documents/{id}/versions", { id: d.document.id }, { content: v.content, variables: v.variables, note: `Restored from version ${v.number}`, ai_generated: v.ai_generated } as never, d.document.version)} done={`Version ${v.number} restored as a new version`}>Restore</Act>}</li>)}</ul>}</Load></Section>;
}
