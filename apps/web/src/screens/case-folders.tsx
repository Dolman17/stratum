import { Folder } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { del, get, patch, post, type S } from "@/lib/api";
import { explain, useAct, useGet, useSession, useToast } from "@/lib/data";
import { bytes, dateTime, plural } from "@/lib/format";
import { Field, FormBtn } from "@/ui/form";
import { Act, Btn, Dialog, Failed, Load, Loading, Note, Section, Status } from "@/ui/kit";

type FolderOut = S["FolderOut"];
type Purpose = FolderOut["purpose"];
const PURPOSES: Record<Purpose, string> = { evidence: "Documents of this case", policy: "Policies of this client", template: "Templates of this client" };
const words = (v: string) => v.split(",").map((x) => x.trim()).filter(Boolean);
const LEAVE_OUT = "Names or subfolders below the linked folder, separated by commas. For example: Drafts, Old/Notes.docx";

/** Folders at Dropbox that feed one case, or with no matter all folders of a client. Stratum only ever reads them. */
export function CaseFolders({ clientId, matterId, open }: { clientId: string; matterId?: string; open: boolean }) {
  const { owner } = useSession();
  const q = useGet("/folders", matterId ? { matter_id: matterId } : { client_id: clientId }, { poll: 20_000 });
  const all = useGet("/folders", { client_id: clientId }, { enabled: owner && !!matterId });
  const spare = (all.data ?? []).filter((f) => !f.matter_id && matterId && !f.matters.includes(matterId));
  const [linking, link] = useState(false);
  return (
    <Section title="Dropbox folders" action={open && owner && <Btn onClick={() => link(true)}>Link Dropbox folder</Btn>}>
      <Load q={q} empty={<p className="max-w-[72ch] text-muted">No folder is linked{matterId ? " to this case" : ""}. {owner ? "Link one, and Stratum reads what is in it now and what is added later. Nothing at Dropbox is ever changed." : "The owner can link one."}</p>}>{(rows) => (
        <ul className="rows">{rows.map((f) => <FolderRow key={f.id} f={f} matterId={matterId} open={open} />)}</ul>
      )}</Load>
      {open && spare.length > 0 && <div className="mt-3"><h3>Libraries of this client that this case does not use</h3><ul className="rows">{spare.map((f) => (
        <li key={f.id} className="flex flex-wrap items-center justify-between gap-2 py-2"><span>{f.path}<span className="block text-muted">{PURPOSES[f.purpose]}</span></span><Act run={() => patch("/folders/{id}", { id: f.id }, { matters: [...f.matters, matterId!] }, f.version)} done="This case may use the library">Use in this case</Act></li>
      ))}</ul></div>}
      {linking && <LinkFolder clientId={clientId} matterId={matterId} onClose={() => link(false)} />}
    </Section>
  );
}

