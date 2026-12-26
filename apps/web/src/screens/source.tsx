import { useRef, useState, type DragEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { del, download, patch, post, upload, type Params, type S } from "@/lib/api";
import { useAct, useClients, useGet, useSession } from "@/lib/data";
import { bytes, dateTime, label } from "@/lib/format";
import { Form, FormBtn } from "@/ui/form";
import { Act, Btn, Dialog, Empty, Facts, Load, Note, PageHead, Section, Status } from "@/ui/kit";
import { Panes } from "@/ui/panes";
import { SourcePreview } from "@/ui/source";
import { useMedia } from "./meeting";

export const SOURCE_KINDS = ["document", "email", "attachment", "audio", "transcript", "policy", "note"] as const;

export function UploadSource({ clientId, matterId, kind = "document", sourceId, text = "Upload source" }: { clientId?: string; matterId?: string; kind?: string; sourceId?: string; text?: string }) {
  const [open, set] = useState(false);
  const act = useAct();
  const drop = useRef<HTMLDivElement>(null);
  const send = async (files: FileList | null) => {
    if (!files?.length) return;
    if (await act(async () => { for (const f of files) await upload("/sources", {}, f, f.name, { client_id: clientId, matter_id: matterId, source_id: sourceId, kind, access_scope: matterId ? "matter" : "client" }); }, files.length === 1 ? "File stored" : `${files.length} files stored`)) set(false);
  };
  return (
    <>
      <Btn onClick={() => set(true)}>{text}</Btn>
      {open && <Dialog title={text} onClose={() => set(false)}>
        {clientId || sourceId ? (
          <div ref={drop} className="rounded border-2 border-dashed border-line p-8 text-center" onDragOver={(e) => e.preventDefault()} onDrop={(e: DragEvent) => { e.preventDefault(); void send(e.dataTransfer.files); }}>
            <label className="btn btn-primary cursor-pointer focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-accent">Choose files<input type="file" multiple={!sourceId} className="sr-only" onChange={(e) => void send(e.target.files)} /></label>
            <p className="mt-3 text-muted">or drop them here. PDF, Word, email, spreadsheet, text, image and audio files are accepted.</p>
          </div>
        ) : (
          <Form action="Store file" onCancel={() => set(false)} creating initial={{ kind }} fields={[{ name: "file", type: "file", required: true }, { name: "client_id", label: "Client", type: "client", required: true }, { name: "matter_id", label: "Matter", type: "matter" }, { name: "kind", options: SOURCE_KINDS, required: true }, { name: "title" }]}
            save={async (v) => { await upload("/sources", {}, v.file as File, (v.file as File).name, { client_id: v.client_id, matter_id: v.matter_id, kind: v.kind, title: v.title, access_scope: v.matter_id ? "matter" : "client" }); set(false); }} />
        )}
      </Dialog>}
    </>
  );
}

export function SourceTable({ params, empty }: { params: Params; empty: string }) {
  const q = useGet("/sources", params);
  const clients = useClients();
  return <Load q={q} empty={<Empty>{empty}</Empty>}>{({ items }) => (
    <div className="overflow-x-auto"><table className="table min-w-[560px]"><thead><tr><th scope="col">Source</th><th scope="col">Kind</th>{!params.client_id && <th scope="col">Client</th>}<th scope="col">Origin</th><th scope="col">Added</th></tr></thead><tbody>{items.map((s) => (
      <tr key={s.id}><td><Link to={`/sources/${s.id}`}>{s.title}</Link>{s.state !== "active" && <span className="block"><Status value="missing">{label(s.state)}</Status></span>}</td><td>{label(s.kind)}</td>{!params.client_id && <td>{clients.name(s.client_id)}</td>}<td className="text-muted">{label(s.provider)}</td><td className="whitespace-nowrap text-muted">{dateTime(s.created_at)}</td></tr>
    ))}</tbody></table></div>
  )}</Load>;
}

export function SourceView() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const q = useGet("/sources/{id}", { id });
  return <Load q={q}>{(s) => {
    const versions = [...s.versions].sort((a, b) => b.number - a.number);
    const v = versions.find((x) => x.id === params.get("version")) ?? versions[0];
    return v ? <View s={s} v={v} versions={versions} choose={(x) => setParams({ version: x }, { replace: true })} /> : <Empty>This source has no stored version.</Empty>;
  }}</Load>;
}

