import { useState } from "react";
import { Link } from "react-router-dom";
import { patch, post, put, type S } from "@/lib/api";
import { useAct, useGet } from "@/lib/data";
import { dateTime, label } from "@/lib/format";
import { ApprovalCard } from "@/ui/approval";
import { FormBtn, type FieldDef, type Values } from "@/ui/form";
import { Act, Btn, Dialog, Empty, Facts, Load, Note, Section, Status } from "@/ui/kit";

type Sync = S["SyncOut"];
type Rules = S["Rules"];
type Direction = S["Direction"];
type Way = "to_second" | "to_first";

const SAYS: [keyof Direction, string][] = [["title", "Title"], ["location", "Place"], ["description", "Description"], ["link", "Meeting link"]];
const KINDS: [keyof Direction, string][] = [["include_private", "Private events, as Busy only"], ["include_free", "Events that show you as free"], ["include_declined", "Events that you declined"]];

export function CalendarSync() {
  const q = useGet("/calendar-syncs");
  const calendars = useGet("/calendars").data?.filter((c) => c.is_test && c.is_read && !c.missing_since) ?? [];
  return (
    <>
      <p className="mb-5 max-w-[72ch] text-muted">Stratum can keep two of your calendars in step. You choose what a copy may show, look at a trial run, and approve the exact rules. For now, only test calendars with made-up events can be used.</p>
      <Writing />
      <Conflicts />
      <Section title="Calendars kept in step" action={calendars.length > 1 && <FormBtn wide text="Add two calendars" title="Keep two calendars in step" action="Save" done="Saved. Nothing is copied yet. Next, do a trial run" initial={toForm(null)} intro="This only prepares the rules."
        fields={[{ name: "first", label: "First calendar", required: true, options: calendars.map((c) => [c.id, c.name] as const) }, { name: "second", label: "Second calendar", required: true, options: calendars.map((c) => [c.id, c.name] as const) }, ...rulesFields("the first calendar", "the second calendar")]}
        save={(v) => post("/calendar-syncs", undefined, { first_calendar_id: v.first, second_calendar_id: v.second, rules: toRules(v) })} />}>
        {calendars.length < 2 && !q.data?.length && <Note>First choose two test calendars. In <Link className="text-accent underline" to="/settings/integrations">Connections</Link>, choose Read and then Use as test calendar beside each of them.</Note>}
        <Load q={q} empty={<Empty>No calendars are kept in step.</Empty>}>{(rows) => <>{rows.map((s) => <One key={s.id} s={s} />)}</>}</Load>
      </Section>
    </>
  );
}

function Writing() {
  const q = useGet("/calendar-writing");
  return (
    <Section title="Changing calendars"><Load q={q}>{({ mode }) => mode === "off"
      ? <div className="flex flex-wrap items-center gap-3"><Status value="off">Switched off. Stratum changes no calendar</Status>
        <Act run={() => put("/calendar-writing", undefined, { mode: "test" })} done="Stratum may now change your test calendars" confirm={{ title: "Allow changes to test calendars?", text: "Stratum can then change calendars that you marked as test calendars, and no others. Each synchronisation still needs your approval. Connect each account again with Calendar, read and change.", action: "Allow test calendars" }}>Allow test calendars</Act></div>
      : <div className="flex flex-wrap items-center gap-3"><Status value="active">Only test calendars can be changed</Status><Act kind="danger" run={() => put("/calendar-writing", undefined, { mode: "off" })} done="Switched off. No calendar is changed any more">Switch off all changes</Act></div>}</Load></Section>
  );
}

// --- Rules ------------------------------------------------------------------------------------------------------
const goes = (way: Way) => (v: Values) => v.direction === "both" || v.direction === way;
function rulesFields(first: string, second: string): FieldDef[] {
  const side = (way: Way, from: string, to: string): FieldDef[] => [...SAYS.map(([k, name], n) => ({ name: `${way}.${k}`, type: "check" as const, label: `${name}: show it on copies in ${to}`, when: goes(way), hint: n === 0 ? "With nothing chosen, a copy says only Busy. Events that may be about a client always do." : undefined })),
    ...KINDS.map(([k, name]) => ({ name: `${way}.${k}`, type: "check" as const, label: `Also copy from ${from}: ${name.charAt(0).toLowerCase()}${name.slice(1)}`, when: goes(way) }))];
  return [
    { name: "direction", required: true, options: [["both", "Both ways"], ["to_second", `Only from ${first} to ${second}`], ["to_first", `Only from ${second} to ${first}`]] },
    ...side("to_second", first, second), ...side("to_first", second, first),
    { name: "every_minutes", label: "Look for changes every (minutes)", type: "number", min: 2, required: true }, { name: "ahead_days", label: "Days ahead", type: "number", min: 1, required: true, hint: "At most 180." },
    { name: "delete_copies", type: "check", label: "Delete a copy when its original is deleted" },
  ];
}
function toForm(r: Rules | null): Values {
  const out: Values = { direction: !r || (r.to_second && r.to_first) ? "both" : r.to_second ? "to_second" : "to_first", every_minutes: r?.every_minutes ?? 2, ahead_days: r?.ahead_days ?? 180, delete_copies: r?.delete_copies ?? true };
  for (const way of ["to_second", "to_first"] as const) for (const [k] of [...SAYS, ...KINDS]) out[`${way}.${k}`] = r?.[way]?.[k] ?? false;
  return out;
}
function toRules(v: Values): Rules {
  const side = (way: Way) => (goes(way)(v) ? (Object.fromEntries([...SAYS, ...KINDS].map(([k]) => [k, !!v[`${way}.${k}`]])) as unknown as Direction) : null);
  return { to_second: side("to_second"), to_first: side("to_first"), every_minutes: v.every_minutes, ahead_days: v.ahead_days, delete_copies: !!v.delete_copies };
}
const said = (d: Direction | null | undefined) => {
  if (!d) return "Nothing is copied";
  const shows = SAYS.filter(([k]) => d[k]).map(([, n]) => n.toLowerCase());
  const also = KINDS.filter(([k]) => d[k]).map(([, n]) => n.charAt(0).toLowerCase() + n.slice(1));
  return `${shows.length ? `Shows the time, ${shows.join(", ")}` : "Shows the time and the word Busy"}${also.length ? `. Also copies ${also.join(", ")}` : ""}`;
};