function FolderRow({ f, matterId, open }: { f: FolderOut; matterId?: string; open: boolean }) {
  const { owner } = useSession();
  const [files, show] = useState<string | null>(null);
  const shared = !!matterId && !f.matter_id;
  const n = (k: string) => f.counts[k] ?? 0;
  const busy = f.running || f.listing;
  const state = f.state === "paused" ? "on_hold" : f.last_error ? "failed" : busy || n("waiting") ? "running" : f.last_success_at ? "current" : "waiting";
  return (
    <li className="py-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="flex items-start gap-2 font-medium"><Folder size={15} className="mt-1 shrink-0 text-muted" aria-hidden /><span className="break-all">{f.path}</span></p>
          <p className="text-muted">{PURPOSES[f.purpose]}, {f.account}, {f.recursive ? "with everything inside" : "files directly in it only"}{f.exclusions.length > 0 && `, without ${f.exclusions.join(", ")}`}</p>
          <p className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1">
            <Status value={state}>{f.state === "paused" ? "Paused" : f.last_error ? "Last check failed" : busy ? "Checking now" : n("waiting") ? `${plural(n("waiting"), "file")} waiting` : f.last_success_at ? "Up to date" : "Waiting for the first check"}</Status>
            <span className="text-muted">{f.last_success_at ? `Last complete check ${dateTime(f.last_success_at)}` : "Not checked yet"}, every {plural(f.interval_minutes, "minute")}</span>
          </p>
          <p className="mt-1 flex flex-wrap gap-x-4">{([["stored", "read"], ["waiting", "waiting"], ["excluded", "left out"], ["blocked", "cannot be read"], ["failed", "failed"], ["removed", "removed at Dropbox"]] as const).filter(([k]) => n(k)).map(([k, w]) => <button key={k} className={`hover:underline ${k === "blocked" || k === "failed" ? "text-bad" : "text-accent"}`} onClick={() => show(k)}>{n(k)} {w}</button>)}</p>
          {f.last_error && <p className="mt-1 max-w-[72ch] text-bad">{f.last_error}</p>}
          {f.account_status !== "connected" && <p className="mt-1 text-warn">This Dropbox account needs attention. {owner && <Link to="/settings/integrations">Open Connections</Link>}</p>}
        </div>
        {open && <div className="flex flex-wrap gap-2">
          <Act disabled={f.state !== "active"} run={() => post("/folders/{id}/sync", { id: f.id })} done="Checking Dropbox now">{f.last_error ? "Try again" : "Sync now"}</Act>
          <Btn kind="quiet" onClick={() => show("")}>Files</Btn>
          {owner && <FormBtn kind="quiet" text="Change" title={`Change ${f.path}`} action="Save" done="Folder settings saved" initial={{ ...f, exclusions: f.exclusions }} intro={shared ? "This library is shared. The change applies to every case that uses it." : "To use another folder, link it and unlink this one."} fields={[{ name: "recursive", label: "Read the folders inside it as well", type: "check" }, { name: "exclusions", label: "Leave out", type: "tags", hint: LEAVE_OUT }, { name: "interval_minutes", label: "Check for changes every how many minutes", type: "number", min: 1, required: true }]} save={(v) => patch("/folders/{id}", { id: f.id }, v, f.version)} />}
          {owner && <Act kind="quiet" run={() => patch("/folders/{id}", { id: f.id }, { paused: f.state === "active" }, f.version)} done={f.state === "active" ? "Paused" : "Checking again"}>{f.state === "active" ? "Pause" : "Resume"}</Act>}
          {owner && shared && <Act kind="quiet" run={() => patch("/folders/{id}", { id: f.id }, { matters: f.matters.filter((x) => x !== matterId) }, f.version)} done="This case no longer uses the library" confirm={{ title: "Stop using this library in this case?", text: "Other cases keep it. References from this case to its documents can no longer be opened.", action: "Stop using it" }}>Stop using it here</Act>}
          {owner && !shared && <Act kind="quiet" run={() => del("/folders/{id}", { id: f.id })} done="Folder unlinked" confirm={{ title: "Unlink this folder?", text: "Stratum stops reading it, and its documents are no longer searched or used for new work. Nothing at Dropbox changes. Scripts and records that already cite a document keep the version they used.", action: "Unlink folder" }}>Unlink</Act>}
        </div>}
      </div>
      {files !== null && <Files f={f} state={files} open={open} onClose={() => show(null)} />}
    </li>
  );
}