function View({ s, v, versions, choose }: { s: S["SourceDetail"]; v: S["SourceVersionOut"]; versions: S["SourceVersionOut"][]; choose: (id: string) => void }) {
  const { canWrite } = useSession();
  const clients = useClients();
  const [mode, setMode] = useState<"original" | "text">(v.mime === "application/pdf" || v.mime.startsWith("image/") || v.mime.startsWith("audio/") || v.mime.startsWith("video/") ? "original" : "text");
  const [checked, setChecked] = useState<S["VerifyOut"] | null>(null);
  const act = useAct();
  const usable = v.scan_status !== "infected" && v.scan_status !== "pending";
  const src = useMedia(usable ? v.id : null);
  return (
    <Panes contextName="Provenance" context={
      <div className="px-4 pb-6 pt-2">
        <Facts rows={[["Client", s.client_id ? <Link key="c" to={`/clients/${s.client_id}`}>{clients.name(s.client_id)}</Link> : "Not assigned"], ["Kind", label(s.kind)], ["Origin", label(s.provider)], ["Path", s.path], ["Stored", dateTime(v.retrieved_at)], ["File", v.filename], ["Size", bytes(v.size)], ["Pages", v.page_count], ["Malware scan", <Status key="s" value={v.scan_status} />], ["Text", <Status key="t" value={v.extraction_status} />], ["Text problem", v.extraction_error], ["SHA-256", <span key="h" className="break-all font-mono text-xs">{v.sha256}</span>], ["Visible to", s.access_scope === "matter" ? "This matter only" : "Every matter of this client"]]} />
        {checked && <p className="mt-3"><Status value={checked.valid ? "verified" : "failed"}>{checked.valid ? `File matches its fingerprint, checked ${dateTime(checked.checked_at)}` : "File does not match its fingerprint. Restore it from a backup"}</Status></p>}
        <div className="mt-4 flex flex-wrap gap-2">
          <Btn onClick={async () => { await act(async () => setChecked(await post("/source-versions/{id}/verify", { id: v.id }))); }}>Check file</Btn>
          <Btn disabled={!usable} onClick={() => act(() => download("/source-versions/{id}/content", { id: v.id, download: true }, v.filename))}>Download original</Btn>
          {canWrite && <Act run={() => post("/source-versions/{id}/reprocess", { id: v.id })} done="Reading the text again">Read text again</Act>}
          {canWrite && <FormBtn text="Rename" title="Rename source" action="Save name" done="Name saved" initial={s} intro="This changes the title in Stratum only. The file and its name are kept." fields={[{ name: "title", required: true }, { name: "kind", options: SOURCE_KINDS, required: true }]} save={(x) => patch("/sources/{id}", { id: s.id }, x, s.version)} />}
          {canWrite && <UploadSource sourceId={s.id} text="Add new version" />}
          {canWrite && s.client_id && /wordprocessingml/.test(v.mime) && <Act run={() => post("/documents", undefined, { client_id: s.client_id, matter_id: s.matter_id ?? undefined, title: s.title, source_version_id: v.id } as never)} done="Copied to Documents. The original is unchanged">Edit a copy</Act>}
        </div>
        <Section title={<span className="text-sm">Versions</span>} className="mt-6"><ul className="rows">{versions.map((x) => <li key={x.id}><button className="w-full py-1.5 text-left hover:underline" aria-current={x.id === v.id ? "true" : undefined} onClick={() => choose(x.id)}>{x.id === v.id ? <strong>Version {x.number}</strong> : `Version ${x.number}`}<span className="text-muted">, {dateTime(x.retrieved_at)}{x.derived_from_id && ", derived"}</span></button></li>)}</ul></Section>
        <Section title={<span className="text-sm">Used in</span>}>
          {s.matter_ids.length ? <ul className="rows">{s.matter_ids.map((m) => <MatterLink key={m} id={m} sourceId={s.id} canWrite={canWrite} />)}</ul> : <p className="text-muted">Not linked to a matter.</p>}
          {canWrite && s.client_id && <FormBtn kind="quiet" text="Link to matter" title="Link to a matter" action="Link to matter" done="Linked" initial={{ client_id: s.client_id }} fields={[{ name: "matter_id", label: "Matter", type: "matter", required: true }]} save={(x) => post("/sources/{id}/link/{matter_id}", { id: s.id, matter_id: x.matter_id })} />}
        </Section>
      </div>
    }>
      <PageHead title={s.title} sub={`Version ${v.number} of ${versions.length}`} />
      <div className="px-6 pb-6">
        {v.scan_status === "infected" ? <Note bad>This file failed the malware scan. It is quarantined and cannot be opened.</Note> : v.scan_status === "pending" ? <Note>This file opens after the malware scan has finished.</Note> : (
          <>
            {v.id !== versions[0].id && <div className="mb-4"><Note>This is an earlier version. Records that cite it stay linked to this text.</Note></div>}
            <div className="mb-4 flex gap-2" role="group" aria-label="View"><Btn aria-pressed={mode === "original"} className={mode === "original" ? "!bg-raised" : ""} onClick={() => setMode("original")}>Original</Btn><Btn aria-pressed={mode === "text"} className={mode === "text" ? "!bg-raised" : ""} onClick={() => setMode("text")}>Text</Btn></div>
            {mode === "text" ? <SourcePreview versionId={v.id} full /> : v.mime.startsWith("image/") ? <img src={src} alt={s.title} className="max-w-full" /> : /^(audio|video)\//.test(v.mime) ? (
              // eslint-disable-next-line jsx-a11y/media-has-caption -- the Text view holds the transcript
              <audio src={src} controls className="w-full max-w-2xl" aria-label={s.title} />
            ) : v.mime === "application/pdf" ? <iframe title={s.title} src={src} className="h-[calc(100dvh-220px)] w-full rounded border border-line bg-white" /> : <Empty>Browsers cannot show this type of file. Read the text here, or download the original.</Empty>}
          </>
        )}
      </div>
    </Panes>
  );
}
function MatterLink({ id, sourceId, canWrite }: { id: string; sourceId: string; canWrite: boolean }) {
  const m = useGet("/matters/{id}", { id }).data;
  return <li className="flex items-start justify-between gap-2 py-1.5">{m ? <Link to={`/matters/${id}?tab=documents`}>{m.title}</Link> : <span>Matter</span>}{canWrite && <Act kind="quiet" run={() => del("/sources/{id}/link/{matter_id}", { id: sourceId, matter_id: id })} done="Unlinked" aria-label={`Unlink from ${m?.title ?? "matter"}`}>Unlink</Act>}</li>;
}
