import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { patch, post, upload, type Params, type S } from "@/lib/api";
import { useAct, useClients, useGet, useSession } from "@/lib/data";
import { dateTime, label } from "@/lib/format";
import { Field, FormBtn, type FieldDef } from "@/ui/form";
import { Act, Btn, Dialog, Empty, Facts, Load, Note, Page, Status, Tabs } from "@/ui/kit";
import { SourceTable, UploadSource, SOURCE_KINDS } from "./source";
import { RichText } from "@/ui/richtext";

export const DOC_TYPES = ["letter", "report", "policy", "minutes", "investigation_report", "outcome_letter", "invitation", "settlement_agreement", "note"] as const;

export function useTemplates() {
  const q = useGet("/templates", { limit: 200 });
  return q.data?.items ?? [];
}
export function NewDocument({ clientId, matterId, kind }: { clientId?: string; matterId?: string; kind?: "primary" }) {
  const go = useNavigate();
  const templates = useTemplates().filter((t) => !clientId || !t.client_id || t.client_id === clientId);
  const { get } = { get: async (id: string) => (await import("@/lib/api")).get("/templates/{id}/versions", { id }) };
  return <FormBtn kind={kind} text="New document" title="New document" action="Create document" creating initial={{ client_id: clientId, doc_type: "letter" }}
    fields={[...(clientId ? [] : [{ name: "client_id", label: "Client", type: "client" as const, required: true }]), ...(matterId ? [] : [{ name: "matter_id", label: "Matter", type: "matter" as const }]), { name: "title", required: true }, { name: "doc_type", label: "Type", options: DOC_TYPES, required: true }, { name: "template", options: templates.map((t) => [t.id, `${t.name}${t.needs_review ? " (law has changed: review first)" : ""}`] as const), hint: "A final document needs an approved template. You can add one later." }]}
    save={async ({ template, ...v }) => {
      const approved = template ? (await get(template)).find((x) => x.status === "approved") : undefined;
      if (template && !approved) throw new Error("That template has no approved version. Approve one in Documents, Templates");
      const d = await post("/documents", undefined, { client_id: clientId, matter_id: matterId, ...v, template_version_id: approved?.id } as never);
      go(`/documents/${d.document.id}`);
    }} />;
}

export function DocumentTable({ params, empty }: { params: Params; empty: string }) {
  const q = useGet("/documents", params);
  const clients = useClients();
  return <Load q={q} empty={<Empty>{empty}</Empty>}>{({ items }) => (
    <div className="overflow-x-auto"><table className="table min-w-[560px]"><thead><tr><th scope="col">Document</th>{!params.matter_id && <th scope="col">Client</th>}<th scope="col">Type</th><th scope="col">Status</th><th scope="col">Changed</th></tr></thead><tbody>{items.map((d) => (
      <tr key={d.id}><td><Link className="font-medium" to={`/documents/${d.id}`}>{d.title}</Link><span className="block text-muted">Version {d.current_number}{d.approved_number && `, version ${d.approved_number} approved`}</span></td>{!params.matter_id && <td>{clients.name(d.client_id)}</td>}<td>{label(d.doc_type)}</td><td><Status value={d.status} /></td><td className="whitespace-nowrap text-muted">{dateTime(d.updated_at)}</td></tr>
    ))}</tbody></table></div>
  )}</Load>;
}

