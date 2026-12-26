import { patch, post } from "@/lib/api";
import { useGet, useSession } from "@/lib/data";
import { dateTime, label } from "@/lib/format";
import { FormBtn, type FieldDef } from "@/ui/form";
import { Act, Empty, Facts, Load, Note, Section, Status } from "@/ui/kit";
import { Due } from "@/ui/records";
import { ASSIGNMENT_ROLES } from "./matters";
import type { TabProps } from "./matter";

const LIMITS: Record<string, string> = {
  investigator: "You establish facts. Stratum will not record a sanction or a hearing decision in an investigator's assignment.", hearing_chair: "You decide the outcome after the hearing. Stratum never proposes a sanction.",
  appeal_chair: "You decide the appeal. You must not have taken part in the original decision.", mediator: "You help the parties to reach their own agreement. Mediation notes stay out of any investigation.",
};
export function AssignmentTab({ m, open }: TabProps) {
  const { owner } = useSession();
  const q = useGet("/assignments", { matter_id: m.id, limit: 1 });
  return (
    <Load q={q} empty={<Empty>No appointment is recorded for this matter.</Empty>}>
      {({ items: [a] }) => {
        const edit = (text: string, title: string, fields: FieldDef[], done: string) => open && <FormBtn wide text={text} title={title} action="Save" done={done} initial={a} fields={fields} save={(v) => patch("/assignments/{id}", { id: a.id }, v, a.version)} />;
        const body = (v?: string | null, none = "Not written yet.") => (v ? <div className="max-w-[72ch] whitespace-pre-wrap">{v}</div> : <p className="text-muted">{none}</p>);
        return (
          <div className="max-w-[900px]">
            <div className="mb-6"><Note>{LIMITS[a.role]}</Note></div>
            <Section title="Appointment" action={edit("Edit appointment", "Edit appointment", [{ name: "role", options: ASSIGNMENT_ROLES, required: true }, { name: "appointed_by", label: "Appointed by" }, { name: "due_at", label: "Report due", type: "datetime" }, { name: "deliverables", type: "textarea", rows: 3 }], "Appointment saved")}>
              <Facts rows={[["Role", label(a.role)], ["Appointed by", a.appointed_by], ["Due", a.due_at && <Due key="d" at={a.due_at} />], ["Deliverables", a.deliverables]]} />
            </Section>
            <Section title="Conflict check" action={edit("Record conflict check", "Conflict check", [{ name: "conflict_status", label: "Result", required: true, options: [["not_checked", "Not checked"], ["clear", "Clear: no conflict found"], ["declared", "Conflict declared"], ["resolved", "Declared and resolved"]] }, { name: "conflict_details", label: "What you checked, and what you found", type: "textarea", required: true }], "Conflict check saved")}>
              <Status value={a.conflict_status}>{label(a.conflict_status)}{a.conflict_checked_at && ` on ${dateTime(a.conflict_checked_at)}`}</Status><div className="mt-2">{body(a.conflict_details, "Record this before you start. The assignment cannot move on without it.")}</div>
            </Section>
            <Section title="Terms of reference" action={<>{edit("Edit terms", "Terms of reference", [{ name: "terms_of_reference", label: "Terms", type: "textarea", rows: 8, required: true }, { name: "in_scope", label: "In scope", type: "textarea", required: true }, { name: "out_of_scope", label: "Out of scope", type: "textarea" }], "Terms saved")}{owner && open && !a.terms_approved_at && <Act kind="primary" run={() => post("/assignments/{id}/approve-terms", { id: a.id }, undefined, a.version)} done="Terms approved">Approve terms</Act>}</>}>
              {body(a.terms_of_reference)}<div className="mt-3"><Facts rows={[["In scope", a.in_scope], ["Out of scope", a.out_of_scope]]} /></div>{a.terms_approved_at && <p className="mt-3"><Status value="approved">Approved {dateTime(a.terms_approved_at)}</Status></p>}
            </Section>
            <Section title="Plan" action={edit("Edit plan", "Plan", [{ name: "plan", label: "People to see, evidence to collect, and order of work", type: "textarea", rows: 10 }], "Plan saved")}>{body(a.plan)}</Section>
            {a.role !== "investigator" && <Section title={a.role === "mediator" ? "Session outline" : "Hearing script"} action={edit("Edit script", "Script", [{ name: "script", type: "textarea", rows: 14, hint: "Opening, rights of the parties, order of questions, adjournment and closing." }], "Script saved")}>{body(a.script)}</Section>}
            <Section title="Handover" action={<>{edit("Edit handover", "Handover", [{ name: "handover", type: "textarea", rows: 8, required: true, hint: "What is delivered, what stays open, and who holds the evidence." }], "Handover saved")}{owner && open && a.handover && !a.handover_approved_at && <Act kind="primary" run={() => post("/assignments/{id}/approve-handover", { id: a.id }, undefined, a.version)} done="Handover approved">Approve handover</Act>}</>}>
              {body(a.handover)}{a.handover_approved_at && <p className="mt-3"><Status value="approved">Approved {dateTime(a.handover_approved_at)}</Status></p>}
            </Section>
          </div>
        );
      }}
    </Load>
  );
}
