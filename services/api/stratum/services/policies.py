"""Which version of each policy applied when the events of a case happened, worked out so that nobody has to confirm every file.

The dates decide, by fixed rules. A model only points at where a date stands: which findings are about the events, and which words of a
policy give its start. The date itself is then read from those words here. What a person said about a policy always counts first, and where
the dates do not settle it, that is said and nothing is assumed in silence."""

from __future__ import annotations

import calendar
import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..ai import local
from ..events import emit
from ..jobs import Defer, enqueue, job
from . import citations, hearing_reader, ingestion, register
from .evidence import normalise

RULES = "1"  # Rises when the rules change, so that every case is worked out again.
SET_ASIDE = ("replaced", "not_yet", "copy")  # Another version in the case is used in its place.
ASK = ("later", "part", "unclear")  # A person should look at these.
TASK = """Task: find dates in an HR case, so that the version of a policy that applied at the time can be worked out.
"events": the ids of the findings F1, F2 and so on that give the date of the conduct or incident that the allegations are about. Leave out dates of letters, meetings, interviews, suspensions, policies, birthdays and the start of employment. When you are not sure, leave it out.
"policies": for each source that is a policy and prints the date from which that version applies or on which it was issued, the source id as "ref" and the words with that date as "quote", copied exactly. Never use a review date. Leave out a policy that prints none."""
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "events": {"type": "array", "maxItems": 60, "items": {"type": "string"}},
        "policies": {"type": "array", "maxItems": 60, "items": {"type": "object", "properties": {"ref": {"type": "string"}, "quote": {"type": "string"}}, "required": ["ref", "quote"], "additionalProperties": False}},
    },
    "required": ["events", "policies"],
    "additionalProperties": False,
}

MONTHS = {x.lower(): i for i in range(1, 13) for x in (calendar.month_name[i], calendar.month_abbr[i])} | {"sept": 9}
_MONTH = "|".join(sorted(MONTHS, key=len, reverse=True))
_YEAR = r"(?:19|20)\d\d"
DATES = re.compile(
    rf"(?<!\d)(?P<iso>{_YEAR}-\d\d-\d\d)(?!\d)|(?<!\d)(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m1>{_MONTH})\.?,?\s+(?P<y1>{_YEAR})(?!\d)"
    rf"|(?<!\d)(?P<d2>\d{{1,2}})[/.](?P<m2>\d{{1,2}})[/.](?P<y2>{_YEAR})(?!\d)|(?<![a-z])(?P<m3>{_MONTH})\.?,?\s+(?P<y3>{_YEAR})(?!\d)", re.I)  # fmt: skip
YEAR = re.compile(rf"(?<!\d){_YEAR}(?!\d)")
STARTS = re.compile(r"\b(?:effective(?:\s+(?:from|date))?|in force(?:\s+from)?|(?:date\s+)?issued(?:\s+on)?|issue date|date of issue|version date|applies from|adopted(?:\s+on)?)\b[\s:|]{0,6}", re.I)
NOISE = re.compile(rf"\b(?:{_MONTH}|final|copy|draft|new|updated|v)\b", re.I)


@dataclass(frozen=True)
class Span:
    """A date as exactly as it was written: one day, a month or a year."""

    first: date
    last: date

    def __str__(self) -> str:
        if self.first == self.last:
            return f"{self.first.day} {self.first:%B %Y}"
        return f"{self.first:%B %Y}" if self.first.month == self.last.month else f"{self.first.year}"


def spans(text: str) -> list[Span]:
    out = []
    for x in DATES.finditer(text):
        g = x.groupdict()
        try:
            if g["iso"]:
                day = date.fromisoformat(g["iso"])
            elif g["d1"]:
                day = date(int(g["y1"]), MONTHS[g["m1"].lower()], int(g["d1"]))
            elif g["d2"]:
                day = date(int(g["y2"]), int(g["m2"]), int(g["d2"]))  # Day first, as in the United Kingdom.
            else:
                out.append(month(int(g["y3"]), MONTHS[g["m3"].lower()]))
                continue
        except ValueError:
            continue
        out.append(Span(day, day))
    return out