const STATES = [["", "Every file"], ["stored", "Read"], ["waiting", "Waiting"], ["excluded", "Left out"], ["blocked", "Cannot be read"], ["failed", "Failed"], ["removed", "Removed at Dropbox"]] as const;
function Files({ f, state: first, open, onClose }: { f: FolderOut; state: string; open: boolean; onClose: () => void }) {
  const [state, set] = useState(first);
  const [more, setMore] = useState<string[]>([]);
  return (
    <Dialog wide title={`Files in ${f.path}`} onClose={onClose}>
      <div className="mb-3 max-w-56"><Field def={{ name: "state", label: "Show", options: STATES.slice(1), none: "Every file" }} value={state} onChange={(v) => { set(v as string); setMore([]); }} /></div>
      {["", ...more].map((cursor) => <FileRows key={cursor} f={f} state={state} cursor={cursor} open={open} next={(c) => setMore([...more, c])} last={cursor === (more.at(-1) ?? "")} />)}
    </Dialog>
  );
}
function FileRows({ f, state, cursor, open, next, last }: { f: FolderOut; state: string; cursor: string; open: boolean; next: (c: string) => void; last: boolean }) {
  const q = useGet("/folders/{id}/items", { id: f.id, state, cursor });
  return <Load q={q} empty={cursor ? null : <p className="text-muted">No files here.</p>}>{({ items, next_cursor }) => (
    <><ul className="rows">{items.map((x) => (
      <li key={x.id} className="flex flex-wrap items-start justify-between gap-3 py-2">
        <div className="min-w-0"><p className="break-all">{x.source_id ? <Link to={`/sources/${x.source_id}`}>{x.path.slice(f.path.length).replace(/^\//, "") || x.name}</Link> : x.path.slice(f.path.length).replace(/^\//, "") || x.name}</p><p className="text-muted">{bytes(x.size)}{x.modified_at && `, changed ${dateTime(x.modified_at)}`}</p>{x.reason && <p className="max-w-[60ch] text-warn">{x.reason}</p>}</div>
        <span className="flex items-center gap-2"><Status value={{ stored: "done", waiting: "waiting", excluded: "", blocked: "failed", failed: "failed", removed: "missing" }[x.state] || "none"}>{STATES.find(([k]) => k === x.state)?.[1]}</Status>
          {open && x.state === "excluded" ? <Act kind="quiet" aria-label={`Include ${x.name}`} run={() => post("/folder-items/{id}", { id: x.id }, { action: "include" })} done="The file will be read">Include</Act> : open && x.state !== "removed" && <Act kind="quiet" aria-label={`Leave out ${x.name}`} run={() => post("/folder-items/{id}", { id: x.id }, { action: "exclude" })} done="Left out. The file at Dropbox stays">Leave out</Act>}
          {open && ["blocked", "failed"].includes(x.state) && <Act kind="quiet" aria-label={`Try again: ${x.name}`} run={() => post("/folder-items/{id}", { id: x.id }, { action: "retry" })} done="Trying again">Try again</Act>}</span>
      </li>
    ))}</ul>{last && next_cursor && <Btn className="mt-3" onClick={() => next(next_cursor)}>Show more</Btn>}</>
  )}</Load>;
}

// --- Choosing a folder ---------------------------------------------------------------------------------------------
type Look = S["FolderPreview"];
function LinkFolder({ clientId, matterId, onClose }: { clientId: string; matterId?: string; onClose: () => void }) {
  const accounts = useGet("/folders/accounts");
  const usable = (accounts.data ?? []).filter((a) => a.status === "connected");
  const [picked, pick] = useState("");
  const [purpose, setPurpose] = useState<Purpose>(matterId ? "evidence" : "policy");
  const [look, setLook] = useState<Look | null>(null);
  const [recursive, setRecursive] = useState(true);
  const [without, setWithout] = useState("");
  const [everyCase, setEveryCase] = useState<string[]>(matterId ? [matterId] : []);
  const cases = useGet("/matters", { client_id: clientId, limit: 200 }, { enabled: purpose !== "evidence" });
  const act = useAct();
  const account = picked || usable[0]?.id;
  const evidence = purpose === "evidence";
  const preview = (path: string, deep = recursive) => act(async () => { setLook(await post("/folders/preview", undefined, { account_id: account, client_id: clientId, matter_id: evidence ? matterId : undefined, purpose, path, recursive: deep })); });
  const save = () => act(() => post("/folders", undefined, { account_id: account, client_id: clientId, matter_id: evidence ? matterId : undefined, purpose, folder_id: look!.folder_id, recursive, exclusions: words(without), matters: evidence ? [] : everyCase }), "Folder linked. Stratum is reading it now").then((ok) => { if (ok) onClose(); });
  return (
    <Dialog wide title={look ? "Check before you link" : "Link a Dropbox folder"} onClose={onClose}>
      <Load q={accounts}>{() => !usable.length ? <p>{accounts.data?.length ? "The Dropbox connection needs attention first." : "No Dropbox account is connected yet."} <Link to="/settings/integrations">Open Connections</Link></p> : look ? (
        <div className="flex flex-col gap-4">
          <div><p className="break-all font-medium">{look.path}</p><p className="text-muted">{look.account}, {PURPOSES[purpose].toLowerCase()}</p></div>
          {look.problem && <Note bad>{look.problem}</Note>}
          <p>{look.more ? "At least " : ""}{plural(look.files, "file")} in {plural(look.folders, "folder")}, {bytes(look.size)}{look.more && ". The folder is large, so counting stopped here. Everything in it will be read"}.</p>
          {Object.keys(look.kinds).length > 0 && <p className="text-muted">{Object.entries(look.kinds).map(([k, v]) => `${v} ${k}`).join(", ")}</p>}
          {look.not_readable_count > 0 && <Note>{plural(look.not_readable_count, "file")} cannot be read and will be listed with the reason: {look.not_readable.join(", ")}{look.not_readable_count > look.not_readable.length && " and more"}.</Note>}
          {look.already_shared > 0 && <Note>{plural(look.already_shared, "document")} in this folder can already be used by every case of this client, through the folder set for the client in Connections. Those stay as they are.</Note>}
          <Field def={{ name: "recursive", label: "Read the folders inside it as well, also those added later", type: "check" }} value={recursive} onChange={(v) => { setRecursive(!!v); void preview(look.folder_id, !!v); }} />
          <Field def={{ name: "exclusions", label: "Leave out", hint: LEAVE_OUT }} value={without} onChange={(v) => setWithout(v as string)} />
          {!evidence && <fieldset><legend className="mb-1 font-medium">Cases that may use it</legend>{cases.data?.items.filter((m) => m.status !== "closed").map((m) => <label key={m.id} className="flex items-start gap-2 py-0.5"><input type="checkbox" className="mt-1 accent-[var(--action)]" checked={everyCase.includes(m.id)} onChange={(e) => setEveryCase(e.target.checked ? [...everyCase, m.id] : everyCase.filter((x) => x !== m.id))} />{m.reference} {m.title}</label>)}</fieldset>}
          <p className="text-muted">Stratum only reads this folder. It never changes, moves, deletes or shares anything at Dropbox.</p>
          <div className="flex justify-end gap-2"><Btn onClick={() => setLook(null)}>Back</Btn><Btn kind="primary" disabled={!!look.problem} onClick={save}>Link this folder</Btn></div>
        </div>
      ) : (
        <div className="flex flex-col gap-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <Field def={{ name: "account", label: "Dropbox account", required: true, options: usable.map((a) => [a.id, a.name] as const) }} value={account} onChange={(v) => pick(v as string)} />
            <Field def={{ name: "purpose", label: "What is in it", required: true, options: (Object.keys(PURPOSES) as Purpose[]).filter((p) => matterId || p !== "evidence").map((p) => [p, PURPOSES[p]] as const) }} value={purpose} onChange={(v) => setPurpose(v as Purpose)} />
          </div>
          <Browser key={account} account={account} clientId={clientId} choose={(p) => preview(p)} />
        </div>
      )}</Load>
    </Dialog>
  );
}

function Browser({ account, clientId, choose }: { account: string; clientId: string; choose: (path: string) => Promise<unknown> }) {
  const [path, go] = useState("");
  const [typed, type] = useState("");
  const [more, setMore] = useState<S["FolderEntry"][]>([]);
  const [cursor, setCursor] = useState<string | null | undefined>();
  const toast = useToast();
  const q = useGet("/folders/browse", { account_id: account, client_id: clientId, path });
  const open = (p: string) => { setMore([]); setCursor(undefined); go(p); };
  const next = cursor === undefined ? q.data?.next_cursor : cursor;
  const load = async () => {
    try {
      const r = await get("/folders/browse", { account_id: account, client_id: clientId, path, cursor: next });
      setMore((all) => [...all, ...r.folders]);
      setCursor(r.next_cursor);
    } catch (e) { toast(explain(e), true); }
  };
  const rows = [...(q.data?.folders ?? []), ...more];
  return (
    <div>
      <nav aria-label="Folder path" className="mb-2"><ol className="flex flex-wrap items-center gap-1">{(q.data?.breadcrumbs ?? []).map((c, i, all) => <li key={c.path} className="flex items-center gap-1">{i > 0 && <span className="text-muted" aria-hidden>/</span>}{i === all.length - 1 ? <span aria-current="page" className="font-medium">{c.name}</span> : <button className="text-accent hover:underline" onClick={() => open(c.path)}>{c.name}</button>}</li>)}</ol></nav>
      {q.isLoading ? <Loading what="Asking Dropbox" /> : q.error ? <><Failed error={q.error} retry={() => q.refetch()} />{path && <Btn onClick={() => open("")}>Back to the start</Btn>}</> : (
        <div className="max-h-72 overflow-y-auto rounded border border-line">
          {!rows.length && <p className="p-3 text-muted">There are no folders inside. {q.data?.files ? `${plural(q.data.files, "file")} ${q.data.files === 1 ? "is" : "are"} directly in it.` : ""}</p>}
          <ul className="rows px-3">{rows.map((x) => (
            <li key={x.id} className="flex flex-wrap items-center justify-between gap-2 py-1.5"><span className="min-w-0"><button className="flex items-center gap-2 text-left hover:underline" onClick={() => open(x.path)}><Folder size={15} className="shrink-0 text-muted" aria-hidden />{x.name}</button>{x.reason && <span className="block text-[13px] text-muted">{x.reason}</span>}</span>
              <Btn kind="quiet" disabled={!x.available} aria-label={`Choose ${x.name}`} onClick={() => choose(x.path)}>Choose</Btn></li>
          ))}</ul>
          {next && <div className="border-t border-line p-2"><Btn kind="quiet" onClick={load}>Show more folders</Btn></div>}
        </div>
      )}
      <div className="mt-3 flex flex-wrap items-end justify-between gap-3">
        <form className="flex flex-1 items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (typed.trim()) void choose(typed.trim()); }}><div className="min-w-48 flex-1"><Field def={{ name: "path", label: "Or type the folder's path", placeholder: "/Clients/Example/Case 12" }} value={typed} onChange={(v) => type(v as string)} /></div><Btn type="submit" disabled={!typed.trim()}>Check path</Btn></form>
        {path && <Btn kind="primary" onClick={() => choose(path)}>Choose “{path.split("/").at(-1)}”</Btn>}
      </div>
    </div>
  );
}