// --- One pair ---------------------------------------------------------------------------------------------------
const STATE: Record<Sync["state"], [string, string]> = { draft: ["draft", "Not started"], active: ["active", "Running"], paused: ["on_hold", "Paused"], held: ["error", "Stopped, needs you"] };
function One({ s }: { s: Sync }) {
  const act = useAct();
  const [approval, setApproval] = useState<S["ApprovalDetail"] | null>(null);
  const runs = useGet("/calendar-syncs/{id}/runs", { id: s.id });
  const id = { id: s.id };
  const name = `${s.first.name} and ${s.second.name}`;
  const ask = (path: "/calendar-syncs/{id}/approval" | "/calendar-syncs/{id}/remove-copies") => act(async () => setApproval(await post(path, id)));
  const changed = !!s.approved_rules && JSON.stringify(s.approved_rules) !== JSON.stringify(s.rules);
  const start = s.state !== "active" || changed;
  return (
    <article className="panel mt-3 p-4" aria-label={name}>
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2"><h3>{name}</h3><Status value={STATE[s.state][0]}>{STATE[s.state][1]}</Status></div>
      {s.held_reason && <div className="mb-3"><Note bad>{s.held_reason}</Note></div>}
      {changed && <div className="mb-3"><Note>You changed the rules. {s.state === "active" ? "The rules that you approved stay in force until you approve these." : "They need a trial run and your approval."}</Note></div>}
      <Facts rows={[["Accounts", `${s.first.account} (${label(s.first.provider)}), ${s.second.account} (${label(s.second.provider)})`], [`To ${s.second.name}`, said(s.rules.to_second)], [`To ${s.first.name}`, said(s.rules.to_first)],
        ["Timing", `About every ${s.rules.every_minutes} minutes, up to ${s.rules.ahead_days} days ahead`], ["Copies", String(s.copies)], !!s.approved_until && ["Approval ends", dateTime(s.approved_until)], ["Last success", dateTime(s.last_success_at) || "Never"], !!s.last_error && ["Last problem", s.last_error]]} />
      {s.awaiting > 0 ? (
        <div className="mt-3 flex flex-wrap gap-2"><Btn kind="primary" onClick={() => ask("/calendar-syncs/{id}/remove-copies")}>Look at the {s.awaiting} copies</Btn>
          <Act run={() => post("/calendar-syncs/{id}/keep-copies", id)} done="The copies stay, and the synchronisation is paused">Keep them all</Act></div>
      ) : (
        <div className="mt-3 flex flex-wrap gap-2">
          {start && <Act kind={s.tried ? undefined : "primary"} run={() => post("/calendar-syncs/{id}/trial", id)} done="The trial run has started. It changes nothing">Trial run</Act>}
          {start && <Btn kind={s.tried ? "primary" : undefined} disabled={!s.tried} title={s.tried ? undefined : "Do a trial run of these rules first"} onClick={() => ask("/calendar-syncs/{id}/approval")}>Review and approve</Btn>}
          {s.state === "active" && <><Act run={() => post("/calendar-syncs/{id}/run", id)} done="Synchronisation started">Synchronise now</Act><Act kind="danger" run={() => post("/calendar-syncs/{id}/pause", id)} done="Paused. The copies stay">Pause</Act></>}
          <FormBtn wide text="Change rules" title={`Rules for ${name}`} action="Save rules" done="Saved. They need a trial run and your approval" initial={toForm(s.rules)} fields={rulesFields(s.first.name, s.second.name)} save={(v) => patch("/calendar-syncs/{id}", id, { rules: toRules(v) }, s.version)} />
          {s.state !== "active" && s.copies > 0 && <Btn kind="danger" onClick={() => ask("/calendar-syncs/{id}/remove-copies")}>Delete the copies</Btn>}
          {s.state !== "active" && <Act kind="quiet" run={() => post("/calendar-syncs/{id}/archive", id)} done="Removed" confirm={{ title: `Stop keeping ${name} in step?`, text: s.copies > 0 ? `${s.copies} copies stay in your calendars. If you do not want them, choose Cancel and delete the copies first.` : "Your events stay as they are.", action: "Remove" }}>Remove</Act>}
        </div>
      )}
      <Load q={runs} empty={<p className="mt-3 text-muted">It has not run yet.</p>}>{(rows) => <details className="mt-3" open={start && rows[0]?.is_trial}><summary className="cursor-pointer font-semibold">{rows[0]?.is_trial ? "Latest trial run" : "Latest runs"}</summary>{rows.slice(0, rows[0]?.is_trial ? 1 : 10).map((r) => <Run key={r.id} r={r} s={s} />)}</details>}</Load>
      {approval && <Dialog wide title={approval.action === "calendar.sync" ? "Approve these rules" : "Approve deleting these copies"} onClose={() => setApproval(null)}><ApprovalCard approval={approval} close={() => setApproval(null)} /></Dialog>}
    </article>
  );
}