def month(year: int, n: int) -> Span:
    return Span(date(year, n, 1), date(year, n, calendar.monthrange(year, n)[1]))


def in_title(title: str) -> Span | None:
    """The date in a file name. Several different ones settle nothing."""
    plain = re.sub(r"[_\-]+", " ", title.rsplit(".", 1)[0]) if not re.search(rf"{_YEAR}-\d\d-\d\d", title) else title
    found = set(spans(plain))
    if not found:
        years = {int(x) for x in YEAR.findall(plain)}
        found = {Span(date(y, 1, 1), date(y, 12, 31)) for y in years}
    return found.pop() if len(found) == 1 else None


def in_text(text: str) -> tuple[Span, str] | None:
    """The latest start date that the document names as one, near its beginning or in a table at its end."""
    found = []
    for part in (text[:6000], text[-3000:] if len(text) > 6000 else ""):
        for x in STARTS.finditer(part):
            if re.search(r"\b(?:review|next|until|expir\w*)\b[^.\n]{0,20}$", part[max(0, x.start() - 30) : x.start()], re.I):
                continue
            if (hit := DATES.match(part, x.end())) and (day := spans(hit.group(0))):
                found.append((day[0], part[x.start() : hit.end()]))
    return max(found, key=lambda y: y[0].first, default=None)


def family(title: str) -> str:
    """The name of a policy without its dates and version numbers."""
    words = re.sub(r"\([^)]*\d[^)]*\)|[_\-–—,.()\[\]]+", " ", title.lower().rsplit(".", 1)[0])
    return " ".join(w for w in NOISE.sub(" ", words).split() if not any(c.isdigit() for c in w)) or title.lower()


def is_policy(d: register.Doc) -> bool:
    return d.doc.classification == "policy" or d.source is not None and d.source.kind == "policy"


def of_case(db: Session, matter_id: uuid.UUID) -> list[register.Doc]:
    return [d for d in register.eligible(db, matter_id) if is_policy(d)]


def by_person(d: register.Doc) -> bool:
    return d.doc.applicability != "not_checked"


def current(d: register.Doc) -> dict[str, Any] | None:
    """What was worked out, when nobody said otherwise and it was about this version of the file."""
    c = d.doc.policy_check
    return c if c and not by_person(d) and d.version is not None and c.get("version_id") == str(d.version.id) else None


def set_aside(d: register.Doc) -> bool:
    return (c := current(d)) is not None and c["state"] in SET_ASIDE


def for_script(db: Session, matter_id: uuid.UUID) -> list[register.Doc]:
    """What a script may quote. Copies and versions that another one in the case replaces are left out, and stay readable in the register."""
    return [d for d in register.eligible(db, matter_id) if not (is_policy(d) and set_aside(d))]


# --- When the events happened -------------------------------------------------------------------------------------
def _recorded(db: Session, matter_id: uuid.UUID) -> list[dict[str, Any]]:
    """Dates in the allegations that a person recorded. Nothing is more certain than these."""
    A = m.Allegation
    rows = db.scalars(select(A).where(A.matter_id == matter_id, A.archived_at.is_(None), A.status != "withdrawn").order_by(A.number))
    return [{"first": x.first.isoformat(), "last": x.last.isoformat(), "reference": f"Allegation {a.number}", "citation_id": None} for a in rows for x in spans(a.text)]


def _findings(db: Session, matter_id: uuid.UUID, docs: list[register.Doc]) -> list[tuple[m.CaseSuggestion, m.Citation, Span]]:
    """Dated findings of the analysis, outside the policies themselves. Allegations come first."""
    S, C = m.CaseSuggestion, m.Citation
    live = {d.version.id for d in docs if d.version and not is_policy(d)}
    kinds = ("allegation", "chronology", "account", "supporting", "conflicting")
    rows = db.execute(select(S, C).join(C, C.id == S.citation_id).where(S.matter_id == matter_id, S.kind.in_(kinds), S.status != "dismissed", S.date.is_not(None), C.source_version_id.in_(live)).order_by(S.created_at, S.id)).tuples()
    out = [(s, c, found[0]) for s, c in rows if (found := spans(s.date or ""))]
    return sorted(out, key=lambda x: kinds.index(x[0].kind))


