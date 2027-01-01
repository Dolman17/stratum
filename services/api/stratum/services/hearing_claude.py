"""Claude looks across the evidence of one hearing, after the model on this server has read it.

Nobody is there to approve the text at four in the morning, so the owner approves the terms when they confirm the hearing: which hearing,
which provider, what kind of text and how much it may cost. Every run compares itself with those terms. The owner chooses
whether Claude only reviews short quotations, or also reads the documents and writes the script (hearing_reader). In both cases the name of the
person the hearing is about is replaced, and the review is a suggestion that the script does not wait for."""

from __future__ import annotations

import html
import re
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import jsonschema
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import approvals
from .. import models as m
from ..ai import ollama, prompts, redaction, registry, runner, verify
from ..ai.keep_out import Guard, Hider
from ..context import Ctx
from ..crypto import canonical_hash, encrypt_json
from ..errors import ApiError, conflict, invalid
from ..events import emit
from ..jobs import Permanent, enqueue, job
from . import analysis, citations, hearing_settings, hearings, policies, scripts, search
from .ops import governance_signed_off

ACTION = "hearing.claude"
PROVIDER = "anthropic"
TASKS = ("hearing_review", "hearing_read", "hearing_script", "hearing_policies")
MOST_TOKENS = 40_000
KINDS = ("allegation", "account", "supporting", "conflicting", "mitigation", "policy", "chronology", "correspondence", "deadline", "action", "gap")  # A list of people is never sent.
FULL = "The whole text and the titles of the case documents, also about health and other sensitive matters, the allegations, and later short quotations with the planned questions. Names and contact details are replaced first, and the name of the person the hearing is about is never sent"
SENDS = "Short quotations from the case documents with what was found about each, the allegations, and the questions already planned. Never whole files. Names and contact details are replaced first"
# Wide on purpose: when in doubt, a passage stays here.
SENSITIVE = re.compile(
    r"\b(?:health\w*|medic\w*|ill(?:ness)?|sick\w*|disab\w*|impair\w*|pregnan\w*|matern\w*|miscarr\w*|diagnos\w*|symptom\w*|surg(?:ery|ical)\w*|hospital\w*|doctor\w*|GPs?|clinic\w*|therap\w*|counsell\w*|occupational health|"
    r"mental\w*|depress\w*|anxi\w*|stress\w*|suicid\w*|self-harm\w*|autis\w*|adhd|dyslexi\w*|epilep\w*|cancer|diabet\w*|asthma\w*|injur\w*|alcohol\w*|drugs?|addict\w*|"
    r"religio\w*|muslim\w*|christian\w*|jewish|hindu\w*|sikh\w*|faith|race|racis\w*|racial\w*|ethnic\w*|nationality|sexual\w*|gay|lesbian|bisexual|transgender|gender reassignment|"
    r"trade union\w*|union (?:rep\w*|member\w*)|political\w*|convict\w*|criminal\w*|genetic\w*|biometric\w*)\b", re.I
)  # fmt: skip
SOURCE = re.compile(r'<source id="(S\d+)" title="[^"]*">\n(.*?)\n</source>', re.S)

LABELLED = re.compile(r'<source id="S\d+" title="([^"]*)">\n(.*?)\n</source>', re.S)


# --- The approval -------------------------------------------------------------------------------------------------
def unavailable(db: Session, client_id: uuid.UUID | None = None) -> str | None:
    """Why Claude cannot be used for hearings now. Empty when it can."""
    s = hearing_settings.load(db)
    if not s.claude_review and s.engine != "claude":
        return "Claude is switched off for hearings in Settings, Meetings and hearings"
    try:
        registry.external_model(db, PROVIDER)
    except ApiError as exc:
        return exc.message
    client = db.get(m.Client, client_id) if client_id else None
    if client is not None and not client.synthetic and not governance_signed_off(db):
        return "Governance sign-off is not recorded, so only made-up clients may be sent"
    return None


def most(s: hearing_settings.HearingSettings) -> Decimal:
    return s.claude_full_max_cost if s.engine == "claude" else s.claude_max_cost