export function Documents() {
  const [tab, setTab] = useState<"documents" | "sources" | "search" | "templates">("documents");
  const { canWrite, owner } = useSession();
  const clients = useClients();
  const [f, set] = useState({ q: "", client_id: "", status: "", kind: "" });
  const change = (k: string) => (v: unknown) => set((x) => ({ ...x, [k]: v }));
  return (
    <>
      <Page title="Documents" actions={canWrite && (tab === "sources" ? <UploadSource /> : tab === "documents" ? <NewDocument kind="primary" /> : tab === "templates" && owner ? <NewTemplate /> : null)}>
        <div className="-mx-6 -mt-6 mb-5"><Tabs name="Documents" value={tab} onChange={setTab} tabs={[["documents", "Documents"], ["sources", "Sources"], ["search", "Search inside files"], ["templates", "Templates"]]} /></div>
        {(tab === "documents" || tab === "sources") && <>
          <div className="mb-4 grid max-w-4xl gap-3 sm:grid-cols-3">
            <Field def={{ name: "q", label: "Search titles", required: true }} value={f.q} onChange={change("q")} />
            <div><label className="mb-1 block font-medium" htmlFor="d-client">Client</label><select id="d-client" className="input" value={f.client_id} onChange={(e) => change("client_id")(e.target.value)}><option value="">Every client</option>{clients.items.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></div>
            {tab === "documents" ? <Field def={{ name: "status", none: "Every status", options: ["draft", "reviewed", "approved", "exported", "published"] }} value={f.status} onChange={change("status")} /> : <Field def={{ name: "kind", none: "Every kind", options: SOURCE_KINDS }} value={f.kind} onChange={change("kind")} />}
          </div>
          {tab === "documents" ? <DocumentTable params={{ q: f.q, client_id: f.client_id, status: f.status, limit: 100 }} empty="No documents match. Create one from an approved template." /> : <SourceTable params={{ q: f.q, client_id: f.client_id, kind: f.kind, limit: 100 }} empty="No sources match. Upload a file, or connect Dropbox or Gmail in Settings." />}
        </>}
        {tab === "search" && <SearchInside />}
        {tab === "templates" && <Templates />}
      </Page>
    </>
  );
}

function SearchInside() {
  const [v, set] = useState({ client_id: "", matter_id: "", q: "" });
  const [asked, ask] = useState<typeof v | null>(null);
  const q = useGet("/sources/search", asked ?? {}, { enabled: !!asked });
  return (
    <>
      <p className="mb-4 max-w-[70ch] text-muted">Searches the text of one client's files at a time, so that results never mix clients.</p>
      <form className="mb-6 grid max-w-4xl items-end gap-3 md:grid-cols-[1fr_1fr_2fr_auto]" onSubmit={(e) => { e.preventDefault(); if (v.client_id && v.q.trim()) ask({ ...v }); }}>
        <Field def={{ name: "client_id", label: "Client", type: "client", required: true }} value={v.client_id} onChange={(x) => set({ ...v, client_id: x as string, matter_id: "" })} />
        <Field def={{ name: "matter_id", label: "Matter", type: "matter" }} values={v} value={v.matter_id} onChange={(x) => set({ ...v, matter_id: x as string })} />
        <Field def={{ name: "q", label: "Words or question", required: true }} value={v.q} onChange={(x) => set({ ...v, q: x as string })} />
        <Btn kind="primary" type="submit" disabled={!v.client_id || !v.q.trim()}>Search files</Btn>
      </form>
      {asked && <Load q={q} empty={<Empty>No passage matches. Try other words, or check that the file's text has been read.</Empty>}>{(r) => (<>
        <p className="mb-2 text-muted">{r.mode === "hybrid" ? "Found by words and by meaning." : "Found by words only. Search by meaning needs the local embedding model."}</p>
        <ol className="rows max-w-4xl">{r.items.map((h, i) => <li key={i} className="py-4"><Link className="font-medium" to={`/sources/${h.source_id}?version=${h.source_version_id}`}>{h.title}</Link><span className="text-muted">, version {h.version_number}{typeof h.locator.page === "number" && `, page ${h.locator.page}`}</span><p className="prose !text-[15px] mt-1 line-clamp-4 whitespace-pre-wrap">{h.text}</p></li>)}</ol>
      </>)}</Load>}
    </>
  );
}

const templateFields = (legal: S["LegalSourceOut"][]): FieldDef[] => [{ name: "name", required: true }, { name: "doc_type", label: "Type", options: DOC_TYPES, required: true }, { name: "client_id", label: "Only for this client", type: "client" }, ...legal.map((l) => ({ name: `law:${l.id}`, label: `Depends on ${l.title}`, type: "check" as const }))];
const packLaw = (v: Record<string, unknown>) => { const out: Record<string, unknown> = {}, legal: string[] = []; for (const [k, x] of Object.entries(v)) if (k.startsWith("law:")) { if (x) legal.push(k.slice(4)); } else out[k] = x; return { ...out, legal_source_ids: legal }; };
function NewTemplate() {
  const legal = useGet("/legal-sources", { limit: 200 }).data?.items ?? [];
  return <FormBtn kind="primary" text="New template" title="New template" action="Create template" done="Template created. Add its first version" creating initial={{ doc_type: "letter" }} fields={templateFields(legal)} save={(v) => post("/templates", undefined, packLaw(v) as never)} />;
}