def _key(db: Session, matter_id: uuid.UUID, docs: list[register.Doc]) -> str:
    """Changes whenever something that the answer rests on changes."""
    rows = [RULES, *(f"{d.doc.id}:{d.version.id if d.version else ''}:{d.title}:{d.doc.applicability}:{d.doc.applies_from}" for d in docs if is_policy(d))]
    rows += [str(x) for x in _recorded(db, matter_id)] or [f"{s.id}" for s, _, _ in _findings(db, matter_id, docs)]
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()[:32]


# --- Working it out -----------------------------------------------------------------------------------------------
def settle(db: Session, matter_id: uuid.UUID, who: hearing_reader.Reader | None, holder: str, again: bool = False) -> bool:
    """Work out every policy of the case. Returns False when nothing had changed since the last time."""
    docs = register.eligible(db, matter_id)
    policies = [d for d in docs if is_policy(d)]
    if not policies:
        return False
    key = _key(db, matter_id, docs)
    checks = [d.doc.policy_check for d in policies if not by_person(d)]
    if not again and all(c and c.get("key") == key and (c["sure"] or who is None) for c in checks):
        return False
    texts = {d.doc.id: ingestion.full_text(db, d.version.id) for d in policies if d.version}
    starts: dict[uuid.UUID, tuple[Span, str | None, str]] = {}  # The date, the words that give it, and where they stand.
    for d in policies:
        if start := _start(d, texts.get(d.doc.id, "")):
            starts[d.doc.id] = start
    events, by = _recorded(db, matter_id), None
    findings = [] if events else _findings(db, matter_id, docs)
    undated = [d for d in policies if d.doc.id not in starts and not by_person(d) and texts.get(d.doc.id)]
    answer = _ask(db, matter_id, who, holder, findings, undated, texts) if who is not None and (findings or undated) else None
    sure = not (findings or undated)  # Without a model, only what the analysis itself called an allegation is used.
    if answer is not None:
        by, sure = who.name if who else None, True
        chosen = {x.strip("[] ") for x in answer["events"]}
        findings = [x for n, x in enumerate(findings) if f"F{n + 1}" in chosen]
        named = {d.reference: d for d in undated}
        for x in answer["policies"]:
            d2 = named.get(x["ref"].strip("[] ").split(".")[0])
            if d2 is not None and citations.find(texts[d2.doc.id], x["quote"]) and (found := spans(x["quote"])) and len(set(found)) == 1:
                starts[d2.doc.id] = (found[0], x["quote"], "its text")
    else:
        findings = [x for x in findings if x[0].kind == "allegation"]
    events = events or [{"first": x.first.isoformat(), "last": x.last.isoformat(), "reference": c.reference, "citation_id": str(c.id)} for _, c, x in findings]
    # The model may have taken a while. Everything is read again before it is written.
    db.expire_all()
    docs = register.eligible(db, matter_id)
    if _key(db, matter_id, docs) != key:
        raise Defer("The documents changed while the policies were compared", after=1)
    policies = [d for d in docs if is_policy(d)]
    first = min((date.fromisoformat(x["first"]) for x in events), default=None)
    last = max((date.fromisoformat(x["last"]) for x in events), default=None)
    edges = [x for x in events if x["first"] == (first.isoformat() if first else "") or x["last"] == (last.isoformat() if last else "")]
    groups: dict[str, list[register.Doc]] = {}
    for d in policies:
        groups.setdefault(family(d.title), []).append(d)
    for same in groups.values():
        found_out = judge(same, {k: v[0] for k, v in starts.items()}, texts, first, last)
        for d in same:
            if d.doc.number not in found_out:
                continue
            state, why = found_out[d.doc.number]
            start = starts.get(d.doc.id)
            cite = citations.issue(db, matter_id, d.doc, d.source, d.version, start[1], texts[d.doc.id]) if start and start[1] and d.source and d.version else None
            d.doc.policy_check = {
                "state": state, "why": why, "from": str(start[0]) if start else None, "from_where": start[2] if start else None, "citation_id": str(cite.id) if cite else None, "events": edges[:6],
                "events_from": first.isoformat() if first else None, "events_to": last.isoformat() if last else None, "by": by, "sure": sure, "key": key, "version_id": str(d.version.id) if d.version else None, "at": m.now().isoformat(),
                "own_date": _own_date(d),
            }  # fmt: skip
    db.flush()
    return True


