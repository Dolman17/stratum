"""Synthetic clients and cases for demonstration and browser tests. Every name here is invented."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..context import Ctx
from ..errors import conflict, not_found
from ..jobs import drain
from . import documents, ingestion, meetings, richtext, settlement, workflow

HANDBOOK = """Thornbury Joinery: Disciplinary policy (synthetic example)

1. Investigation
An investigator who was not involved in the events gathers the facts before any hearing is arranged.

2. Notice
Employees receive at least five working days' written notice of a disciplinary hearing, with copies of the evidence.

3. Stock control
Every movement of stock out of the workshop must be recorded in the stock log on the same day.
"""
STATEMENT_A = """Witness statement: Priya Nandakumar (synthetic example)

I am the workshop supervisor. On Tuesday 3 March I arrived at 7.40am.
I saw Callum Reddy load four oak panels into his van at about 5.15pm.
I did not see him sign the stock log. I spoke to him the next morning and he said he had permission.
"""
STATEMENT_B = """Witness statement: Owen Fairweather (synthetic example)

I manage deliveries. Callum told me on Monday 2 March that the panels were surplus and that he was taking them to the Hartley site.
I agreed that he could take them. I did not tell anyone else about this and I did not write it down.
The stock log was full that week, so people were using a loose sheet.
"""
TRANSCRIPT = """00:00:02 Investigator: Thank you for coming. This is a fact-finding meeting, not a hearing.
00:00:11 Callum Reddy: That's fine. I understand.
00:00:16 Investigator: Did you take four oak panels from the workshop on 3 March?
00:00:24 Callum Reddy: Yes. Owen told me they were surplus and I could take them to the Hartley site.
00:00:38 Investigator: Did you record that in the stock log?
00:00:44 Callum Reddy: The log was full. I wrote it on the loose sheet that was by the door.
00:00:57 Investigator: Do you know where that sheet is now?
00:01:03 Callum Reddy: No. I looked for it last week and it was gone.
"""


def load(db: Session, email: str) -> dict[str, Any]:
    user = db.scalar(select(m.User).where(m.User.email == email.lower(), m.User.role == "owner"))
    if user is None:
        raise not_found()
    if db.scalar(select(m.Client.id).limit(1)):
        raise conflict("not_empty", "Demonstration data is only added to an empty installation")
    ctx, at = Ctx(db, user), m.now()
    day = timedelta(days=1)

    def add(row: Any) -> Any:
        ctx.check_refs(row)
        db.add(row)
        db.flush()
        return row

    def source(client: m.Client, title: str, text: str, kind: str = "document", matter: m.Matter | None = None) -> m.SourceVersion:
        _, v = ingestion.add_source(db, ingestion.bytes_io(text.encode()), f"{title}.txt", title=title, client_id=client.id, matter_id=matter.id if matter else None, kind=kind, provider="upload")
        return v

    def matter(client: m.Client, type_: str, subtype: str, title: str, **kw: Any) -> m.Matter:
        row = add(m.Matter(client_id=client.id, type=type_, subtype=subtype, title=title, reference=workflow.next_reference(db), stage=workflow.stages(db, type_, subtype)[0], owner_id=user.id, **kw))
        workflow.history(ctx, row, "stage", None, row.stage, None)
        return row

    joinery = add(m.Client(name="Thornbury Joinery (synthetic)", status="active", sector="Manufacturing", synthetic=True, email_domains=["thornburyjoinery.example"], commercial_scope="Retained HR advice, 12 hours a month",
                           communication_preferences="Email first. Call for anything urgent.", recurring_meetings="First Monday of the month, 10:00"))  # fmt: skip
    clinic = add(m.Client(name="Brackenfield Clinics (synthetic)", status="active", sector="Healthcare", synthetic=True, email_domains=["brackenfield.example"], commercial_scope="Independent investigations"))
    mara = add(m.Contact(client_id=joinery.id, name="Mara Ellison", role_title="Operations director", email="mara@thornburyjoinery.example", is_primary=True))
    owen = add(m.Contact(client_id=joinery.id, name="Owen Fairweather", role_title="Delivery manager", email="owen@thornburyjoinery.example"))
    add(m.ClientRelationship(client_id=joinery.id, contact_id=owen.id, related_contact_id=mara.id, kind="reports_to"))
    add(m.Contact(client_id=clinic.id, name="Tomasz Wren", role_title="People lead", email="tomasz@brackenfield.example", is_primary=True))
    handbook = source(joinery, "Disciplinary policy", HANDBOOK, "policy")
    policy = add(m.ClientPolicy(client_id=joinery.id, title="Disciplinary policy"))
    add(m.ClientPolicyVersion(client_id=joinery.id, policy_id=policy.id, number=1, source_version_id=handbook.id, effective_from=(at - 400 * day).date(), approved_at=at, approved_by=user.id))

    case = matter(joinery, "er_case", "disciplinary", "Removal of oak panels without a stock record", summary="Four oak panels left the workshop on 3 March. The client asks whether the stock procedure was followed.",
                  next_action="Ask who collected the loose stock sheet", next_action_due=at + 2 * day)  # fmt: skip
    add(m.Participant(client_id=joinery.id, matter_id=case.id, name="Callum Reddy", role="subject"))
    priya = add(m.Participant(client_id=joinery.id, matter_id=case.id, name="Priya Nandakumar", role="witness"))
    add(m.Participant(client_id=joinery.id, matter_id=case.id, name="Owen Fairweather", role="witness", contact_id=owen.id))
    took = add(m.Allegation(client_id=joinery.id, matter_id=case.id, number=1, text="On 3 March, Callum Reddy removed four oak panels without permission.", policy_reference="Disciplinary policy, section 3"))
    logged = add(m.Allegation(client_id=joinery.id, matter_id=case.id, number=2, text="Callum Reddy did not record the removal in the stock log.", policy_reference="Disciplinary policy, section 3"))
    a, b = source(joinery, "Statement of Priya Nandakumar", STATEMENT_A, matter=case), source(joinery, "Statement of Owen Fairweather", STATEMENT_B, matter=case)
    db.commit()
    drain(db, "ingestion", 100)
    from .evidence import prepare_link

    for allegation, version, relation, quote, person in (
        (took, a, "supports", "I saw Callum Reddy load four oak panels into his van at about 5.15pm.", priya), (took, b, "contradicts", "I agreed that he could take them.", None),
        (logged, a, "supports", "I did not see him sign the stock log.", priya), (logged, b, "context", "The stock log was full that week, so people were using a loose sheet.", None),
    ):  # fmt: skip
        link = m.EvidenceLink(client_id=joinery.id, matter_id=case.id, allegation_id=allegation.id, source_version_id=version.id, relation=relation, quote=quote, participant_id=person.id if person else None, locator={})
        prepare_link(ctx, link)
        add(link)
    add(m.EvidenceGap(client_id=joinery.id, matter_id=case.id, allegation_id=logged.id, kind="missing", description="The loose stock sheet has not been found."))
    for days, text, cited, kind in ((24, "Owen Fairweather says he agreed that the panels could go to the Hartley site.", b, "document"), (23, "Four oak panels loaded into a van at about 5.15pm.", a, "document"), (21, "Mara Ellison asked for advice.", None, "call")):
        add(m.ChronologyEvent(client_id=joinery.id, matter_id=case.id, occurred_at=at - days * day, precision="day", event_type=kind, text=text, source_version_id=cited.id if cited else None, verification="verified" if cited else "unverified", author_id=user.id))

    meeting = add(m.Meeting(client_id=joinery.id, matter_id=case.id, title="Fact-finding meeting with Callum Reddy", starts_at=at - 3 * day, ends_at=at - 3 * day + timedelta(minutes=45), meeting_type="investigation_interview", status="completed",
                            capture_mode="none", capture_permission="granted", permission_note="Everyone agreed to a transcript", checklist=meetings.new_checklist("investigation_interview")))  # fmt: skip
    meetings.import_transcript(db, meeting, "meeting.txt", TRANSCRIPT.encode())
    soon = (at + day).replace(hour=10, minute=0, second=0, microsecond=0)
    planned = add(m.Meeting(client_id=joinery.id, matter_id=case.id, title="Follow-up with Owen Fairweather", starts_at=soon, ends_at=soon + timedelta(minutes=30), meeting_type="investigation_interview", checklist=meetings.new_checklist("investigation_interview")))
    for n, text in enumerate(("When did you agree that the panels could be moved?", "Who else knew about the loose stock sheet?")):
        add(m.MeetingQuestion(client_id=joinery.id, matter_id=case.id, meeting_id=planned.id, position=n, text=text))
    add(m.Meeting(client_id=joinery.id, title="Monthly retained review", starts_at=at + timedelta(hours=1), ends_at=at + timedelta(hours=2), meeting_type="client_review"))

    query = matter(joinery, "advisory", "general", "Changing shift start times", summary="The client wants to move the early shift from 7.00am to 6.30am.")
    add(m.Advice(client_id=joinery.id, matter_id=query.id, question="Can we change shift start times without agreement?", draft="Check the contract for a variation clause first. Then consult the affected employees before any change.", status="draft"))
    review = matter(clinic, "assignment", "investigation", "Independent grievance investigation", role="Independent investigator")
    add(m.Assignment(client_id=clinic.id, matter_id=review.id, role="investigator", appointed_by="Tomasz Wren", in_scope="Whether rota changes were communicated fairly", out_of_scope="Any sanction or outcome", conflict_status="clear", conflict_checked_at=at))
    retained = matter(joinery, "retained", "general", "Handbook refresh", next_action="Send the updated absence policy for comment", next_action_due=at + 6 * day)
    exit_ = matter(joinery, "advisory", "settlement", "Proposed agreed exit")
    deal = add(m.Settlement(client_id=joinery.id, matter_id=exit_.id, employee_name="Jonah Pryce"))
    add(m.SettlementTerm(client_id=joinery.id, settlement_id=deal.id, category="compensation", description="Ex gratia payment", basis="discretionary", amount=Decimal("6000.00"), tax_treatment="review_required"))
    add(m.SettlementTerm(client_id=joinery.id, settlement_id=deal.id, category="non_financial", description="Agreed reference", basis="discretionary"))
    settlement.run(ctx, deal, settlement.Inputs(termination_date=(at + 30 * day).date(), annual_salary=Decimal("31200.00"), unworked_notice_weeks=Decimal(4), holiday_days_owed=Decimal("3.5")))

    add(m.Task(client_id=joinery.id, matter_id=case.id, title="Ask Mara for the loose stock sheet", owner_id=user.id, due_at=at + timedelta(hours=4), priority="high"))
    add(m.Task(client_id=joinery.id, matter_id=case.id, title="Signed statement from Priya", owner_id=user.id, state="waiting", waiting_for="Priya Nandakumar"))
    add(m.Task(client_id=clinic.id, matter_id=review.id, title="Agree terms of reference", owner_id=user.id, due_at=at - day))
    add(m.Task(client_id=joinery.id, matter_id=retained.id, title="Draft absence policy changes", owner_id=user.id, due_at=at + 5 * day))
    add(m.Deadline(client_id=joinery.id, matter_id=case.id, title="Send hearing papers if a hearing is arranged", due_at=at + 4 * day, basis="policy", source="Disciplinary policy, section 2"))
    add(m.Commitment(client_id=joinery.id, matter_id=case.id, direction="theirs", text="Mara will send the March stock log", due_at=at + day, source="Call"))
    add(m.Commitment(client_id=joinery.id, matter_id=query.id, direction="ours", text="Reply on shift changes", due_at=at + 2 * day, source="Call"))

    phone = add(m.Email(client_id=joinery.id, channel="phone", subject="Call from Mara about shift start times", participants=["Mara Ellison"], status="triaged", match_status="confirmed", urgency="normal"))
    db.add(m.EmailMessage(client_id=joinery.id, email_id=phone.id, sender="Mara Ellison", body_text="Mara wants to move the early shift to 6.30am from next month. She asked whether everyone has to agree."))
    template = add(m.Template(name="General letter", doc_type="letter"))
    body = richtext.from_text("{{ recipient_name }}\n\nDear {{ recipient_name }}\n\n{{ letter_body }}\n\nYours sincerely\n\n{{ sender_name }}")
    tv = add(m.TemplateVersion(template_id=template.id, number=1, content=body, status="approved", approved_at=at, variables=[{"name": n, "label": n.replace("_", " ").capitalize(), "required": True} for n in richtext.variables_in(body)]))
    letter = add(m.Document(client_id=joinery.id, matter_id=case.id, title="Invitation to a fact-finding meeting", doc_type="letter", template_version_id=tv.id, current_number=0))
    documents.add_version(ctx, letter, body, {"recipient_name": "Callum Reddy", "sender_name": user.display_name}, "Created from template")
    start = at - 2 * day
    add(m.TimeEntry(client_id=joinery.id, matter_id=case.id, user_id=user.id, starts_at=start, ends_at=start + timedelta(minutes=90), seconds=5400, category="advice", description="Reviewed statements", origin="manual", status="approved"))
    db.commit()
    drain(db, "ingestion", 100)
    return {"clients": 2, "matters": 5}
