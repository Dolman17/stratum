import { CalendarClock, FileText, Gavel, Mail, Mic, Phone, Scale, StickyNote, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { get, post, type S } from "@/lib/api";
import { useGet } from "@/lib/data";
import { clock, date, dateTime, label, time } from "@/lib/format";
import { FormBtn, type FieldDef, type Values } from "./form";
import { Act, Btn, Empty, Load, Status } from "./kit";

type Chunk = { text: string; page?: number; heading?: string; char_start?: number; char_end?: number; start_ms?: number; end_ms?: number };
export type Locator = { page?: number; char_start?: number; char_end?: number; start_ms?: number; [k: string]: unknown };

export const place = (l?: Locator | null) => (!l ? "" : l.page ? `page ${l.page}` : l.start_ms !== undefined ? `at ${clock(l.start_ms)}` : l.char_start !== undefined ? `character ${l.char_start}` : "");

/** The words that a record relies on, shown in place in the exact version that it cites. `stay` leaves out the link to another screen. */
export function SourcePreview({ versionId, quote, locator, full, stay }: { versionId: string; quote?: string; locator?: Locator | null; full?: boolean; stay?: boolean }) {
  const meta = useGet("/source-versions/{id}", { id: versionId });
  const text = useGet("/source-versions/{id}/text", { id: versionId });
  const mark = useRef<HTMLElement>(null);
  useEffect(() => { if (full) mark.current?.scrollIntoView?.({ block: "center" }); }, [text.data, full]);
  return (
    <Load q={meta}>
      {(m) => (
        <div>
          <p className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1">{stay ? <span className="font-medium">{m.source.title}</span> : <Link to={`/sources/${m.source.id}?version=${versionId}`}>{m.source.title}</Link>}<span className="text-muted">version {m.version.number}{locator && place(locator) && `, ${place(locator)}`}</span></p>
          <Load q={text}>
            {(t) => {
              const chunks = t.chunks as Chunk[];
              if (!chunks.length) return <Empty>{t.status === "failed" ? `No text could be read from this file: ${t.error ?? "unknown reason"}. Open the original instead.` : "No text has been read from this version yet."}</Empty>;
              const wanted = quote?.trim();
              const holds = (c: Chunk) => (wanted ? c.text.includes(wanted) : false);
              const inside = (c: Chunk) => (locator?.page !== undefined && c.page === locator.page) || (locator?.char_start !== undefined && c.char_start !== undefined && c.char_start <= locator.char_start && (c.char_end ?? Infinity) > locator.char_start) || (locator?.start_ms !== undefined && c.start_ms !== undefined && c.start_ms <= locator.start_ms && (c.end_ms ?? Infinity) >= locator.start_ms);
              const hit = chunks.find(holds) ?? chunks.find(inside);
              return (
                <div className={`prose !text-[15px] ${full ? "" : "max-h-64 overflow-y-auto"}`} tabIndex={full ? undefined : 0} role={full ? undefined : "group"} aria-label={full ? undefined : "Source text"}>
                  {(full ? chunks : hit ? [hit] : chunks.slice(0, 1)).map((c, i) => {
                    const at = c === hit && wanted ? c.text.indexOf(wanted) : -1;
                    return (
                      <div key={i} className="mb-3">
                        {full && (c.page || c.start_ms !== undefined) && <p className="!mb-1 font-mono text-xs text-muted">{c.page ? `Page ${c.page}` : clock(c.start_ms!)}</p>}
                        <p className="whitespace-pre-wrap break-words">{at < 0 ? (c === hit && full ? <mark ref={mark}>{c.text}</mark> : c.text) : <>{c.text.slice(0, at)}<mark ref={mark}>{wanted}</mark>{c.text.slice(at + wanted!.length)}</>}</p>
                      </div>
                    );
                  })}
                </div>
              );
            }}
          </Load>
          {!full && quote && <p className="mt-2 text-muted">The marked words are the cited passage.</p>}
        </div>
      )}
    </Load>
  );
}

const GLYPH: Record<string, LucideIcon> = { event: CalendarClock, email: Mail, meeting: Mic, document: FileText, call: Phone, decision: Gavel, allegation: Scale, note: StickyNote };
export const EVENT_TYPES = Object.keys(GLYPH);
const PRECISION = [["exact", "Exact time"], ["day", "Day only"], ["approximate", "Approximate"]] as const;

/** Source versions that one matter can cite. */
export function useMatterVersions(matterId?: string, clientId?: string | null) {
  const sources = useGet("/sources", { matter_id: matterId, client_id: clientId ?? undefined, limit: 200 }, { enabled: !!clientId });
  return sources.data?.items ?? [];
}
export const newest = async (sourceId: string) => {
  const s = await get("/sources/{id}", { id: sourceId });
  return s.versions.reduce((a, b) => (a.number > b.number ? a : b)).id;
};

export function eventFields(sources: S["SourceOut"][]): FieldDef[] {
  return [
    { name: "occurred_at", label: "When it happened", type: "datetime", required: true, hint: "London time." }, { name: "precision", label: "How exact is the date?", options: PRECISION, required: true },
    { name: "event_type", label: "Type", options: EVENT_TYPES, required: true }, { name: "text", label: "What happened", type: "textarea", required: true },
    { name: "source_id", label: "Source", options: sources.map((s) => [s.id, s.title] as const), hint: "Without a source this entry stays marked as unsourced." },
  ];
}

/** The evidence spine: what happened, when, on what authority, and how far it has been checked. */
export function Spine({ items, sources, editable }: { items: S["ChronologyItem"][]; sources: S["SourceOut"][]; editable: boolean }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <ol aria-label="Chronology">
      {items.map((e) => {
        const Icon = GLYPH[e.event_type] ?? CalendarClock;
        const expanded = open === e.id;
        return (
          <li key={e.id} className="spine-entry" data-trust={e.verification}>
            <div className="spine-date"><time dateTime={e.occurred_at}>{e.precision === "approximate" && "about "}{date(e.occurred_at)}</time>{e.precision === "exact" && <span className="block">{time(e.occurred_at)}</span>}</div>
            <div className="spine-rail"><span className="spine-node" title={label(e.event_type)}><Icon size={15} aria-hidden /><span className="sr-only">{label(e.event_type)}</span></span></div>
            <div className="spine-body">
              <p className={`max-w-[72ch] ${e.superseded ? "text-muted line-through" : ""}`}>{e.text}</p>
              <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1">
                <Status value={e.verification} />
                {e.source_version_id ? <button className="text-accent hover:underline" aria-expanded={expanded} onClick={() => setOpen(expanded ? null : e.id)}>{expanded ? "Hide source" : "Show source"}</button> : <span className="text-warn">No source recorded</span>}
                {e.superseded && <span className="text-muted">Replaced by a correction</span>}
                {e.correction_reason && <span className="text-muted">Corrected: {e.correction_reason}</span>}
                {editable && !e.superseded && <EventActions event={e} sources={sources} />}
              </div>
              {expanded && e.source_version_id && <div className="mt-3 max-w-[76ch] rounded border border-line bg-surface p-4"><SourcePreview versionId={e.source_version_id} locator={e.locator} quote={(e.locator as { quote?: string }).quote} /></div>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function EventActions({ event: e, sources }: { event: S["ChronologyItem"]; sources: S["SourceOut"][] }) {
  const mark = (verification: string) => () => post("/chronology/{id}/verification", { id: e.id }, { verification });
  return (
    <>
      {e.verification !== "verified" && <Act kind="quiet" className="!min-h-0 !p-0" run={mark("verified")} done="Marked as verified">Mark verified</Act>}
      {e.verification !== "disputed" && <Act kind="quiet" className="!min-h-0 !p-0" run={mark("disputed")} done="Marked as disputed">Mark disputed</Act>}
      <FormBtn kind="quiet" text="Correct" title="Correct this entry" action="Save correction" done="Correction saved" intro="The original entry is kept. Your correction becomes the current version."
        initial={{ ...e, source_id: "" }} fields={[...eventFields(sources).map((f) => (f.name === "source_id" ? { ...f, label: "Change source to", hint: "Leave empty to keep the present source." } : f)), { name: "reason", label: "Why is it being corrected?", required: true }]}
        save={async ({ source_id, ...v }: Values) => post("/chronology/{id}/correct", { id: e.id }, { ...v, ...(source_id ? { source_version_id: await newest(source_id), locator: {} } : {}) } as never)} />
    </>
  );
}

/** Text that came from an AI model. Every claim either opens its source or says that it has none. */
type Claim = { text: string; kind: string; supported?: boolean; status?: string; who?: string; citations: { ref: string; quote: string; verified?: boolean }[] };
export function Claims({ claims, items }: { claims: Claim[]; items: S["AiContextItemOut"][] }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <ul className="rows">
      {claims.map((c, i) => (
        <li key={i} className="py-3">
          <p className="max-w-[72ch]">{c.who && <strong>{c.who}: </strong>}{c.text}</p>
          <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1">
            <span className="text-muted">{label(c.kind)}</span>
            {!c.supported && <Status value="disputed">Unsupported. No matching source passage</Status>}
            {c.citations.map((x, n) => {
              const item = items.find((it) => it.reference === x.ref);
              const key = `${i}.${n}`;
              return item ? <Btn key={key} kind="quiet" className="!min-h-0 !p-0" aria-expanded={open === key} onClick={() => setOpen(open === key ? null : key)}>{x.ref} {item.label}</Btn> : <span key={key} className="text-bad">{x.ref} is not one of the sources</span>;
            })}
          </div>
          {open?.startsWith(`${i}.`) && (() => {
            const x = c.citations[Number(open.split(".")[1])];
            const item = items.find((it) => it.reference === x.ref)!;
            return <div className="mt-2 max-w-[76ch] rounded border border-line p-3">{item.source_version_id ? <SourcePreview versionId={item.source_version_id} quote={x.quote} locator={item.locator} /> : <p className="prose whitespace-pre-wrap">{item.text}</p>}</div>;
          })()}
        </li>
      ))}
    </ul>
  );
}
export const Seen = ({ at, by }: { at?: string | null; by: string }) => (at ? <span className="text-muted">{by} {dateTime(at)}</span> : null);