def subject(db: Session, matter_id: uuid.UUID, plan: m.HearingPlan | None = None) -> list[str]:
    """Everything the person this hearing is about is known to be called."""
    P = m.Participant
    out: list[str] = []
    for p in db.scalars(select(P).where(P.matter_id == matter_id, P.role == "subject", P.archived_at.is_(None)).order_by(P.created_at)):
        contact = db.get(m.Contact, p.contact_id) if p.contact_id else None
        out += [p.name, *([contact.name] if contact else [])]
    return [x for x in dict.fromkeys([*out, *((plan.claude_names or []) if plan else [])]) if Guard([x]).words]


def terms(meeting: m.Meeting, s: hearing_settings.HearingSettings) -> dict[str, Any]:
    full = s.engine == "claude"
    return {"hearing": str(meeting.id), "case": str(meeting.matter_id), "provider": PROVIDER, "reads": full, "sends": FULL if full else SENDS, "names_replaced": True, "sensitive": full or s.claude_health, "most": f"{most(s):.2f}", "ends": "When the hearing starts, or when you withdraw it"}


def approve(ctx: Ctx, plan: m.HearingPlan, meeting: m.Meeting) -> None:
    """The owner's own act, for this hearing and this case only. Nothing wider follows from it."""
    ctx.require_owner()
    if reason := unavailable(ctx.db, meeting.client_id):
        raise conflict("claude_unavailable", reason)
    if meeting.matter_id is None or plan.chair != "me" or plan.confirmed_at is None:
        raise conflict("not_confirmed", "Confirm the case and that you chair this hearing first")
    if meeting.starts_at <= m.now() or plan.state in hearings.UNDER_WAY:
        raise conflict("too_late", "This hearing has started, so there is nothing left to prepare")
    if not subject(ctx.db, meeting.matter_id, plan):
        raise invalid("Enter the name of the person this hearing is about, so that it can be kept out of everything that is sent", claude_names="Required")
    s = hearing_settings.load(ctx.db)
    data = terms(meeting, s)
    row = approvals.request(ctx, ACTION, plan.id, data, data, meeting.client_id)
    row.expires_at = meeting.starts_at + timedelta(days=60)  # Room for a new date. The start of the hearing ends it in any case.
    plan.claude_approval_id = approvals.decide(ctx, row, True, row.payload_hash).id
    run = ctx.db.scalar(select(m.PreparationRun).where(m.PreparationRun.meeting_id == meeting.id).order_by(m.PreparationRun.created_at.desc()).limit(1))
    ctx.db.flush()
    more = analysis.plan_all(ctx.db, meeting.matter_id, "interactive") if data["reads"] and s.analyse_documents else 0  # What was read already is not read again.
    if run is not None and run.status in hearings.PREPARED and not (more and s.refresh_evidence):  # Prepared already, so it need not wait for the next time.
        enqueue(ctx.db, "hearing.claude", {"run_id": str(run.id)}, client_id=run.client_id, matter_id=run.matter_id, max_attempts=1, idempotency_key=f"claude:{run.id}:{row.id}")


def withdraw(ctx: Ctx, plan: m.HearingPlan) -> None:
    row = ctx.db.get(m.Approval, plan.claude_approval_id) if plan.claude_approval_id else None
    if row is None:
        return
    if row.status == "approved":
        row.status = "expired"
    plan.claude_approval_id = None
    ctx.audit("hearing.claude_withdrawn", plan)


def approval_of(db: Session, plan: m.HearingPlan, meeting: m.Meeting) -> m.Approval | None:
    """The approval in force, or nothing when it ended, was changed or was given for another case."""
    row = db.get(m.Approval, plan.claude_approval_id, populate_existing=True) if plan.claude_approval_id else None
    if row is None or row.action != ACTION or row.target_id != str(plan.id) or row.status != "approved" or row.expires_at <= m.now():
        return None
    if row.payload_hash != canonical_hash(row.summary) or row.summary["hearing"] != str(meeting.id) or row.summary["case"] != str(meeting.matter_id):
        return None
    who = db.get(m.User, row.approver_id) if row.approver_id else None
    return row if who is not None and who.is_active and who.role == "owner" else None