const DOES: Record<string, string> = { create: "New copy", change: "Changed copy", delete: "Deleted copy", conflict: "Needs your decision" };
const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
function Run({ r, s }: { r: S["CalendarRunOut"]; s: Sync }) {
  const c = r.counts;
  const main = [count(c.create ?? 0, "new copy", "new copies"), `${c.change ?? 0} changed`, `${c.delete ?? 0} deleted`, !!c.conflict && `${c.conflict} for you to decide`].filter(Boolean).join(", ");
  const rest = Object.entries(c).filter(([k]) => !(k in DOES)).map(([k, n]) => `${label(k)}: ${n}`).join(". ");
  return (
    <div className="mt-2 border-t border-line pt-2">
      <p>{dateTime(r.created_at)}. {r.error ? <span className="text-bad">{r.error}</span> : <>{r.is_trial && "It would make these changes: "}{main}.</>}{rest && <span className="block text-muted">{rest}</span>}</p>
      {!!r.steps.length && <div className="max-h-80 overflow-y-auto" tabIndex={0} role="group" aria-label="What changes"><ul className="rows">{r.steps.map((x, n) => (
        <li key={n} className="py-1.5"><span className="font-medium">{DOES[x.action] ?? label(x.action)} in {x.way === "to_second" ? s.second.name : s.first.name}</span>{x.why && `, because: ${label(x.why).toLowerCase()}`}
          <span className="block text-muted">Original: {x.title === null ? "no longer in Stratum" : `${x.title || "(no title)"}, ${x.when}`}</span>{x.copy_says && <span className="block whitespace-pre-wrap">The copy says: {x.copy_says}</span>}</li>))}</ul></div>}
    </div>
  );
}

// --- What waits for a person ------------------------------------------------------------------------------------
const KIND: Record<string, string> = {
  copy_changed: "You changed a copy", both_changed: "A copy and its original were both changed", copy_deleted: "You deleted a copy", unknown_copy: "An event looks like a copy, but Stratum did not make it in this calendar",
  uncertain: "The provider did not confirm a change", failed: "A copy could not be written after several attempts",
};
const CHOICE: Record<string, [string, string]> = { restore: ["Restore the copy", "The copy is written again as the rules say"], keep: ["Leave it as it is", "Left as it is"], check: ["Check again", "Checking with the provider"] };
function Conflicts() {
  const rows = useGet("/calendar-conflicts").data;
  if (!rows?.length) return null;
  const open = rows.filter((c) => c.open);
  const left = rows.filter((c) => !c.open);
  const list = (xs: typeof rows) => <ul className="rows">{xs.map((c) => (
    <li key={c.id} className="flex flex-wrap items-start justify-between gap-2 py-2"><span className="min-w-0"><span className="font-medium">{KIND[c.kind] ?? label(c.kind)}</span> <span className="text-muted">in {c.calendar}</span>
      {c.original && <span className="block text-muted">Original: {c.original}</span>}{c.copy && <span className="block text-muted">{c.kind === "unknown_copy" ? "Event" : "Copy"}: {c.copy}</span>}</span>
      <span className="flex flex-wrap gap-2">{c.choices.map((x) => <Act key={x} run={() => post("/calendar-conflicts/{id}/settle", { id: c.id }, { choice: x as "keep" })} done={CHOICE[x]?.[1]}>{CHOICE[x]?.[0] ?? label(x)}</Act>)}</span></li>))}</ul>;
  return <>{!!open.length && <Section title="Needs your decision">{list(open)}<p className="mt-2 max-w-[72ch] text-muted">Whatever you choose, your original events are never changed.</p></Section>}{!!left.length && <Section title="Copies that you left deleted or changed">{list(left)}</Section>}</>;
}