def _own_date(d: register.Doc) -> bool:
    return bool((d.doc.policy_check or {}).get("own_date"))


def _start(d: register.Doc, text: str) -> tuple[Span, str | None, str] | None:
    """A person's date, then the later of what the document prints and what its file name says. A history of older versions is often printed too."""
    recorded = spans(d.doc.applies_from or "")
    if recorded and _own_date(d):
        return recorded[0], None, "the date you entered"
    printed = in_text(text)
    if recorded and (printed is None or recorded[0].first >= printed[0].first):
        words = next((x.group(0) for x in DATES.finditer(text) if spans(x.group(0)) == recorded[:1]), None)
        printed = recorded[0], words or ""
    named = in_title(d.title)
    if printed and (named is None or printed[0].first >= named.first):
        return printed[0], printed[1] if len(printed[1]) >= 8 else None, "its text"
    return (named, None, "its file name") if named else None


def _ask(db: Session, matter_id: uuid.UUID, who: hearing_reader.Reader, holder: str, findings: list[Any], undated: list[register.Doc], texts: dict[uuid.UUID, str]) -> dict[str, Any] | None:
    passages: list[hearing_reader.Passage] = [(d.reference, d.title, texts[d.doc.id][:1500]) for d in undated]
    passages += [(f"F{n + 1}", f"Finding, {s.kind}", f"{s.date}: {s.text}"[:400]) for n, (s, _, _) in enumerate(findings)]
    kept, size = [], 0
    for p in passages:
        size += len(p[1]) + len(p[2]) + 60
        if size > who.size:
            break
        kept.append(p)
    said = db.scalars(select(m.Allegation.text).where(m.Allegation.matter_id == matter_id, m.Allegation.archived_at.is_(None)).order_by(m.Allegation.number))
    header = "Allegations:\n" + ("\n".join(f"- {x[:600]}" for x in said) or "- None recorded. Use the findings that are allegations.")
    try:
        return who.ask(db, holder, hearing_reader.POLICIES, TASK, header, kept, SCHEMA)
    except local.NotReady:
        db.rollback()
        return None


def judge(same: list[register.Doc], starts: dict[uuid.UUID, Span], texts: dict[uuid.UUID, str], first: date | None, last: date | None) -> dict[int, tuple[str, str]]:
    """The rules, for the versions of one policy, by the number of the document. What a person marked is never judged, and settles the others when it applied."""
    out: dict[int, tuple[str, str]] = {}
    at = lambda d: starts.get(d.doc.id)  # noqa: E731
    marked = [d for d in same if d.doc.applicability == "applies"]
    rest = [d for d in same if not by_person(d)]
    kept: dict[str, register.Doc] = {normalise(texts.get(d.doc.id, "")): d for d in marked}
    todo = []
    for d in sorted(rest, key=lambda d: (at(d) is None, d.doc.number)):
        words = normalise(texts.get(d.doc.id, ""))
        if words and words in kept:
            out[d.doc.number] = ("copy", f"The same text as {kept[words].reference}, which is used instead")
        else:
            kept[words] = d
            todo.append(d)
    if marked:
        for d in todo:
            out[d.doc.number] = ("replaced", f"You said that {marked[0].reference} applied")
    elif len(todo) == 1:
        out[todo[0].doc.number] = _alone(at(todo[0]), first, last)
    elif first is None or last is None or any(at(d) is None for d in todo):
        missing = [d.reference for d in todo if at(d) is None]
        why = f"No start date was found for {', '.join(missing)}" if missing else "The dates of the events are not known"
        out |= {d.doc.number: ("unclear", f"{why}, so the versions cannot be told apart") for d in todo}
    else:
        out |= _versions(sorted(todo, key=lambda d: starts[d.doc.id].first), starts, first, last)
    return out