def _refusal(db: Session, plan: m.HearingPlan | None, meeting: m.Meeting) -> str | None:
    if plan is None or approval_of(db, plan, meeting) is None:
        return "There is no approval in force for this hearing"
    if plan.state in hearings.UNDER_WAY or meeting.starts_at <= m.now():
        return "The hearing has started"
    halt = hearings._stopped(db, plan, meeting)
    return halt[1] if halt else unavailable(db, meeting.client_id)


def reading(db: Session, matter_id: uuid.UUID, meeting_id: uuid.UUID | None = None) -> tuple[m.HearingPlan, m.Meeting, m.Approval] | None:
    """The hearing of this case whose approval lets Claude read the documents now, or nothing."""
    if hearing_settings.load(db).engine != "claude":
        return None
    P, M = m.HearingPlan, m.Meeting
    rows = select(P, M).join(M, M.id == P.meeting_id).where(M.matter_id == matter_id, P.claude_approval_id.is_not(None)).order_by(M.starts_at, M.id).execution_options(populate_existing=True)
    if meeting_id is not None:
        rows = rows.where(M.id == meeting_id)
    for plan, meeting in db.execute(rows).tuples():
        row = approval_of(db, plan, meeting)
        if row is not None and row.summary.get("reads") and _refusal(db, plan, meeting) is None and subject(db, matter_id, plan) and spent(db, meeting.id) < Decimal(row.summary["most"]):
            return plan, meeting, row
    return None


def spent(db: Session, meeting_id: uuid.UUID) -> Decimal:
    """Everything Claude did for this hearing. A request whose answer was lost counts at its highest cost."""
    A, R = m.AiJob, m.AiRun
    mine = (A.task.in_(TASKS), A.target["meeting_id"].astext == str(meeting_id))
    known = db.scalar(select(func.coalesce(func.sum(R.cost), 0)).join(A, A.id == R.ai_job_id).where(*mine)) or Decimal(0)
    lost = db.scalar(select(func.coalesce(func.sum(A.estimated_cost), 0)).where(*mine, A.target["unknown_cost"].astext == "true", ~select(R.id).where(R.ai_job_id == A.id).exists())) or Decimal(0)
    return known + lost


def _of(meeting_id: uuid.UUID) -> tuple[Any, ...]:
    return m.AiJob.task == "hearing_review", m.AiJob.target["meeting_id"].astext == str(meeting_id)


# --- What is sent -------------------------------------------------------------------------------------------------
class Package:
    """The passages for one request, in the order in which they matter, and a count of what stays here."""

    def __init__(self, sensitive: bool, room: int):
        self.sensitive, self.room = sensitive, room
        self.items: list[tuple[str, str, dict[str, Any]]] = []
        self.held = self.left = self.used = 0

    def add(self, label: str, text: str, **locator: Any) -> None:
        if not text.strip():
            return
        if not self.sensitive and SENSITIVE.search(f"{label} {text}"):
            self.held += 1
            return
        size = search.tokens(label + text) + 40
        if self.used + size > self.room:
            self.left += 1
            return
        self.used += size
        self.items.append((label[:600], text, locator))


