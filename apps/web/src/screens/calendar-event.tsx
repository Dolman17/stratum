import { useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { post, type S } from "@/lib/api";
import { fullDay, type Item } from "@/lib/calendar";
import { useAct, useGet, useSession } from "@/lib/data";
import { dateTime, fromInput, label, time } from "@/lib/format";
import { ApprovalCard } from "@/ui/approval";
import { Form, FormBtn, type FieldDef, type Values } from "@/ui/form";
import { Btn, Dialog, Facts, Load, Note, Section, Status } from "@/ui/kit";
import { MatterRef } from "@/ui/records";
import { MEETING_TYPES } from "./meetings";

type Event = S["CalendarEventDetail"];
export const SOURCE = { google: "Google", microsoft: "Microsoft", stratum: "Stratum" } as const;
export const REPLY: Record<string, string> = { needs_action: "You have not answered", accepted: "You accepted", tentative: "You answered maybe", declined: "You declined" };
const COPY: Record<S["CalendarCopyOut"]["state"], [string, string]> = {
  in_step: ["active", "In step"], waiting: ["waiting", "Not copied yet"], paused: ["on_hold", "Synchronisation is not running"], decide: ["error", "Needs your decision"], deleted: ["off", "You deleted the copy, so it stays deleted"], kept: ["off", "You changed the copy, and it was left as it is"],
};

export function when(x: Pick<Item, "first_day" | "last_day" | "all_day" | "starts_at"> & { ends_at?: string | null }) {
  const a = fullDay(x.first_day), b = fullDay(x.last_day);
  if (x.all_day) return a === b ? `${a}, all day` : `${a} to ${b}, all day`;
  if (!x.ends_at) return `${a}, ${time(x.starts_at)}`;
  return a === b ? `${a}, ${time(x.starts_at)} to ${time(x.ends_at)}` : `${a}, ${time(x.starts_at)}, to ${b}, ${time(x.ends_at)}`;
}

// --- The form ---------------------------------------------------------------------------------------------------
const SHOWS = ["free", "tentative", "busy", "out_of_office", "working_elsewhere"] as const;
function fields(calendars: S["WritableCalendarOut"][] | null, fixed?: Event): FieldDef[] {
  const google = (v: Values) => (fixed?.source ?? calendars?.find((c) => c.id === v.calendar_id)?.source) !== "microsoft";
  const day = (v: Values) => !!v.all_day;
  return [
    ...(calendars ? [{ name: "calendar_id", label: "Calendar", required: true, options: calendars.map((c) => [c.id, `${c.name} (${SOURCE[c.source as "google"]})`] as const) }] : []),
    { name: "title", required: true }, { name: "all_day", type: "check", label: "All day" },
    { name: "starts_at", label: "Starts", type: "datetime", required: true, hint: "London time.", when: (v) => !day(v) }, { name: "ends_at", label: "Ends", type: "datetime", required: true, when: (v) => !day(v) },
    { name: "start_date", label: "First day", type: "date", required: true, when: day }, { name: "end_date", label: "Last day", type: "date", required: true, when: day },
    { name: "location", label: "Place" },
    ...(fixed?.source === "microsoft" && fixed.join_url ? [] : [{ name: "description", type: "textarea" as const, rows: 4 }]),
    { name: "availability", label: "Show me as", required: true, options: ["free", "busy"], when: google }, { name: "availability", label: "Show me as", required: true, options: SHOWS, when: (v) => !google(v) },
    { name: "private", type: "check", label: "Private event" },
  ];
}
const same = (a: unknown, b: unknown) => (a || null) === (b || null) || (typeof a === "string" && typeof b === "string" && /^\d{4}-.*T/.test(a) && Date.parse(a) === Date.parse(b));

/** Only what the person changed is sent, so that the approval names only that. */
export function changes(now: Event, v: Values): Record<string, unknown> {
  const { all_day, ...rest } = v;
  const before: Values = { ...now, start_date: now.first_day, end_date: now.last_day };
  const time = all_day ? ["start_date", "end_date"] : ["starts_at", "ends_at"];
  const moved = !!all_day !== now.all_day || time.some((k) => !same(before[k], rest[k]));
  return Object.fromEntries(Object.entries(rest).filter(([k, x]) => (time.includes(k) ? moved : !same(before[k], x))));
}

type Approval = S["ApprovalDetail"];
function Approve({ approval, onClose }: { approval: Approval; onClose: () => void }) {
  return (
    <Dialog key="approve" wide title="Approve this change" onClose={onClose}>
      <p className="mb-4 max-w-[65ch] text-muted">Your calendar has not changed yet. If you close this now, the change waits in <Link className="text-accent underline" to="/approvals">Approvals</Link>.</p>
      <ApprovalCard approval={approval} close={onClose} />
    </Dialog>
  );
}

const soon = (day: string) => { const h = String(Math.min(22, Math.max(8, +time(new Date().toISOString()).slice(0, 2) + 1))).padStart(2, "0"); return [`${day}T${h}:00`, `${day}T${String(+h + 1).padStart(2, "0")}:00`]; };
export function NewEvent({ calendars, day, onClose }: { calendars: S["WritableCalendarOut"][]; day: string; onClose: () => void }) {
  const [approval, setApproval] = useState<Approval | null>(null);
  if (approval) return <Approve approval={approval} onClose={onClose} />;
  const [starts_at, ends_at] = soon(day);
  return (
    <Dialog wide title="New event" onClose={onClose}>
      <p className="mb-4 max-w-[65ch] text-muted">You see the exact change and approve it before anything is written to your calendar.</p>
      <Form action="Review the change" creating onCancel={onClose} fields={fields(calendars)} initial={{ calendar_id: calendars.length === 1 ? calendars[0].id : "", starts_at: fromInput(starts_at), ends_at: fromInput(ends_at), start_date: day, end_date: day, availability: "busy" }}
        save={async ({ all_day: _, ...v }) => setApproval(await post("/calendar-changes", undefined, { action: "create", ...v } as never))} />
    </Dialog>
  );
}

// --- One event --------------------------------------------------------------------------------------------------
export function EventDialog({ item, onClose }: { item: Item; onClose: () => void }) {
  const q = useGet("/calendar-events/{id}", { id: item.event_id }, { enabled: !!item.event_id });
  const act = useAct();
  const [editing, edit] = useState(false);
  const [approval, setApproval] = useState<Approval | null>(null);
  if (approval) return <Approve approval={approval} onClose={onClose} />;
  if (editing && q.data) {
    const e = q.data;
    return (
      <Dialog key="change" wide title="Change event" onClose={() => edit(false)}>
        {e.repeats && <div className="mb-4"><Note>This event repeats. Only this date changes.</Note></div>}
        {e.source === "microsoft" && e.join_url && <p className="mb-4 max-w-[65ch] text-muted">Change the description in Outlook, so that the online meeting link is kept.</p>}
        <Form action="Review the change" onCancel={() => edit(false)} fields={fields(null, e)} initial={{ ...e, start_date: e.first_day, end_date: e.last_day }}
          save={async (v) => {
            const only = changes(e, v);
            if (!Object.keys(only).length) throw new Error("Nothing has changed");
            setApproval(await post("/calendar-changes", undefined, { action: "change", event_id: e.id, ...only } as never));
          }} />
      </Dialog>
    );
  }
  const remove = () => act(async () => setApproval(await post("/calendar-changes", undefined, { action: "delete", event_id: item.event_id } as never)));
  return (
    <Dialog key="event" wide title={item.title} onClose={onClose}>
      {item.event_id ? <Load q={q}>{(e) => <Details item={item} e={e} change={() => edit(true)} remove={remove} />}</Load>
        : <><Facts rows={[["When", when(item)], ["Kept in", "Stratum only. This meeting is not in a calendar"], ["Status", label(item.status)], !!item.client && ["Client", <MatterRef key="m" matter={item} />]]} /><Actions item={item} /></>}
    </Dialog>
  );
}

function Details({ item, e, change, remove }: { item: Item; e: Event; change: () => void; remove: () => unknown }) {
  const { owner } = useSession();
  const meeting = item.kind === "meeting" ? item.id : e.meeting_id;
  const moved = item.kind === "meeting" && (!same(item.starts_at, e.starts_at) || !!item.ends_at && !same(item.ends_at, e.ends_at));
  return (
    <>
      {moved && <div className="mb-3"><Note>The meeting record says {when(item)}. The calendar says {when(e)}.</Note></div>}
      <Facts rows={[["When", when(moved ? item : e)], e.timezone !== "Europe/London" && ["Time zone", `${e.timezone}. The times here are London times`], e.repeats && ["Repeats", "Part of a series"],
        ["Original", [e.calendar, SOURCE[e.source], e.account].filter(Boolean).join(", ")], !!e.also_in.length && ["Also in", e.also_in.join(", ")],
        e.status !== "confirmed" && ["Status", <Status key="s" value={e.status} />], ["Shows you as", label(e.availability)], e.private && ["Private", "Yes"], !!e.my_response && !!e.organiser && ["Your answer", REPLY[e.my_response] ?? label(e.my_response)],
        ["Place", e.location], ["Organiser", e.organiser], !!e.attendees.length && ["Guests", e.attendees.join("\n")], !!e.client && ["Client", <MatterRef key="m" matter={item} />]]} />
      {e.description && <div className="mt-4 max-h-64 overflow-y-auto whitespace-pre-wrap break-words rounded border border-line p-3" tabIndex={0} role="group" aria-label="Description">{e.description}</div>}
      {!!e.copies.length && <Section title="Copies" className="mt-5 !mb-0"><ul className="rows">{e.copies.map((c, n) => (
        <li key={n} className="py-2"><span className="flex flex-wrap items-center justify-between gap-2"><span className="font-medium">{c.calendar} <span className="font-normal text-muted">({SOURCE[c.source as "google"]})</span></span><Status value={COPY[c.state][0]}>{COPY[c.state][1]}</Status></span>
          <span className="block text-muted">{c.says && `Says: ${c.says}. `}{c.last_success_at ? `Last synchronised ${dateTime(c.last_success_at)}.` : "Never synchronised."}</span>
          {c.problem && <span className="block text-bad">{c.problem}</span>}
          {(c.state === "decide" || c.problem) && <Link className="text-accent underline" to="/settings/calendar-sync">Open Calendar sync</Link>}</li>))}</ul></Section>}
      <Actions item={item} join={e.join_url} meeting={meeting}>
        {!meeting && e.status !== "cancelled" && <Prepare e={e} />}
        {owner && e.can_change && <><Btn onClick={change}>Change</Btn><Btn kind="danger" onClick={remove}>Delete</Btn></>}
      </Actions>
      {owner && !e.can_change && <p className="mt-3 text-muted">You cannot change this event from here. {e.why_not}.</p>}
    </>
  );
}

function Actions({ item, join = item.join_url, meeting = item.kind === "meeting" ? item.id : null, children }: { item: Item; join?: string | null; meeting?: string | null; children?: ReactNode }) {
  return (
    <div className="mt-5 flex flex-wrap gap-2">
      {join && <a className="btn btn-primary" href={join} target="_blank" rel="noreferrer">Join</a>}
      {meeting && <Link className="btn" to={`/meetings/${meeting}`}>Open meeting record</Link>}
      {children}
    </div>
  );
}

function Prepare({ e }: { e: Event }) {
  const { canWrite } = useSession();
  const go = useNavigate();
  if (!canWrite) return null;
  return <FormBtn text="Prepare" title="Prepare for this event" action="Create meeting" done="Meeting created" initial={{ client_id: e.client_id, meeting_type: "general" }}
    fields={[{ name: "client_id", label: "Client", type: "client", required: true }, { name: "matter_id", label: "Matter", type: "matter" }, { name: "meeting_type", label: "Type of meeting", options: MEETING_TYPES, required: true }]}
    save={async (v) => { const m = await post("/calendar-events/{id}/meeting", { id: e.id }, v as never); go(`/meetings/${m.id}`); }} />;
}
