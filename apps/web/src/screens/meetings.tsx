import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { post, type Params } from "@/lib/api";
import { useClients, useGet, useSession } from "@/lib/data";
import { addDays, date, isoDay, label, time } from "@/lib/format";
import { Field, FormBtn, type FieldDef } from "@/ui/form";
import { Empty, Load, Page, Section, Status } from "@/ui/kit";
import { Hearings } from "./hearing";

export const MEETING_TYPES = ["general", "investigation_interview", "hearing", "appeal", "client_review", "mediation"] as const;
export const meetingFields: FieldDef[] = [
  { name: "title", required: true }, { name: "meeting_type", label: "Type of meeting", options: MEETING_TYPES, required: true }, { name: "starts_at", label: "Starts", type: "datetime", required: true, hint: "London time." }, { name: "ends_at", label: "Ends", type: "datetime" },
  { name: "join_url", label: "Link to join", type: "url" }, { name: "organiser" },
];
export function NewMeeting({ clientId, matterId, kind }: { clientId?: string; matterId?: string; kind?: "primary" }) {
  const go = useNavigate();
  return <FormBtn kind={kind} text="Plan meeting" title="Plan a meeting" action="Plan meeting" creating initial={{ client_id: clientId, meeting_type: "general" }}
    fields={[...(clientId ? [] : [{ name: "client_id", label: "Client", type: "client" as const, required: true }]), ...(matterId ? [] : [{ name: "matter_id", label: "Matter", type: "matter" as const }]), ...meetingFields]}
    save={async (v) => { const m = await post("/meetings", undefined, { client_id: clientId, matter_id: matterId, ...v } as never); go(`/meetings/${m.id}`); }} />;
}

export function MeetingTable({ params, empty }: { params: Params; empty: string }) {
  const q = useGet("/meetings", params);
  const clients = useClients();
  return (
    <Load q={q} empty={<Empty>{empty}</Empty>}>{({ items }) => (
      <div className="overflow-x-auto"><table className="table min-w-[640px]"><thead><tr><th scope="col">When</th><th scope="col">Meeting</th>{!params.matter_id && !params.client_id && <th scope="col">Client</th>}<th scope="col">Status</th><th scope="col">Transcript</th></tr></thead>
        <tbody>{items.map((m) => <tr key={m.id}><td className="whitespace-nowrap font-mono text-[13px]">{date(m.starts_at)} {time(m.starts_at)}</td><td><Link to={`/meetings/${m.id}`} className="font-medium">{m.title}</Link><span className="block text-muted">{label(m.meeting_type)}</span></td>{!params.matter_id && !params.client_id && <td>{clients.name(m.client_id)}</td>}<td><Status value={m.status} /></td><td><Status value={m.transcript_state === "none" ? undefined : m.transcript_state} />{m.transcript_state === "none" && <span className="text-muted">None</span>}</td></tr>)}</tbody></table></div>
    )}</Load>
  );
}

export function Meetings() {
  const { canWrite } = useSession();
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const today = isoDay();
  const events = useGet("/calendar-events", { start: `${today}T00:00:00Z`, end: `${addDays(today, 14)}T00:00:00Z` });
  return (
    <Page title="Meetings" actions={canWrite && <NewMeeting kind="primary" />}>
      <div className="mb-4 grid max-w-2xl gap-3 sm:grid-cols-2">
        <Field def={{ name: "q", label: "Search titles", required: true }} value={q} onChange={(v) => setQ(v as string)} />
        <Field def={{ name: "status", options: ["planned", "prepared", "in_progress", "completed", "cancelled"] }} value={status} onChange={(v) => setStatus(v as string)} />
      </div>
      <Hearings />
      <Section title="Planned and past meetings"><MeetingTable params={{ q, status, limit: 100 }} empty={q || status ? "No meetings match." : "No meetings yet. Plan one, or prepare for an event from your calendar."} /></Section>
      <Section title="Calendar, next two weeks">
        <Load q={events} empty={<Empty>No calendar events. Connect Google Calendar in Settings to see them here.</Empty>}>{(rows) => <ul className="rows">{rows.map((e) => (
          <li key={e.id} className="flex flex-wrap items-center justify-between gap-3 py-2.5"><div><p className="font-medium">{e.title}</p><p className="text-muted">{date(e.starts_at)} {e.all_day ? "all day" : `${time(e.starts_at)}–${time(e.ends_at)}`}{e.recurring_event_id && ", repeats"}{e.organiser && `, ${e.organiser}`}</p></div>
            <span className="flex items-center gap-3"><Status value={e.status === "confirmed" ? undefined : e.status} />{canWrite && e.status !== "cancelled" && <FormBtn text="Prepare" title="Prepare for this event" action="Create meeting" done="Meeting created" initial={{ client_id: e.client_id, meeting_type: "general" }} fields={[{ name: "client_id", label: "Client", type: "client", required: true }, { name: "matter_id", label: "Matter", type: "matter" }, { name: "meeting_type", label: "Type of meeting", options: MEETING_TYPES, required: true }]} save={(v) => post("/calendar-events/{id}/meeting", { id: e.id }, v as never)} />}</span></li>
        ))}</ul>}</Load>
      </Section>
    </Page>
  );
}
