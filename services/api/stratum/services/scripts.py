"""The chair's script: sections and blocks with lasting IDs, words to read aloud apart from private prompts, and checked references.

A script is useful without any model. The model only adds questions, and each of those rests on words that were found in a document.
What the script says about a document is always the document's own words, never the model's account of them."""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .. import models as m
from ..ai.verify import CREDIBILITY, DECISION
from ..errors import conflict, invalid
from . import analysis, citations, hearing_reader, ingestion, policies, register, search
from .evidence import normalise

TYPES = ("say", "question", "follow_up", "prompt")  # Read aloud, except the last, which only the chair sees.
VERSION = "2026-12-script-1"
SUBTYPES = {"disciplinary": "disciplinary", "grievance": "grievance", "appeal": "appeal", "investigation": "investigation", "capability": "capability", "absence": "sickness", "probation": "probation", "redundancy": "redundancy"}

PURPOSE = {
    "disciplinary": "to consider the allegations set out in the invitation letter and to hear your response to them",
    "grievance": "to hear your grievance and understand what you would like to happen",
    "appeal": "to hear your appeal and consider the grounds you have raised",
    "investigation": "to establish the facts. This is not a disciplinary hearing and no decision about any sanction is made here",
    "witness": "to hear your account of what you saw, heard or know",
    "capability": "to discuss concerns about performance, any support you have had, and any support you may need",
    "sickness": "to discuss your absence, your health so far as you wish to share it, and any support or adjustments that may help",
    "probation": "to review your probation period and hear your view of how it has gone",
    "redundancy": "to consult you about the proposal that puts your role at risk, and to hear your views before any decision is made",
    "general": "to discuss the matters set out in the invitation",
}  # fmt: skip
COMPANION = ("disciplinary", "grievance", "appeal", "capability", "sickness", "probation", "redundancy", "general")
TOPICS: dict[str, list[tuple[str, list[str]]]] = {
    "disciplinary": [("The allegations", ["Please tell me, in your own words, your response to what is alleged.", "What was happening at the time that you would like me to know about?"])],
    "grievance": [("Your grievance", ["Please tell me about your grievance in your own words.", "When did this happen, and who was present?", "What have you or others already done to try to resolve it?", "What outcome are you looking for?"])],
    "appeal": [("The grounds of appeal", ["Please take me through each ground of your appeal.", "What do you say should have been decided differently, and why?"])],
    "investigation": [("Your account", ["Please tell me what happened, from the beginning.", "Who else was there, or may know about this?", "Are there any documents or messages that I should look at?"])],
    "witness": [("Your account", ["Please describe what you saw or heard yourself.", "Where were you, and when was this?", "Is there anything you were told by others and did not see yourself?"])],
    "capability": [("Performance", ["How do you feel your work has been going?", "What do you understand is expected of you in this role?", "What has made it difficult to meet those expectations?"]), ("Support", ["What support or training have you had, and did it help?", "What further support would help you?"])],
    "sickness": [("Your health and absence", ["How are you now, so far as you are happy to say?", "Is there anything at work that affects your health?", "What have your doctor or occupational health advised, if you wish to share it?"]), ("Support and adjustments", ["What adjustments might help you to attend work or return to work?", "When do you expect to be able to return, if you know?"])],
    "probation": [("Your probation", ["How do you think your probation has gone?", "What support or feedback have you had?", "Is there anything that has affected your performance?"])],
    "redundancy": [("The proposal", ["What are your views on the proposal and the reasons given for it?", "Do you have any suggestions for avoiding the redundancy?"]), ("Selection and alternatives", ["Do you have any comments on how roles were selected?", "Which other roles or arrangements would you like us to consider?"])],
    "general": [("The matters to discuss", ["Please tell me your view of the matters set out in the invitation."])],
}  # fmt: skip
MITIGATION = {
    "disciplinary": ["Is there anything in your circumstances, at work or outside it, that you would like me to take into account?", "Is there anything about your length of service, record, training or workload that you think is relevant?"],
    "capability": ["Is there anything in your circumstances that you think has affected your work and that I should take into account?"],
    "probation": ["Is there anything in your circumstances that has affected your probation and that I should take into account?"],
    "appeal": ["Is there anything about your circumstances that you think was not taken into account in the original decision?"],
}  # fmt: skip


