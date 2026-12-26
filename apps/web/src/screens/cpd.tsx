import { useState } from "react";
import { download, patch, post, type S } from "@/lib/api";
import { useAct, useGet, useSession } from "@/lib/data";
import { date, duration, isoDay, label } from "@/lib/format";
import { Field, FormBtn, type FieldDef } from "@/ui/form";
import { Act, Btn, Empty, Facts, Load, Note, Page, Section, Status } from "@/ui/kit";

const fields: FieldDef[] = [
  { name: "title", required: true }, { name: "kind", options: ["learning", "experience", "study_suggestion"], required: true }, { name: "occurred_on", label: "Date", type: "date", required: true }, { name: "minutes", type: "number", min: 0 }, { name: "objective", label: "What you wanted to learn", type: "textarea", rows: 2 },
  { name: "summary", label: "What you did", type: "textarea", rows: 4, hint: "Leave out names and anything that points to a client or an employee." }, { name: "reflection", label: "What changed in your practice", type: "textarea", rows: 4 },
];
export function Cpd() {
  const { canWrite, owner } = useSession();
  const [year, setYear] = useState(isoDay().slice(0, 4));
  const [status, setStatus] = useState("");
  const q = useGet("/cpd", { status });
  const ideas = useGet("/cpd/suggestions", undefined, { enabled: owner }).data as { title: string; basis: string }[] | undefined;
  const act = useAct();
  const New = ({ text, initial, kind }: { text: string; initial?: object; kind?: "primary" }) => <FormBtn kind={kind ?? "quiet"} text={text} title="CPD entry" action="Save entry" done="Entry saved as a draft" creating initial={{ kind: "learning", occurred_on: isoDay(), minutes: 60, ...initial }} fields={fields} save={(v) => post("/cpd", undefined, v as never)} />;
  return (
    <Page title="CPD" actions={canWrite && <New text="Add entry" kind="primary" />}>
      <div className="mb-5 max-w-3xl"><Note>CPD records leave the client file, so they must not identify anyone. Stratum looks for known names, but you confirm each entry yourself.</Note></div>
      <div className="grid gap-x-10 xl:grid-cols-[minmax(0,2fr)_minmax(260px,1fr)]">
        <Section title="Entries" action={<div className="flex items-end gap-2"><input className="input !w-24" type="number" aria-label="Year to export" min={2000} max={2100} value={year} onChange={(e) => setYear(e.target.value)} /><Btn onClick={() => act(() => download("/cpd/export", { start: `${year}-01-01`, end: `${year}-12-31` }, `cpd-${year}.docx`), "Exported")}>Export approved entries</Btn></div>}>
          <div className="mb-3 max-w-56"><Field def={{ name: "status", none: "Every status", options: ["draft", "approved"] }} value={status} onChange={(v) => setStatus(v as string)} /></div>
          <Load q={q} empty={<Empty>No CPD entries yet. Record learning while it is fresh.</Empty>}>{(rows) => <ul className="rows">{rows.map((e: S["CpdDetail"]) => (
            <li key={e.id} className="py-4"><div className="flex flex-wrap items-start justify-between gap-2"><div><h3>{e.title}</h3><p className="text-muted">{label(e.kind)}, {date(e.occurred_on)}, {duration(e.minutes * 60)}</p></div><Status value={e.status} /></div>
              <div className="mt-2 max-w-[72ch]"><Facts rows={[["Aim", e.objective], ["What you did", e.summary], ["Reflection", e.reflection]]} /></div>
              {e.anonymisation_flags.length > 0 && <p className="mt-2"><Status value="flagged">May identify: {e.anonymisation_flags.join(", ")}</Status></p>}
              {canWrite && <div className="mt-2 flex flex-wrap gap-2"><FormBtn text="Edit" title="Edit entry" action="Save entry" done="Entry saved" initial={e} fields={fields} save={(v) => patch("/cpd/{id}", { id: e.id }, v, e.version)} />{e.status === "draft" && <FormBtn text="Approve" title="Approve this entry" action="Approve entry" done="Entry approved" fields={[{ name: "confirm_anonymised", label: "I have read it, and nobody can be identified from it", type: "check" }]} save={(v) => post("/cpd/{id}/approve", { id: e.id }, v as never, e.version)} />}<Act kind="quiet" run={() => post("/cpd/{id}/archive", { id: e.id }, undefined, e.version)} done="Entry archived">Archive</Act></div>}</li>
          ))}</ul>}</Load>
        </Section>
        {owner && <Section title="Ideas from recent work">{ideas?.length ? <ul className="rows">{ideas.map((i) => <li key={i.title} className="py-2"><p>{i.title}</p><p className="text-muted">{i.basis}</p>{canWrite && <New text="Plan this" initial={{ title: i.title, kind: "study_suggestion", minutes: 0 }} />}</li>)}</ul> : <p className="text-muted">Suggestions appear once you have matters on file. They use only the kind of work, never its content.</p>}</Section>}
      </div>
    </Page>
  );
}
