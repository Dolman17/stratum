"""Pseudonymise text before it may leave the machine. The map stays local and encrypted."""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("EMAIL", re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")),
    ("NI_NUMBER", re.compile(r"\b[A-CEGHJ-PR-TW-Z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D]\b", re.I)),
    ("PHONE", re.compile(r"(?<!\d)(?:\+44\s?\(?0?\)?\s?|0)(?:\d[\s-]?){9,10}(?!\d)")),
    ("POSTCODE", re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b")),
    ("URL", re.compile(r"https?://\S+")),
    ("BIRTH_DATE", re.compile(r"(?i)(?<=\bborn on )\S+(?: \w+ \d{4})?|(?<=\bdob: )\S+|(?<=\bdate of birth: )\S+")),
    ("ACCOUNT", re.compile(r"\b(?:\d{2}-\d{2}-\d{2}|\d{8})\b")),
    ("REFERENCE", re.compile(r"\bSTR-\d{4}-\d{4,}\b")),
]
COMMON = {
    "The", "This", "That", "These", "He", "She", "They", "It", "We", "I", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
    "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December", "Employment", "Rights",
    "Act", "Code", "Practice", "England", "Wales", "Scotland", "Northern", "Ireland", "Human", "Resources", "United", "Kingdom", "Acas", "Equality",
    "Section", "Dear", "Kind", "Regards", "Page", "Policy", "Procedure",
}  # fmt: skip
ROLES = re.compile(r"(?i)\b(?:the only|sole|first|head of|director of|chief)\s+[\w ]{3,40}")


def known_names(db: Session, client_id: uuid.UUID | None) -> list[tuple[str, str]]:
    names: list[tuple[str, str]] = []
    if client_id:
        client = db.get(m.Client, client_id)
        if client:
            names.append((client.name, "ORGANISATION"))
        people = list(db.scalars(select(m.Contact.name).where(m.Contact.client_id == client_id)))
        for p in db.scalars(select(m.Participant).where(m.Participant.client_id == client_id)):
            people += [p.name] + ([p.pseudonym] if p.pseudonym else [])
        people += [n for n in db.scalars(select(m.Speaker.display_name).where(m.Speaker.client_id == client_id)) if n]
        people += list(db.scalars(select(m.Settlement.employee_name).where(m.Settlement.client_id == client_id)))
        names += [(p, "PERSON") for p in people]
    names += [(n, "PERSON") for n in db.scalars(select(m.User.display_name))]
    return [(n.strip(), kind) for n, kind in names if len(n.strip()) > 1]


TITLED = re.compile(r"\b(?:Mr|Mrs|Ms|Miss|Mx|Dr|Prof)\.?\s+(?:[A-Z][\w'’-]*\.?\s*){0,2}[A-Z][\w'’-]+")
PROPER = re.compile(r"\b[A-Z][a-z]{2,}(?:\s+[A-Z][a-z'’-]{2,})+\b")
ROLE_WORDS = {
    "a", "an", "the", "hr", "human", "resources", "manager", "managers", "director", "employee", "employer", "witness", "chair", "chairs",
    "supervisor", "officer", "controller", "company", "colleague", "colleagues", "investigator", "representative", "union", "head", "team", "leader",
    "lead", "staff", "panel", "appellant", "claimant", "complainant", "operator", "assistant", "adviser", "advisor", "stock", "warehouse", "site",
    "department", "author", "unknown", "customer", "client", "driver", "line", "senior", "deputy",
}  # fmt: skip


def names_in(who: str) -> str | None:
    """The part of "who said it" that is a name. A role such as "the stock controller" is not one."""
    words = [w.strip(".,;:()") for w in who.split()]
    kept = [w for w in words if w[:1].isupper() and w.lower() not in ROLE_WORDS]
    return " ".join(kept) if any(len(w) > 2 for w in kept) else None


class Redactor:
    def __init__(self, names: list[tuple[str, str]], strict: bool = False):
        """With ``strict``, everything that merely looks like a name goes too, because nobody will look before it is sent."""
        self.strict = strict
        self.map: dict[str, str] = {}
        self.tokens: dict[str, str] = {}
        self.forms: dict[str, set[str]] = {}  # How each one was written, to find a quotation again.
        self.counts: dict[str, int] = {}
        self.names: list[tuple[re.Pattern[str], str, str]] = []
        for full, kind in sorted(set(names), key=lambda x: -len(x[0])):
            variants = [full]
            if kind == "PERSON":
                variants += [p for p in re.split(r"[\s.]+", full) if len(p) > 2 and p not in ("Mrs", "Miss", "Prof")]
            for v in variants:
                self.names.append((re.compile(rf"(?<!\w){re.escape(v)}(?!\w)", re.I), kind, full))

    def token(self, kind: str, original: str) -> str:
        key = f"{kind}:{original.lower()}"
        if key not in self.tokens:
            self.counts[kind] = self.counts.get(kind, 0) + 1
            token = f"[{kind}_{self.counts[kind]}]"
            self.tokens[key] = token
            self.map[token] = original
        self.forms.setdefault(self.tokens[key], set()).add(original)
        return self.tokens[key]

    def __call__(self, text: str) -> str:
        for kind, pattern in PATTERNS:
            text = pattern.sub(lambda x, k=kind: self.token(k, x.group(0)), text)  # type: ignore[misc]
        for pattern, kind, full in self.names:

            def swap(x: re.Match[str], k: str = kind, f: str = full) -> str:
                token = self.token(k, f)
                self.forms[token].add(x.group(0))
                return token

            text = pattern.sub(swap, text)
        if self.strict:
            text = TITLED.sub(lambda x: self.token("PERSON", x.group(0)), text)
            text = PROPER.sub(self._likely, text)
        return text

    def _likely(self, x: re.Match[str]) -> str:
        words = x.group(0).split()
        lead = next((i for i, w in enumerate(words) if w not in COMMON), len(words))
        rest = " ".join(words[lead:])
        return x.group(0) if len(words) - lead < 2 else " ".join([*words[:lead], self.token("NAME", rest)])


def restore(text: str, mapping: dict[str, str]) -> str:
    return re.sub(r"\[[A-Z_]+_\d+\]", lambda x: mapping.get(x.group(0), x.group(0)), text)


def restore_all(value: Any, mapping: dict[str, str]) -> Any:
    if isinstance(value, str):
        return restore(value, mapping)
    if isinstance(value, list):
        return [restore_all(v, mapping) for v in value]
    if isinstance(value, dict):
        return {k: restore_all(v, mapping) for k, v in value.items()}
    return value


def residual(text: str) -> list[str]:
    """Things a person should check by eye. Redaction alone cannot rule out re-identification."""
    out: list[str] = []
    for x in re.finditer(r"\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z'-]{2,})+)\b", text):
        words = x.group(1).split()
        if not all(w in COMMON for w in words):
            out.append(f"Possible name: {x.group(1)}")
    out += [f"Distinctive role: {x.group(0).strip()}" for x in ROLES.finditer(text)]
    out += [f"Exact date: {x}" for x in re.findall(r"\b\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|November|December) \d{4}\b", text)]
    return list(dict.fromkeys(out))[:60]