def block(id_: str, type_: str, text: str, basis: str = "standard", cites: list[str] | None = None, **kw: Any) -> dict[str, Any]:
    return {"id": id_, "type": type_, "text": text, "basis": basis, "citations": cites or [], **kw}


def section(key: str, title: str, blocks: list[tuple[str, str]], **kw: Any) -> dict[str, Any]:
    return {"id": key, "title": title, "kind": "standard", "blocks": [block(f"{key}.{n + 1}", t, text) for n, (t, text) in enumerate(blocks)], **kw}


def frame(kind: str, meeting: m.Meeting, docs: list[register.Doc], warnings: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The parts before and after the questions. Prompts say what to check and never state that something is required."""
    who = "witness" if kind == "witness" else "employee"
    before = [
        section("opening", "Opening", [
            ("say", "Good morning or good afternoon, and thank you for attending. I am chairing this meeting."),
            ("say", f"The purpose of this meeting is {PURPOSE[kind]}."),
            ("say", "I have not reached any view on the matters we will discuss. I will listen to what you say before I consider anything." if kind not in ("witness", "investigation") else "I would like to understand what happened. Please tell me if you do not know or cannot remember something."),
        ]),
        section("attendance", "Who is here", [
            ("say", "Please could everyone introduce themselves and say what their role is today."),
            ("prompt", "Note who is present, who joins late and who leaves."),
            ("prompt", f"Check that you have had no earlier involvement that could affect your independence, and that the {who} has no objection to who is present."),
        ]),
    ]  # fmt: skip
    if kind in COMPANION:
        before.append(section("representation", "Being accompanied", [
            ("say", "Were you told that you may ask to be accompanied, and are you happy to go ahead with the arrangements today?"),
            ("say", "Your companion may speak on your behalf and confer with you. They may not answer questions for you."),
            ("prompt", "If a companion could not attend, consider whether another date is needed. Check the invitation and the policy that applies."),
        ]))  # fmt: skip
    before += [
        section("recording", "Notes and recording", [
            ("say", "Notes are being taken of this meeting, and you will have the chance to comment on them."),
            ("say", "If this meeting is to be recorded, I need to explain why and check that everyone knows. Is anyone recording this meeting, or does anyone object to it being recorded?"),
            ("prompt", "Stratum does not start a recording. Do so yourself only after everyone has been told."),
        ]),
        section("adjustments", "Adjustments and breaks", [
            ("say", "Do you need any adjustments or support to take part fully today, or is there anything that makes it difficult for you to take part?"),
            ("say", "Please ask at any time if you need a break or would like something repeated."),
        ]),
    ]  # fmt: skip
    papers = [d for d in docs if d.source and d.source.kind != "transcript"]
    received = section("documents", "Documents", [
        ("say", "I would like to check that you have the documents that will be referred to today, and that you have had enough time to read them."),
        ("say", "Are there any documents you would like me to look at that I may not have?"),
        ("prompt", f"{len(papers)} documents of this case were read for this script: {', '.join(d.reference for d in papers[:40])}{' and others' if len(papers) > 40 else ''}. Check which of them were sent to the {who}." if papers else "No documents were available when this script was made. Do not refer to a document until you have checked that it was shared."),
    ])  # fmt: skip
    received["blocks"] += [block(f"documents.policy.{hashlib.sha256(w.encode()).hexdigest()[:8]}", "prompt", w, "case_record") for w in warnings]
    before.append(received)
    if kind not in ("investigation", "witness"):
        before.append(section("challenges", "Points before we begin", [
            ("say", "Before we begin, is there anything you want to raise about how this meeting was arranged, or any reason you think it should not go ahead today?"),
            ("prompt", "Hear any objection in full, note it, and consider an adjournment before you decide on it."),
        ]))  # fmt: skip
    steps = {"appeal": "I will ask you about each ground of appeal in turn. This is a review of the original decision and of anything new that you raise.", "redundancy": "I will explain the proposal, then hear your views on it, on selection and on any alternatives."}
    before.append(section("process", "How we will proceed", [
        ("say", steps.get(kind, "I will take each matter in turn. I will ask questions and you will be able to answer in full. You can add anything at the end.")),
        *([("say", "I will not give a decision today without an adjournment to consider everything that has been said.")] if kind not in ("investigation", "witness", "redundancy") else [("say", "No decision is made in this meeting.")]),
        ("say", "Do you have any questions before we start?"),
    ]))  # fmt: skip
    after = []
    if kind in MITIGATION:
        after.append(section("mitigation", "Circumstances to take into account", [("question", x) for x in MITIGATION[kind]]))
    after += [
        section("final", "Final points", [
            ("say", "Is there anything we have not covered that you would like me to know?"),
            ("say", "Is there anyone you think I should speak to, or anything else I should look at, before I consider this?"),
            ("say", "Do you feel that you have been able to say everything you wanted to say today?"),
        ]),
        section("adjournment", "Adjournment", [
            ("say", "I am going to adjourn so that I can consider what has been said." if kind not in ("investigation", "witness") else "I may need to come back to you with further questions once I have spoken to others."),
            ("prompt", "Consider whether something new needs to be looked into before the meeting continues. Record the time you adjourn and the time you resume."),
        ]),
        section("closing", "Closing", [
            ("say", "Thank you for your time and for answering my questions."),
            ("say", {"investigation": "Please keep this conversation confidential. I will let you know if I need anything further.", "witness": "Please keep this conversation confidential. You may be asked to check the note of what you have said."}.get(kind, "You will be told the outcome in writing, with the reasons and any right of appeal.")),
            ("prompt", "Do not promise a date unless you know that you can keep it. Note the time the meeting ends."),
        ]),
    ]  # fmt: skip
    return before, after


# --- Issues -------------------------------------------------------------------------------------------------------
def _alike(a: str, b: str) -> bool:
    x, y = {w for w in search.terms(a) if len(w) > 3}, {w for w in search.terms(b) if len(w) > 3}
    return bool(x and y) and len(x & y) / min(len(x), len(y)) >= 0.6


def issues(db: Session, matter: m.Matter, kind: str, live: set[uuid.UUID]) -> list[dict[str, Any]]:
    """The recorded allegations or points, then others that the documents raise, marked as not confirmed."""
    out: list[dict[str, Any]] = []
    for a in db.scalars(select(m.Allegation).where(m.Allegation.matter_id == matter.id, m.Allegation.archived_at.is_(None), m.Allegation.status != "withdrawn").order_by(m.Allegation.number)):
        name = {"grievance": "Point", "appeal": "Point"}.get(kind, "Allegation")
        out.append({"id": f"issue-{a.id}", "title": f"{name} {a.number}", "text": a.text, "allegation_id": a.id, "citation": None})
    found = select(m.CaseSuggestion).where(m.CaseSuggestion.matter_id == matter.id, m.CaseSuggestion.kind == "allegation", m.CaseSuggestion.status == "proposed").order_by(m.CaseSuggestion.created_at, m.CaseSuggestion.id)
    for s in db.scalars(found):
        c = db.get(m.Citation, s.citation_id) if s.citation_id else None
        if c is None or c.source_version_id not in live or any(_alike(s.text, x["text"]) for x in out):
            continue
        out.append({"id": f"issue-{s.fingerprint[:16]}", "title": "Raised in the documents, not confirmed", "text": s.text, "allegation_id": None, "citation": c})
    return out


ASK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "questions": {"type": "array", "maxItems": 12, "items": {"type": "object", "properties": {
            "question": {"type": "string"}, "ref": {"type": "string"}, "quote": {"type": "string"}, "follow_ups": {"type": "array", "items": {"type": "string"}, "maxItems": 3}},
            "required": ["question", "ref", "quote"]}},
        "conflicts": {"type": "array", "maxItems": 8, "items": {"type": "object", "properties": {
            "question": {"type": "string"}, "ref_a": {"type": "string"}, "quote_a": {"type": "string"}, "ref_b": {"type": "string"}, "quote_b": {"type": "string"}},
            "required": ["question", "ref_a", "quote_a", "ref_b", "quote_b"]}},
    },
    "required": ["questions", "conflicts"],
}  # fmt: skip
ASK_TASK = """Task: write questions that the chair can put to the person about one issue, from the sources only.
Use open, neutral questions in UK English. Do not suggest an answer, assume that something happened, or say what the outcome should be. Cover what speaks for the person as well as against them.
"question" holds only the question. The chair reads the quotation out first, so do not repeat it and do not add names, dates, amounts or facts that are not in the quotation.
"ref" is the source id and "quote" is a short passage copied exactly from it. In "conflicts" put two passages from different sources that do not agree, with one neutral question about the difference. "follow_ups" are short open questions."""
LOADED = re.compile(r"\b(guilty|you lied|you stole|dishonest|admit(?:ted)? (?:that|it|to)|isn'?t it (?:true|the case)|why did you (?:lie|steal|ignore|refuse)|obviously|clearly you)\b", re.I)
FACT = re.compile(r"\d[\d:./,]*|“[^”]+”|\"[^\"]+\"|£\S+")
NAMES = re.compile(r"(?<![.?!]\s)(?<!^)\b[A-Z][a-z]{2,}(?:\s+[A-Z][a-z]+)*")
OPEN = "What would you like to tell me about this?"


def fair(question: str, known: str) -> bool:
    """The question itself adds no fact, no verdict and no loaded words. Dates, amounts and names must stand in the quotation or the issue."""
    if LOADED.search(question) or DECISION.search(question) or CREDIBILITY.search(question):
        return False
    base = normalise(known)
    marks = [x.strip(".,:/") for x in FACT.findall(question)] + NAMES.findall(question)
    return all(normalise(x.strip("“”\"")) in base for x in marks if x) and len(question) <= 600


def _id(*parts: str) -> str:
    return "q-" + hashlib.sha256("\0".join(normalise(p) for p in parts).encode()).hexdigest()[:14]


def _says(c: m.Citation) -> str:
    at = citations.where(c.locator)
    words = c.quote.strip()
    head = f"{c.reference}{f', {at},' if at else ''}"
    return f"Please look at {head} which says: “{' '.join(words.split()).rstrip('.')}”." if len(words) <= 320 else f"Please look at the passage in {head} that I will give you a moment to read."


class Builder:
    """Puts a script together, and keeps count of what was used and what could not be used."""

    def __init__(self, db: Session, meeting: m.Meeting, matter: m.Matter | None, kind: str, docs: list[register.Doc], beat: Callable[..., None] | None = None, holder: str | None = None):
        self.db, self.meeting, self.matter, self.kind, self.docs, self.beat, self.holder = db, meeting, matter, kind, docs, beat or (lambda **_: None), holder
        self.by_ref = {d.reference: d for d in docs}
        self.live = {d.version.id for d in docs if d.version}
        self.unresolved: list[str] = []
        self.provenance: dict[str, Any] = {"script": VERSION, "model": None, "questions_from_model": 0, "refused": 0, "passages_read": 0, "passages_left": 0}
        self.texts: dict[uuid.UUID, str] = {}

    def cite(self, ref: str, quote: str) -> m.Citation | None:
        d = self.by_ref.get(ref.strip("[] ").split(".")[0])
        if d is None or d.source is None or d.version is None or len(quote.strip()) < 8:
            return None
        if d.version.id not in self.texts:
            self.texts[d.version.id] = ingestion.full_text(self.db, d.version.id)
        return citations.issue(self.db, d.doc.matter_id, d.doc, d.source, d.version, quote, self.texts[d.version.id])

    def build(self, model: hearing_reader.Reader | None) -> dict[str, Any]:
        warnings = policies.warnings(self.db, self.matter.id) if self.matter else []
        before, after = frame(self.kind, self.meeting, self.docs, [*warnings, *(policies.said(self.db, self.matter.id) if self.matter else [])])
        self.unresolved += warnings
        middle, todo = [], issues(self.db, self.matter, self.kind, self.live) if self.matter else []
        for n, x in enumerate(todo):
            if model is not None:
                self.beat(step=n + 1, steps=len(todo), at=m.now().isoformat())
            middle.append(self.issue(x, model))
        if self.kind == "appeal" and self.matter:
            middle = [self.appeal(), *middle]
        if not middle or self.kind in ("capability", "sickness", "probation", "redundancy"):
            middle += [{"id": f"topic-{n + 1}", "title": title, "kind": "topic", "blocks": [block(f"topic-{n + 1}.{i + 1}", "question", q) for i, q in enumerate(qs)]} for n, (title, qs) in enumerate(TOPICS[self.kind])]
        if self.matter and (extra := self.mitigation()):
            for s in after:
                if s["id"] == "mitigation":
                    s["blocks"] += extra
        return {"hearing_type": self.kind, "sections": [*before, *middle, *after]}

    def issue(self, x: dict[str, Any], model: hearing_reader.Reader | None) -> dict[str, Any]:
        blocks: list[dict[str, Any]] = []
        sid = x["id"]
        if x["allegation_id"]:
            blocks.append(block(f"{sid}.intro", "say", f"I would now like to talk about this: {x['text'].rstrip('. ')}.", "case_record"))
            blocks.append(block(f"{sid}.open", "question", {"grievance": "Please tell me about this in your own words.", "appeal": "Please tell me what you say about this."}.get(self.kind, "What is your response to this?")))
        else:
            c = x["citation"]
            blocks.append(block(f"{sid}.intro", "prompt", f"The documents raise a further matter that is not recorded as an allegation: {x['text'].rstrip('. ')}. Decide whether it may be raised at this meeting before you use this section.", "verified", [str(c.id)]))
            blocks.append(block(f"{sid}.open", "question", OPEN))
        seen: set[uuid.UUID] = set()
        blocks += self.recorded(x, seen)
        if model is not None:
            blocks += self.asked(x, model, seen)
        if not seen:
            blocks.append(block(f"{sid}.none", "prompt", "No passage in the documents was found for this matter. Ask open questions, and do not say that a document shows something.", "unverified"))
            self.unresolved.append(f"No evidence was found for: {x['title']}")
        blocks.append(block(f"{sid}.more", "question", "Is there anything else you would like to say about this?"))
        unique = {b["id"]: b for b in blocks}
        return {"id": sid, "title": x["title"], "summary": x["text"][:400], "kind": "issue", "blocks": list(unique.values())}

    def put(self, sid: str, c: m.Citation, question: str, follow: list[str] | None = None, basis: str = "verified") -> list[dict[str, Any]]:
        qid = _id(sid, str(c.id), question)
        out = [block(qid, "question", f"{_says(c)} {question}", basis, [str(c.id)])]
        return out + [block(f"{qid}.{n + 1}", "follow_up", f, basis, [str(c.id)]) for n, f in enumerate(follow or [])]

    def recorded(self, x: dict[str, Any], seen: set[uuid.UUID]) -> list[dict[str, Any]]:
        """Evidence that a person linked, and suggestions of the analysis. Both sides of a difference are put together."""
        out: list[dict[str, Any]] = []
        E, S = m.EvidenceLink, m.CaseSuggestion
        sides: dict[str, list[m.Citation]] = {"supports": [], "contradicts": []}
        if x["allegation_id"]:
            for e in self.db.scalars(select(E).where(E.allegation_id == x["allegation_id"], E.archived_at.is_(None), E.source_version_id.in_(self.live)).order_by(E.created_at)):
                d = next(d for d in self.docs if d.version and d.version.id == e.source_version_id)
                c = self.cite(d.reference, e.quote or "")
                if c and c.id not in seen:
                    seen.add(c.id)
                    sides.setdefault(e.relation, []).append(c)
        rows = self.db.execute(select(S, m.Citation).join(m.Citation, m.Citation.id == S.citation_id).where(S.matter_id == self.matter.id, S.kind.in_(("supporting", "conflicting", "account")), S.status != "dismissed", m.Citation.source_version_id.in_(self.live)).order_by(S.created_at, S.id)).tuples()  # type: ignore[union-attr, arg-type]
        for s, c in rows:
            if c.id not in seen and _alike(f"{s.about or ''} {s.text}", x["text"]):
                seen.add(c.id)
                sides["contradicts" if s.kind == "conflicting" else "supports"].append(c)
        pairs = list(zip(sides["supports"], sides["contradicts"], strict=False))
        for a, b in pairs:
            out.append(self.difference(x["id"], a, b, "Can you help me to understand the difference?"))
        for c in [*sides["supports"][len(pairs) :], *sides["contradicts"][len(pairs) :], *sides.get("context", [])]:
            out += self.put(x["id"], c, "What would you like to say about that?")
        return out

    def difference(self, sid: str, a: m.Citation, b: m.Citation, question: str) -> dict[str, Any]:
        return block(_id(sid, str(a.id), str(b.id)), "question", f"{_says(a)} {_says(b).replace('Please look', 'Now please look', 1)} {question}", "verified", [str(a.id), str(b.id)])

    def asked(self, x: dict[str, Any], model: hearing_reader.Reader, seen: set[uuid.UUID]) -> list[dict[str, Any]]:
        """Questions from the model. Each one that does not pass every check is replaced by an open question, or left out."""
        picked, left = analysis.passages(self.db, self.docs, x["text"], 32)
        self.provenance["passages_read"] += len(picked)
        self.provenance["passages_left"] += left
        if left:
            self.unresolved.append(f"{x['title']}: {left} further passages use the same words and were not read for the questions")
        home = {c.id: d for d, c in picked}
        out: list[dict[str, Any]] = []
        lines: list[str] = []
        for part in analysis.parts_of([c for _, c in picked], model.size):
            data = model.ask(self.db, self.holder or f"script:{self.meeting.id}", hearing_reader.WRITE, ASK_TASK, f"Issue: {x['text']}\nKind of meeting: {self.kind}", [(f"{home[c.id].reference}.{c.ordinal + 1}", home[c.id].title, c.text) for c in part], ASK_SCHEMA)
            self.provenance["model"] = model.name
            self.beat()
            if data is None:
                self.unresolved.append(f"{x['title']}: the model gave no usable answer for some passages")
                continue
            for q in data["questions"]:
                c = self.cite(q["ref"], q["quote"])
                if c is None:  # The words are not in the document, so nothing is said about it.
                    self.provenance["refused"] += 1
                    lines.append(q["question"])
                    continue
                if c.id in seen:
                    continue
                seen.add(c.id)
                known = f"{c.quote} {x['text']} {c.reference}"
                good = fair(q["question"], known)
                self.provenance["refused"] += not good
                self.provenance["questions_from_model"] += good
                out += self.put(x["id"], c, q["question"].strip() if good else OPEN, [f.strip() for f in q.get("follow_ups", []) if f.strip() and fair(f, known)])
            for q in data["conflicts"]:
                a, b = self.cite(q["ref_a"], q["quote_a"]), self.cite(q["ref_b"], q["quote_b"])
                if a is None or b is None or a.source_version_id == b.source_version_id:
                    self.provenance["refused"] += 1
                    continue
                seen |= {a.id, b.id}
                out.append(self.difference(x["id"], a, b, q["question"].strip() if fair(q["question"], f"{a.quote} {b.quote} {x['text']}") else "Can you help me to understand the difference?"))
        if lines:
            out.append(block(f"{x['id']}.unverified", "question", "Is there anything else about this that you think I should know or look at?", "unverified"))
            out.append(block(f"{x['id']}.unverified.note", "prompt", f"The model suggested {len(lines)} further question(s) with quotations that are not in the documents. They were not used.", "unverified"))
        return out

    def appeal(self) -> dict[str, Any]:
        """Keeps apart what was decided, what the appeal says, and what is new."""
        groups: dict[str, list[str]] = {"outcome": [], "appeal_grounds": [], "new": []}
        decided = [d for d in self.docs if d.doc.classification == "outcome"]
        since = max((d.version.retrieved_at for d in decided if d.version), default=None)
        for d in self.docs:
            if d.doc.classification in ("outcome", "appeal_grounds"):
                groups[d.doc.classification].append(d.reference)
            elif since and d.version and d.version.retrieved_at > since and d.source and d.source.kind != "transcript":
                groups["new"].append(d.reference)
        name = lambda refs, none: ", ".join(refs) if refs else none  # noqa: E731
        return {"id": "appeal-basis", "title": "The original decision, the appeal and what is new", "kind": "standard", "blocks": [
            block("appeal-basis.1", "prompt", f"Original decision and findings: {name(groups['outcome'], 'no document is marked as the outcome')}. Grounds of appeal: {name(groups['appeal_grounds'], 'no document is marked as the grounds of appeal')}. Filed after the decision, so possibly new: {name(groups['new'], 'none found')}.", "case_record"),
            block("appeal-basis.2", "question", "Have I understood correctly which parts of the original decision you are appealing against?"),
            block("appeal-basis.3", "question", "Is there anything new that was not available at the original hearing? Why was it not raised then?"),
        ]}  # fmt: skip

    def mitigation(self) -> list[dict[str, Any]]:
        S = m.CaseSuggestion
        rows = self.db.scalars(select(m.Citation).join(S, S.citation_id == m.Citation.id).where(S.matter_id == self.matter.id, S.kind == "mitigation", S.status != "dismissed", m.Citation.source_version_id.in_(self.live)).order_by(S.created_at, S.id))  # type: ignore[union-attr, arg-type]
        return [b for c in list(dict.fromkeys(rows))[:10] for b in self.put("mitigation", c, "Would you like to say more about that?")]


# --- Versions -----------------------------------------------------------------------------------------------------
def cited(content: dict[str, Any]) -> set[uuid.UUID]:
    return {uuid.UUID(x) for s in content.get("sections", []) for b in s["blocks"] for x in b.get("citations", [])}


def blocks(content: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {b["id"]: b for s in content.get("sections", []) for b in s["blocks"]}


def manifest(docs: list[register.Doc]) -> list[dict[str, Any]]:
    return [{"reference": d.reference, "title": d.title, "source_version_id": str(d.version.id), "version": d.version.number, "sha256": d.version.sha256} for d in docs if d.version]


def fingerprint(docs: list[register.Doc]) -> str:
    return hashlib.sha256("\n".join(sorted(f"{d.doc.id}:{d.version.id}:{d.doc.applicability}" for d in docs if d.version)).encode()).hexdigest()


def save(db: Session, meeting: m.Meeting, content: dict[str, Any], origin: str, *, parent: m.ScriptVersion | None = None, run: m.PreparationRun | None = None, author: uuid.UUID | None = None, note: str | None = None) -> m.ScriptVersion:
    S = m.ScriptVersion
    db.execute(select(m.Meeting.id).where(m.Meeting.id == meeting.id).with_for_update())
    number = (db.scalar(select(func.max(S.number)).where(S.meeting_id == meeting.id)) or 0) + 1
    row = S(client_id=meeting.client_id, matter_id=meeting.matter_id, meeting_id=meeting.id, number=number, parent_id=parent.id if parent else None, run_id=run.id if run else None, origin=origin, note=note, content=content, author_id=author)
    db.add(row)
    db.flush()
    return row


def check(db: Session, matter_id: uuid.UUID | None, content: dict[str, Any], before: dict[str, Any]) -> dict[str, Any]:
    """An edited script. IDs are unique, references were issued for this case, and changed words are marked as the chair's own."""
    old, ids = blocks(before), []
    for s in content["sections"]:
        ids.append(s["id"])
        for b in s["blocks"]:
            ids.append(b["id"])
            was = old.get(b["id"])
            if was is None or was["text"] != b["text"] or was["type"] != b["type"] or was.get("citations", []) != b["citations"]:
                b["basis"], b["edited"] = "yours", True
            else:
                b.update({k: v for k, v in was.items() if k not in ("type", "text", "citations")})
    if len(set(ids)) != len(ids):
        raise invalid("Two parts of the script have the same ID", sections="Not unique")
    wanted = cited(content)
    if wanted:
        have = set(db.scalars(select(m.Citation.id).where(m.Citation.id.in_(wanted), m.Citation.matter_id == matter_id)))
        if matter_id is None or wanted - have:
            raise invalid("A reference does not belong to this case", citations="Not issued for this case")
    return content


# --- Suggested changes --------------------------------------------------------------------------------------------
def propose(db: Session, meeting: m.Meeting, kind: str, section_id: str | None, block_id: str | None, before: dict[str, Any], after: dict[str, Any], reason: str) -> bool:
    """One suggestion for the chair. The same one is never made twice, also when it was dismissed."""
    P = m.ChangeProposal
    mark = hashlib.sha256(f"{kind}\0{section_id}\0{block_id}\0{after.get('text', '')}\0{after.get('citations', '')}".encode()).hexdigest()
    return db.scalar(insert(P).values(
        id=uuid.uuid4(), created_at=m.now(), updated_at=m.now(), version=1, client_id=meeting.client_id, matter_id=meeting.matter_id, meeting_id=meeting.id, target="script", kind=kind, section_id=section_id, block_id=block_id,
        before=before, after=after, reason=reason[:500], status="proposed", fingerprint=mark,
    ).on_conflict_do_nothing().returning(P.id)) is not None  # fmt: skip


def suggest(db: Session, meeting: m.Meeting, current: m.ScriptVersion, fresh: dict[str, Any], docs: list[register.Doc]) -> int:
    """Compare the script in use with what the evidence now supports. Nothing changes until the chair accepts it.

    What the chair removed or dismissed is not suggested again, and what they wrote is never proposed for change."""
    assert meeting.matter_id is not None
    ever: set[str] = set()
    for content in db.scalars(select(m.ScriptVersion.content).where(m.ScriptVersion.meeting_id == meeting.id)):
        ever |= set(blocks(content))
    now, known = {s["id"]: s for s in current.content["sections"]}, {b["id"] for b in blocks(current.content).values()}
    made = 0

    def add(kind: str, section_id: str | None, block_id: str | None, before: dict[str, Any], after: dict[str, Any], reason: str) -> None:
        nonlocal made
        made += propose(db, meeting, kind, section_id, block_id, before, after, reason)

    used = {c.id: c for c in db.scalars(select(m.Citation).where(m.Citation.id.in_(cited(current.content))))}
    state = citations.states(db, meeting.matter_id, list(used.values()))
    newest = {d.source.id: d for d in docs if d.source and d.version}
    home = {v: s for v, s in db.execute(select(m.SourceVersion.id, m.SourceVersion.source_id).where(m.SourceVersion.id.in_({c.source_version_id for c in used.values()}))).tuples()}
    for s in current.content["sections"]:
        for b in s["blocks"]:
            bad = [used[uuid.UUID(x)] for x in b.get("citations", []) if uuid.UUID(x) in used and state[uuid.UUID(x)] != "current"]
            if not bad or b.get("basis") == "yours":
                continue
            swaps: dict[str, m.Citation] = {}
            lost: m.Citation | None = None
            for c in bad:
                d = newest.get(home[c.source_version_id]) if state[c.id] == "superseded" else None
                again = citations.issue(db, meeting.matter_id, d.doc, d.source, d.version, c.quote) if d and d.source and d.version else None
                if again is None:
                    lost = c
                    break
                swaps[str(c.id)] = again
            if lost is None:
                text = b["text"]
                for c in bad:
                    text = text.replace(_says(c), _says(swaps[str(c.id)]))
                names = ", ".join(sorted({c.reference for c in bad}))
                add("revise", s["id"], b["id"], b, {**b, "text": text, "citations": [str(swaps[x].id) if x in swaps else x for x in b["citations"]]}, f"{names} has a newer version, which holds the same words")
            else:
                why = {"superseded": "a newer version, which no longer holds these words", "removed": "been removed from the folder", "excluded": "been left out of the case"}.get(state[lost.id], "become unavailable to this case")
                add("remove", s["id"], b["id"], b, {}, f"{lost.reference} has {why}")
    for s in fresh["sections"]:
        if s["kind"] != "issue" and s["id"] != "mitigation":
            continue
        if s["id"] not in now:
            if s["id"] not in {x["id"] for v in db.scalars(select(m.ScriptVersion.content).where(m.ScriptVersion.meeting_id == meeting.id)) for x in v["sections"]}:
                add("add", s["id"], None, {}, s, "New evidence raises a matter that the script does not cover")
            continue
        for b in s["blocks"]:
            if b["id"] not in known and b["id"] not in ever and b.get("citations"):
                refs = ", ".join(sorted({c.reference for c in db.scalars(select(m.Citation).where(m.Citation.id.in_([uuid.UUID(x) for x in b["citations"]])))}))
                add("add", s["id"], b["id"], {}, b, f"New evidence in {refs}")
    db.flush()
    return made


def apply(content: dict[str, Any], p: m.ChangeProposal, after: dict[str, Any]) -> dict[str, Any]:
    """The script with one accepted suggestion. Everything else stays as it is, in the order the chair chose."""
    sections = [{**s, "blocks": list(s["blocks"])} for s in content["sections"]]
    if p.kind == "add" and p.block_id is None:
        at = next((i for i, s in enumerate(sections) if s["id"] in ("mitigation", "final")), len(sections))
        if any(s["id"] == p.section_id for s in sections):
            raise conflict("outdated", "The script already has this section")
        sections.insert(at, after)
        return {**content, "sections": sections}
    home = next((s for s in sections if s["id"] == p.section_id), None)
    if home is None:
        raise conflict("outdated", "The section of this suggestion is no longer in the script")
    if p.kind == "add":
        at = next((i for i, b in enumerate(home["blocks"]) if b["id"].endswith(".more")), len(home["blocks"]))
        home["blocks"].insert(at, after)
        return {**content, "sections": sections}
    at = next((i for i, b in enumerate(home["blocks"]) if b["id"] == p.block_id), -1)
    if at < 0 or home["blocks"][at]["text"] != p.before.get("text"):
        raise conflict("outdated", "These words were changed after the suggestion was made. Edit the script yourself")
    if p.kind == "remove":
        home["blocks"].pop(at)
    else:
        home["blocks"][at] = after
    return {**content, "sections": sections}