def _alone(start: Span | None, first: date | None, last: date | None) -> tuple[str, str]:
    only = "it is the only version in this case"
    if start is None:
        return "assumed", f"Taken to apply because {only}. No start date was found in it"
    if first is None or last is None:
        return "assumed", f"Taken to apply because {only}. It is from {start}, and the dates of the events are not known"
    if start.last <= first:
        return "applies", f"From {start}, before the events, and {only}"
    if start.first > last:
        return "later", f"It is from {start}, after the events. The version before it is not in this case"
    if start.first <= first:
        return "assumed", f"Taken to apply because {only}. It is from {start}, the same {'month' if start.first.month == start.last.month else 'year'} as the events, and the day is not given"
    return "part", f"It started in {start}, while the events were going on. The version before it is not in this case"


def _versions(todo: list[register.Doc], starts: dict[uuid.UUID, Span], first: date, last: date) -> dict[int, tuple[str, str]]:
    out: dict[int, tuple[str, str]] = {}
    for d, after in zip(todo, [*todo[1:], None], strict=True):
        start, then = starts[d.doc.id], starts[after.doc.id] if after else None
        if then is not None and after is not None and then.first <= start.last:
            return {x.doc.number: ("unclear", f"{d.reference} and {after.reference} are both from {start} but their text differs" if then == start else f"The dates of {d.reference} and {after.reference} overlap") for x in todo}
        if then is not None and after is not None and then.last <= first:
            out[d.doc.number] = ("replaced", f"{after.reference} replaced it in {then}, before the events" if then.first != then.last else f"{after.reference} replaced it on {then}, before the events")
        elif start.last <= first:
            out[d.doc.number] = ("applies", f"From {start}, before the events" + (f", until {after.reference} replaced it" if after and then and then.first <= last else ""))
        elif start.first > last:
            out[d.doc.number] = ("not_yet", f"It is from {start}, after the events")
        elif start.first <= first:
            return {x.doc.number: ("unclear", f"{d.reference} is from {start}, and the events began in the same {'month' if start.first.month == start.last.month else 'year'}") for x in todo}
        else:
            out[d.doc.number] = ("applies", f"From {start}, so for the later events")
    if not any(s == "applies" for s, _ in out.values()):  # Every version came after the events.
        n = todo[0].doc.number
        out[n] = ("later", f"{out[n][1]}. The version before it is not in this case")
    elif starts[todo[0].doc.id].first > first:
        n = todo[0].doc.number
        out[n] = ("part", f"{out[n][1]}. The version before it is not in this case")
    return out


# --- What people see ----------------------------------------------------------------------------------------------
def warnings(db: Session, matter_id: uuid.UUID) -> list[str]:
    """Only what the dates do not settle. One line for each thing to decide, and not one for each file."""
    docs = of_case(db, matter_id)
    out, unchecked, unsure = [], [], []
    names: dict[str, list[register.Doc]] = {}
    for d in docs:
        c = current(d)
        if d.doc.applicability == "uncertain":
            unsure.append(d)
        elif c is None and not by_person(d):
            unchecked.append(d)
            names.setdefault(family(d.title), []).append(d)
        elif c is not None and c["state"] in ("later", "part"):
            out.append(f"{d.reference} {d.title}: {c['why']}. Ask for the earlier version")
        elif c is not None and c["state"] == "unclear":
            names.setdefault(family(d.title), []).append(d)
    for same in names.values():
        why = next((c["why"] for d in same if (c := current(d))), None)
        if len(same) > 1:
            out.append(f"{', '.join(d.reference for d in same)} look like versions of the same policy. {f'{why}. ' if why else ''}Decide which one applied")
    if unsure:
        out.append(f"{', '.join(d.reference for d in unsure)}: you marked it as uncertain whether this applied")
    if unchecked:
        out.append(f"{', '.join(d.reference for d in unchecked)}: Stratum has not yet compared the dates of {'this policy' if len(unchecked) == 1 else 'these policies'}. Let it do so, or confirm that this version applied at the time of the events")
    return out