def collect(db: Session, meeting: m.Meeting, plan: m.HearingPlan, matter: m.Matter, sensitive: bool, room: int) -> tuple[Package, scripts.Builder]:
    p, S = Package(sensitive, room), m.CaseSuggestion
    docs = policies.for_script(db, matter.id)
    b = scripts.Builder(db, meeting, matter, plan.hearing_type, docs)
    issues = scripts.issues(db, matter, plan.hearing_type, b.live)
    for x in issues:
        p.add(f"Context: {x['title']}", x["text"])
    seen: set[uuid.UUID] = set()

    def quote(c: m.Citation, what: str, section: str | None) -> None:
        if c.id in seen or not c.quote.strip():
            return
        seen.add(c.id)
        page = f", page {c.locator['page']}" if c.locator.get("page") else ""
        p.add(f"{c.reference}{page}: {what}", c.quote, citation_id=str(c.id), section=section)

    for x in issues:
        if x["allegation_id"]:
            E = m.EvidenceLink
            for e in db.scalars(select(E).where(E.allegation_id == x["allegation_id"], E.archived_at.is_(None), E.source_version_id.in_(b.live)).order_by(E.created_at)):
                d = next(d for d in docs if d.version and d.version.id == e.source_version_id)
                if c := b.cite(d.reference, e.quote or ""):
                    quote(c, f"{e.relation} {x['title']}, linked by the chair", x["id"])
    found = select(S, m.Citation).join(m.Citation, m.Citation.id == S.citation_id).where(S.matter_id == matter.id, S.kind.in_(KINDS), S.status != "dismissed", m.Citation.matter_id == matter.id, m.Citation.source_version_id.in_(b.live))
    rows = list(db.execute(found.order_by(S.created_at, S.id)).tuples())
    for s, c in sorted(rows, key=lambda r: (r[0].status == "proposed", KINDS.index(r[0].kind))):  # What the chair accepted comes first.
        home = next((x["id"] for x in issues if scripts._alike(f"{s.about or ''} {s.text}", x["text"])), None)
        what = f"{s.kind}{', somebody’s account' if s.is_claim else ''}{'' if s.status == 'proposed' else ', accepted by the chair'}. Found: {s.text[:250]}"
        quote(c, what, home)
    now = db.get(m.ScriptVersion, plan.script_id) if plan.script_id else None
    asked: dict[str, None] = {}
    for sec in now.content["sections"] if now else []:
        if sec["kind"] == "issue":
            for x in sec["blocks"]:
                if x["type"] == "question" and x["basis"] != "yours":  # What the chair wrote for themselves stays private.
                    asked.setdefault(x["text"].rsplit("”", 1)[-1].strip(" ."))  # Without the quotation that is read out first.
    for text in asked:
        p.add("Context: a question that is already planned", text)
    return p, b


def names(db: Session, matter: m.Matter) -> list[tuple[str, str]]:
    """Everybody Stratum knows of, and everybody the documents name as the source or subject of something."""
    S = m.CaseSuggestion
    people = [redaction.names_in(x or "") for x in db.scalars(select(S.who).where(S.matter_id == matter.id, S.who.is_not(None)).distinct())]
    people += [redaction.names_in(re.split(r"[,;(:]| is | was ", x)[0]) for x in db.scalars(select(S.text).where(S.matter_id == matter.id, S.kind == "person"))]
    return redaction.known_names(db, matter.client_id) + [(x, "PERSON") for x in people if x]


