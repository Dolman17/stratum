import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { download, raw, type S } from "@/lib/api";
import { useAct, useGet } from "@/lib/data";
import { Btn, Dialog, Load, Loading, Note } from "./kit";

export type Cite = S["CitationOut"];
type Box = [number, number, number, number];

/** One compact label for a passage, the same everywhere: E3 v2. A changed or withdrawn document is said in words as well. */
export function CiteBtn({ id, cite, on, open, label }: { id: string; cite?: Cite; label?: string | null; on?: boolean; open: (id: string) => void }) {
  const stale = cite && cite.state !== "current";
  return (
    <button type="button" className={`cite ${stale ? "cite-old" : ""}`} aria-pressed={on} data-cite={id} title={cite ? `${cite.title}${cite.where && `, ${cite.where}`}` : undefined} onClick={(e) => { e.stopPropagation(); open(id); }}>
      {cite?.reference ?? label ?? "Reference"}{cite && cite.version > 1 && <span className="font-normal"> v{cite.version}</span>}{stale && <span className="font-normal"> ({cite.state})</span>}
    </button>
  );
}
export const Cites = ({ ids, map, open, shown }: { ids: string[]; map: Record<string, Cite>; open: (id: string) => void; shown?: string | null }) =>
  ids.length ? <span className="inline-flex flex-wrap gap-1.5 align-middle">{ids.map((id) => <CiteBtn key={id} id={id} cite={map[id]} on={shown === id} open={open} />)}</span> : null;

/** The cited passage in the exact version that was used, with the words around it. It says so when the exact place is not known. */
export function Evidence({ id, onClose }: { id: string; onClose?: () => void }) {
  const q = useGet("/citations/{id}", { id });
  const mark = useRef<HTMLElement>(null);
  const [page, setPage] = useState(false);
  const act = useAct();
  useEffect(() => setPage(false), [id]);
  useEffect(() => { if (q.data && !page) mark.current?.scrollIntoView?.({ block: "center" }); }, [q.data, page]);
  return (
    <section aria-label="Evidence" className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-start justify-between gap-2 border-b border-line px-4 py-2">
        <div className="min-w-0">{q.data ? <><p className="font-medium"><span className="cite mr-1.5">{q.data.reference}</span>{q.data.title}</p><p className="text-[13px] text-muted">Version {q.data.version}{q.data.where && `, ${q.data.where}`}</p></> : <p>Evidence</p>}</div>
        {onClose && <button type="button" className="btn btn-icon shrink-0" aria-label="Close evidence" onClick={onClose}><X size={16} aria-hidden /></button>}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
        <Load q={q}>{(c) => {
          const boxes = (c.locator.boxes as Box[] | undefined) ?? [];
          const picture = c.mime.startsWith("image/") || (c.mime === "application/pdf" && c.locator.page);
          return (
            <>
              {c.state_note && <div className="mb-3"><Note>{c.state_note}</Note></div>}
              {c.limitation && <p className="mb-3 text-[13px] text-warn">{c.limitation}</p>}
              <div className="mb-3 flex flex-wrap gap-2">
                {!!picture && <Btn aria-pressed={page} onClick={() => setPage(!page)}>{page ? "Show the text" : "Show the page"}</Btn>}
                <Btn kind="quiet" onClick={() => act(() => download("/source-versions/{id}/content", { id: c.source_version_id, download: true }, c.title))}>Download this version</Btn>
              </div>
              {page ? <Picture key={c.id} path={c.mime.startsWith("image/") ? ["/source-versions/{id}/content", c.source_version_id] : ["/citations/{id}/page", c.id]} boxes={boxes} width={Number(c.locator.width)} height={Number(c.locator.height)} name={`${c.title}, ${c.where}`} /> : (
                <p className="prose whitespace-pre-wrap break-words !text-[15px]">{c.truncated && c.before && "… "}{c.before}{c.passage && <mark ref={mark}>{c.passage}</mark>}{c.after}{c.truncated && c.after && " …"}</p>
              )}
              {!c.passage && !page && <p className="text-muted">This reference is to the document as a whole. No passage is marked.</p>}
            </>
          );
        }}</Load>
      </div>
    </section>
  );
}

function Picture({ path, boxes, width, height, name }: { path: [string, string]; boxes: Box[]; width: number; height: number; name: string }) {
  const [src, set] = useState<string>();
  const [error, fail] = useState("");
  const first = useRef<HTMLSpanElement>(null);
  const [url, id] = path;
  useEffect(() => {
    let made = "", gone = false;
    raw("GET", url, { params: { id }, headers: { Accept: "image/*" } }).then((r) => r.blob()).then((b) => { if (!gone) { made = URL.createObjectURL(b); set(made); } }).catch((e: Error) => !gone && fail(e.message));
    return () => { gone = true; if (made) URL.revokeObjectURL(made); };
  }, [url, id]);
  if (error) return <Note bad>{error}</Note>;
  if (!src) return <Loading what="Opening the page" />;
  return (
    <div className="relative inline-block">
      <img src={src} alt={name} className="block max-w-full bg-white" onLoad={() => first.current?.scrollIntoView?.({ block: "center" })} />
      {width > 0 && height > 0 && boxes.map((b, i) => <span key={i} ref={i ? undefined : first} className="evidence-box" style={{ left: `${(b[0] / width) * 100}%`, top: `${(b[1] / height) * 100}%`, width: `${((b[2] - b[0]) / width) * 100}%`, height: `${((b[3] - b[1]) / height) * 100}%` }} />)}
    </div>
  );
}

export const EvidenceDialog = ({ id, onClose }: { id: string; onClose: () => void }) => <Dialog wide title="Evidence" onClose={onClose}><div className="-mx-6 -mb-2 flex max-h-[70dvh] flex-col"><Evidence id={id} /></div></Dialog>;