def overview(db: Session, matter_id: uuid.UUID) -> dict[str, Any] | None:
    docs = of_case(db, matter_id)
    checks = [(d, c) for d in docs if (c := current(d))]
    if not docs:
        return None
    rows = []
    for d in docs:
        c = current(d)
        state = "yours" if by_person(d) else c["state"] if c else "waiting"
        why = {"applies": "You said that it applied", "uncertain": "You marked it as uncertain"}[d.doc.applicability] if by_person(d) else c["why"] if c else "Not compared yet"
        rows.append({"id": d.doc.id, "reference": d.reference, "title": d.title, "state": state, "why": why, "from": c["from"] if c else None, "from_where": c["from_where"] if c else None, "citation_id": c["citation_id"] if c else None})
    good = [d for d, c in checks if c["state"] == "applies"]
    guessed = [d for d, c in checks if c["state"] == "assumed"]
    aside = [d for d, c in checks if c["state"] in SET_ASIDE]
    some = lambda x, one, many: f"{len(x)} {one if len(x) == 1 else many}"  # noqa: E731
    parts = [x for x in (good and f"{some(good, 'policy', 'policies')} applied by {'its' if len(good) == 1 else 'their'} dates", guessed and f"{some(guessed, 'is', 'are')} taken to apply", aside and f"{some(aside, 'copy or other version is', 'copies or other versions are')} not used") if x]
    newest = max((c for _, c in checks), key=lambda c: c["at"], default=None)
    return {"summary": f"Stratum compared the dates: {', '.join(parts)}" if parts else None, "rows": rows, "checked_at": newest["at"] if newest else None, "by": newest["by"] if newest else None,
            "events_from": newest["events_from"] if newest else None, "events_to": newest["events_to"] if newest else None, "events": newest["events"] if newest else []}  # fmt: skip


def said(db: Session, matter_id: uuid.UUID) -> list[str]:
    """For the script: what rests on dates alone, so that the chair can ask about it."""
    docs = [(d, c) for d in of_case(db, matter_id) if (c := current(d))]
    out = []
    for state, text in (("applies", "Stratum worked out from the dates that these applied at the time, and nobody has confirmed it"), ("assumed", "These are taken to apply because no other version is in the case, and nobody has confirmed it")):
        if found := [f"{d.reference}{f' ({c["from"]})' if c['from'] else ''}" for d, c in docs if c["state"] == state]:
            out.append(f"{text}: {', '.join(found)}. Ask whether anyone disagrees about which policy applied.")
    return out


# --- When it runs -------------------------------------------------------------------------------------------------
def queue(db: Session, matter_id: uuid.UUID, again: bool = False) -> bool:
    """Once for each state of the case, or whenever a person asks. Waits until the documents have been read."""
    J, A = m.Job, m.DocumentAnalysis
    docs = register.eligible(db, matter_id)
    todo = [d for d in docs if is_policy(d) and not by_person(d)]
    if not todo:
        return False
    if db.scalar(select(J.id).where(J.kind == "case.policies", J.status == "queued", J.matter_id == matter_id).limit(1)):
        return True
    if not again:
        if db.scalar(select(A.id).where(A.matter_id == matter_id, A.status.in_(("waiting", "running")), A.prompt_version == register.PROMPT_VERSION, A.source_version_id.in_({d.version.id for d in docs if d.version})).limit(1)):
            return False
        key = _key(db, matter_id, docs)
        if all(d.doc.policy_check and d.doc.policy_check.get("key") == key for d in todo):
            return False
    enqueue(db, "case.policies", {"matter_id": str(matter_id), "again": again}, client_id=todo[0].doc.client_id, matter_id=matter_id, priority="interactive" if again else "routine", idempotency_key=None if again else f"policies:{matter_id}:{key}")
    return True


@job("case.policies", "gpu")
def compare(db: Session, row: m.Job) -> dict[str, Any]:
    matter_id = uuid.UUID(row.payload["matter_id"])
    hearing_reader.tidy(db, matter_id)
    who = hearing_reader.Reader(db, matter_id)
    changed = settle(db, matter_id, None if who.why_not(db) else who, f"job:{row.id}", bool(row.payload.get("again")))
    emit(db, "case", {"id": str(matter_id)}, row.client_id, matter_id)
    return {"changed": changed}