# --- One review ---------------------------------------------------------------------------------------------------
@job("hearing.claude", "gpu")
def review(db: Session, row: m.Job) -> dict[str, Any]:
    run = db.get(m.PreparationRun, uuid.UUID(row.payload["run_id"]))
    meeting = db.get(m.Meeting, run.meeting_id) if run else None
    if run is None or meeting is None:
        return {"skipped": "missing"}
    A = m.AiJob
    before = db.scalar(select(A).where(*_of(meeting.id), A.target["job"].astext == str(row.id)))
    if before is not None:  # A worker stopped in the middle. Sending it again could cost twice, so a person decides.
        if before.status in ("draft", "running"):
            before.status, before.error = "failed", "Interrupted. It may have been charged. Choose Prepare again to repeat it"
        return {"skipped": "already sent"}
    plan = db.scalar(select(m.HearingPlan).where(m.HearingPlan.meeting_id == meeting.id).with_for_update().execution_options(populate_existing=True))
    if why := _refusal(db, plan, meeting):
        return {"skipped": why}
    assert plan is not None and meeting.matter_id is not None
    approval, matter = approval_of(db, plan, meeting), db.get(m.Matter, meeting.matter_id)
    assert approval is not None and approval.approver_id is not None and matter is not None
    called = subject(db, matter.id, plan)
    if not called:
        return {"skipped": "The name of the person this hearing is about is not known, so nothing can be sent"}
    model = registry.external_model(db, PROVIDER)
    p, b = collect(db, meeting, plan, matter, bool(approval.summary["sensitive"]), min(MOST_TOKENS, model.context_tokens // 2))
    if not any(x[2] for x in p.items):
        return {"skipped": "There is nothing to send", "held_back": p.held}
    mark = canonical_hash([[label, text] for label, text, _ in p.items])
    if db.scalar(select(A.id).where(*_of(meeting.id), A.status == "completed", A.target["inputs"].astext == mark).limit(1)):
        return {"skipped": "Nothing changed since the last review"}
    room = Decimal(approval.summary["most"]) - spent(db, meeting.id)
    ai = A(user_id=approval.approver_id, client_id=meeting.client_id, matter_id=matter.id, task="hearing_review", mode="hearing_assistant", instruction="", provider=PROVIDER, redact=True, cost_cap=max(room, Decimal(0)),
           route_reason="Approved with the hearing", target={"kind": "hearing", "meeting_id": str(meeting.id), "run_id": str(run.id), "job": str(row.id), "inputs": mark, "held_back": p.held, "left_out": p.left})  # fmt: skip
    db.add(ai)
    db.flush()
    items = [m.AiContextItem(ai_job_id=ai.id, reference=f"S{n}", label=label, text=text, locator=locator) for n, (label, text, locator) in enumerate(p.items, 1)]
    db.add_all(items)
    hide = Hider(called, names(db, matter))
    body = prompts.user(ai.task, "", runner.render(items, hide), include_schema=True)
    if any(hide.guard.found(x) for pair in LABELLED.findall(body) for x in pair):  # Every form was replaced above. If one is ever left, nothing goes out.
        raise Permanent("The name could not be replaced with certainty")
    ai.redaction_map, ai.sensitivity = encrypt_json(hide.map), runner.sensitivity([i.text for i in items])
    places = {i.reference: i.locator for i in items if i.locator}
    ids, approved = (ai.id, meeting.id, run.id), approval.id
    db.commit()  # From here on it is on record that this was tried, also when it goes no further.
    if room <= 0:
        _fail(db, ids[0], "The amount you approved for this hearing is used up. Approve it again to allow more")
        return {"failed": "over the approved amount"}
    try:
        runner.refresh(db, ai, body)
        ai.approval_id = approved
        _, text = runner.send(db, ai)
    except (ollama.ModelError, Permanent, ApiError) as exc:
        db.rollback()
        _fail(db, ids[0], str(exc.message if isinstance(exc, ApiError) else exc))
        return {"failed": str(exc)[:300]}
    try:
        out = verify.validate(ollama.parse_json(text))
    except (ValueError, jsonschema.ValidationError):
        _fail(db, ids[0], "The answer did not have the required form, and the provider charges for it. The script is not affected")
        return {"failed": "unusable answer"}
    return _keep(db, ids, out, {a: html.unescape(t) for a, t in SOURCE.findall(body)}, hide.map, places)


def _fail(db: Session, id_: uuid.UUID, why: str) -> None:
    ai = db.get(m.AiJob, id_, populate_existing=True)
    if ai is not None:
        ai.status, ai.error = "failed", why[:500]
        emit(db, "meeting", {"id": ai.target["meeting_id"], "hearing": "claude"}, ai.client_id, ai.matter_id)
    db.commit()


def _keep(db: Session, ids: tuple[uuid.UUID, uuid.UUID, uuid.UUID], out: dict[str, Any], sent: dict[str, str], mapping: dict[str, str], places: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Check the answer against exactly what was sent, then put the names back. Questions become suggested changes, the rest is read by the chair."""
    checked, _, _ = verify.check({**out, "draft": ""}, {k: v for k, v in sent.items() if k in places})
    refused = 0

    def allowed(*texts: str) -> bool:
        nonlocal refused
        bad = any(scripts.DECISION.search(t) or scripts.CREDIBILITY.search(t) for t in texts)
        refused += bad
        return not bad

    checked["claims"] = [x for x in checked["claims"] if x["kind"] != "recommendation" and allowed(x["text"])]
    checked["conflicts"] = [x for x in checked["conflicts"] if allowed(x["description"])]
    checked["gaps"] = [x for x in checked["gaps"] if allowed(x)]
    checked["items"] = [x for x in checked["items"] if x["type"] == "question"]
    if not allowed(checked["summary"]):
        checked["summary"] = ""
    for key in ("claims", "conflicts", "items"):
        for x in checked[key]:
            x["citations"] = [{**c, "citation_id": places[c["ref"]]["citation_id"]} for c in x["citations"]]
            if key == "conflicts":  # A difference needs both its sides.
                x["supported"] = len({c["citation_id"] for c in x["citations"]}) > 1
    checked = redaction.restore_all(checked, mapping)
    ai = db.get(m.AiJob, ids[0], populate_existing=True)
    meeting = db.get(m.Meeting, ids[1], populate_existing=True)
    plan = db.scalar(select(m.HearingPlan).where(m.HearingPlan.meeting_id == ids[1]).with_for_update().execution_options(populate_existing=True))
    if ai is None or meeting is None or plan is None or ai.matter_id is None:
        return {"skipped": "removed meanwhile"}
    made = 0
    if _refusal(db, plan, meeting) is None:  # Things may have changed while Claude was writing.
        made, bad = _suggest(db, meeting, plan, checked["items"], places)
        refused += bad
    warnings = [f"{refused} point(s) were left out: they suggested an outcome, judged a person, or put something into a question that its source does not say"] if refused else []
    db.add(m.AiOutput(ai_job_id=ai.id, content=checked, unsupported_count=sum(1 for k in ("claims", "conflicts") for x in checked[k] if not x["supported"]), warnings=warnings))
    ai.status, ai.target = "completed", {**ai.target, "suggested": made}
    if made and hearing_settings.load(db).notify_ready:
        hearings._tell(db, meeting, f"claude:{ai.id}", f"Claude suggests {made} more question{'s' if made != 1 else ''}: {meeting.title}")
    emit(db, "meeting", {"id": str(meeting.id), "hearing": "claude"}, ai.client_id, ai.matter_id)
    return {"suggested": made, "refused": refused}


def _suggest(db: Session, meeting: m.Meeting, plan: m.HearingPlan, rows: list[dict[str, Any]], places: dict[str, dict[str, Any]]) -> tuple[int, int]:
    """Each question passes the same checks as one from the local model, and waits for the chair."""
    script = db.get(m.ScriptVersion, plan.script_id) if plan.script_id else None
    matter = db.get(m.Matter, meeting.matter_id) if meeting.matter_id else None
    if script is None or matter is None:
        return 0, 0
    sections = {s["id"]: s for s in script.content["sections"]}
    ever = {k for c in db.scalars(select(m.ScriptVersion.content).where(m.ScriptVersion.meeting_id == meeting.id)) for k in scripts.blocks(c)}
    b = scripts.Builder(db, meeting, matter, plan.hearing_type, policies.for_script(db, matter.id))
    made = refused = 0
    for x in rows:
        ref = next((c["ref"] for c in x["citations"]), None)
        home = sections.get(places[ref].get("section") or "") if ref else None
        c = db.get(m.Citation, uuid.UUID(places[ref]["citation_id"])) if ref else None
        x["placed"] = False
        if not scripts.fair(x["text"], f"{c.quote} {c.reference} {home['summary'] if home else ''}" if c else ""):
            refused, x["refused"] = refused + 1, True
            continue
        if c is None or home is None or c.source_version_id not in b.live:
            continue
        block = b.put(home["id"], c, x["text"].strip())[0]
        x["placed"] = True
        if block["id"] not in ever:
            made += scripts.propose(db, meeting, "add", home["id"], block["id"], {}, block, f"Suggested by Claude, from {c.reference}")
    rows[:] = [x for x in rows if not x.pop("refused", False)]
    return made, refused


# --- What the chair sees ------------------------------------------------------------------------------------------
def view(ctx: Ctx, meeting: m.Meeting, plan: m.HearingPlan | None) -> dict[str, Any]:
    db, s = ctx.db, hearing_settings.load(ctx.db)
    row = approval_of(db, plan, meeting) if plan else None
    ai = db.scalar(select(m.AiJob).where(*_of(meeting.id), m.AiJob.matter_id == meeting.matter_id).order_by(m.AiJob.created_at.desc()).limit(1)) if meeting.matter_id else None
    out = db.scalar(select(m.AiOutput).where(m.AiOutput.ai_job_id == ai.id)) if ai else None
    content = out.content if out else {}
    points = [{"kind": "conflict", "text": x["description"], "supported": x["supported"], "citations": _ids(x)} for x in content.get("conflicts", [])]
    points += [{"kind": "point", "text": x["text"], "supported": x["supported"], "citations": _ids(x)} for x in content.get("claims", [])]
    points += [{"kind": "question", "text": x["text"], "supported": x["supported"], "citations": _ids(x)} for x in content.get("items", []) if not x.get("placed")]
    points += [{"kind": "gap", "text": x, "supported": True, "citations": []} for x in content.get("gaps", [])]
    wanted = {uuid.UUID(c) for x in points for c in x["citations"]}
    return {
        **offer(ctx, meeting.client_id), "approved_at": row.decided_at if row else None, "approved_most": Decimal(row.summary["most"]) if row else None, "approved_sensitive": bool(row.summary["sensitive"]) if row else None,
        "ended": bool(plan and (plan.state in hearings.UNDER_WAY or meeting.starts_at <= m.now())), "spent": spent(db, meeting.id), "approved_reads": bool(row.summary.get("reads")) if row else None, "requests": _requests(db, meeting.id), "names": subject(db, meeting.matter_id, plan) if meeting.matter_id and ctx.is_owner else [], "status": ai.status if ai else None, "error": ai.error if ai else None, "reviewed_at": ai.updated_at if ai else None,
        "model": db.scalar(select(m.AiRun.model).where(m.AiRun.ai_job_id == ai.id).limit(1)) if ai else None, "held_back": ai.target.get("held_back", 0) if ai else 0, "left_out": ai.target.get("left_out", 0) if ai else 0, "suggested": ai.target.get("suggested", 0) if ai else 0,
        "summary": content.get("summary") or None, "points": points, "warnings": out.warnings if out else [], "citations": citations.listing(db, meeting.matter_id, wanted) if meeting.matter_id else {},
        "sent": ai.redacted_context if ai and ctx.is_owner else None, "most": most(s),
    }  # fmt: skip


def _requests(db: Session, meeting_id: uuid.UUID) -> int:
    A = m.AiJob
    return db.scalar(select(func.count()).select_from(A).where(A.task.in_(TASKS[1:]), A.target["meeting_id"].astext == str(meeting_id), A.status.in_(("running", "completed")))) or 0


def _ids(x: dict[str, Any]) -> list[str]:
    return list(dict.fromkeys(c["citation_id"] for c in x["citations"]))


def offer(ctx: Ctx, client_id: uuid.UUID | None = None, matter_id: uuid.UUID | None = None) -> dict[str, Any]:
    """What confirming a hearing would approve, in the words that the screen shows."""
    s = hearing_settings.load(ctx.db)
    reason = unavailable(ctx.db, client_id) if ctx.is_owner else "Only the owner can approve this"
    full = s.engine == "claude"
    return {"switched_on": s.claude_review or full, "available": reason is None, "reason": reason, "most": most(s), "sensitive": full or s.claude_health, "sends": FULL if full else SENDS, "reads": full, "names": subject(ctx.db, matter_id) if matter_id and ctx.is_owner else []}