function EditTemplate({ t }: { t: S["TemplateOut"] }) {
  const legal = useGet("/legal-sources", { limit: 200 }).data?.items ?? [];
  return <FormBtn text="Edit" aria-label={`Edit ${t.name}`} title="Edit template" action="Save template" done="Template saved" archive={["/templates", t.id, t.version]} initial={{ ...t, ...Object.fromEntries(t.legal_source_ids.map((x) => [`law:${x}`, true])) }} fields={templateFields(legal).filter((f) => f.name !== "client_id")} save={(v) => patch("/templates/{id}", { id: t.id }, packLaw(v) as never, t.version)} />;
}

function Templates() {
  const { owner } = useSession();
  const q = useGet("/templates", { limit: 200 });
  const [open, set] = useState<S["TemplateOut"] | null>(null);
  const clients = useClients();
  return (
    <>
      <Load q={q} empty={<Empty>No templates yet. Final documents can only be made from a template that the owner has approved.</Empty>}>{({ items }) => <ul className="rows max-w-4xl">{items.map((t) => <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5"><div><p className="font-medium">{t.name}</p><p className="text-muted">{label(t.doc_type)}, {t.client_id ? clients.name(t.client_id) : "every client"}</p>{t.needs_review && <Status value="needs_review">A law it depends on has changed. Review it</Status>}</div><span className="flex gap-2">{owner && <EditTemplate t={t} />}<Btn onClick={() => set(t)}>Open versions</Btn></span></li>)}</ul>}</Load>
      {open && <TemplateDialog t={open} close={() => set(null)} />}
    </>
  );
}

function TemplateDialog({ t, close }: { t: S["TemplateOut"]; close: () => void }) {
  const { owner } = useSession();
  const act = useAct();
  const q = useGet("/templates/{id}/versions", { id: t.id });
  const [draft, setDraft] = useState<object | null>(null);
  return (
    <Dialog wide title={t.name} onClose={close}>
      {draft ? (
        <>
          <p className="mb-3 text-muted">Put fields in double braces, for example {"{{ employee_name }}"}. Each field becomes a box to fill in.</p>
          <RichText value={draft} onChange={setDraft} label="Template text" />
          <div className="mt-4 flex justify-end gap-2"><Btn onClick={() => setDraft(null)}>Cancel</Btn><Btn kind="primary" onClick={async () => { if (await act(() => post("/templates/{id}/versions", { id: t.id }, { content: draft, variables: [] } as never), "New template version saved")) setDraft(null); }}>Save version</Btn></div>
        </>
      ) : (
        <>
          {owner && <div className="mb-4 flex flex-wrap gap-2"><Btn onClick={() => setDraft((q.data?.find((v) => !v.docx_version_id)?.content as object) ?? { type: "doc", content: [{ type: "paragraph" }] })}>Write new version</Btn>
            <label className="btn cursor-pointer">Upload Word template<input type="file" accept=".docx" className="sr-only" onChange={(e) => { const f = e.target.files?.[0]; if (f) void act(() => upload("/templates/{id}/versions/docx", { id: t.id }, f, f.name), "Word template stored"); }} /></label></div>}
          <Load q={q} empty={<Empty>No versions yet. Write one here, or upload a Word file with fields such as {"{{ employee_name }}"}.</Empty>}>{(rows) => <ul className="rows">{rows.map((v) => (
            <li key={v.id} className="py-3"><div className="flex flex-wrap items-center justify-between gap-2"><strong>Version {v.number}{v.docx_version_id && ", Word file"}</strong><span className="flex items-center gap-3"><Status value={v.status} />{owner && v.status === "draft" && <Act run={() => post("/template-versions/{id}/approve", { id: v.id }, undefined, v.version)} done="Template approved" confirm={{ title: "Approve this template?", text: "Final documents can then be made from it. The version that is approved now is retired.", action: "Approve template" }}>Approve</Act>}</span></div>
              <Facts rows={[["Fields", (v.variables as { label: string }[]).map((x) => x.label).join(", ") || "None"], ["Approved", dateTime(v.approved_at)], ["Last used", dateTime(v.used_at)]]} /></li>
          ))}</ul>}</Load>
          {t.needs_review && <div className="mt-4"><Note>Approving a new version clears the review flag.</Note></div>}
        </>
      )}
    </Dialog>
  );
}
