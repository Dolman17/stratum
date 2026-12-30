"""References that the server issues to one exact version of a document. A model may only use what was issued here.

A quotation must be in the text of that version. Its place is then worked out from the stored layout and never guessed: where no
exact place is known, the reference says so and opens the right version with the checked extract."""

from __future__ import annotations

import hashlib
import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .. import models as m
from ..context import Ctx
from ..errors import ApiError
from . import ingestion

SAME = {"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-"}
CLAUSE = re.compile(r"^\s*(?:clause|section|paragraph)?\s*(\d{1,3}(?:\.\d{1,3}){0,4})[.):]?\s+\S", re.I | re.M)
LONGEST = 1500


def _plain(text: str) -> tuple[str, list[int]]:
    """Lower case, one space for any gap, plain quotation marks, and where each character came from."""
    out, at, gap = [], [], True
    for i, c in enumerate(text):
        if c.isspace():
            if not gap:
                out.append(" ")
                at.append(i)
            gap = True
            continue
        gap = False
        for x in SAME.get(c, c).lower():
            out.append(x)
            at.append(i)
    return "".join(out), at


def find(text: str, quote: str) -> tuple[int, int] | None:
    """Where a quotation stands, regardless of line breaks and the shape of quotation marks. Any other difference fails."""
    wanted = _plain(quote)[0].strip(" .\"'")
    if len(wanted) < 3:
        return None
    body, at = _plain(text)
    start = body.find(wanted)
    return (at[start], at[start + len(wanted) - 1] + 1) if start >= 0 else None


def reference(doc: m.CaseDocument, source: m.Source | None) -> str:
    """Short and lasting: the number of a document never changes and is never used again."""
    kind = source.kind if source else ""
    letter = "P" if kind == "policy" or doc.classification == "policy" else "T" if kind == "template" or doc.classification == "template" else "E"
    return f"{letter}{doc.number}"


def _clause(text: str, start: int) -> str | None:
    """The numbered clause that a policy passage stands in."""
    found = None
    line_end = text.find("\n", start)
    for hit in CLAUSE.finditer(text, max(0, start - 6000), line_end if line_end >= 0 else len(text)):
        found = hit.group(1)
    return found


def place(db: Session, version: m.SourceVersion, source: m.Source, start: int, end: int, text: str) -> tuple[dict[str, Any], str, str | None]:
    """Locator, how exact it is, and what a reader should know about it."""
    C, L = m.SourceChunk, m.SourceLayout
    chunk = db.scalar(select(C).where(C.source_version_id == version.id, C.char_start <= start, C.char_end > start).order_by(C.ordinal).limit(1))
    locator: dict[str, Any] = {"char_start": start, "char_end": end}
    if chunk is not None and chunk.start_ms is not None:
        return {**locator, "start_ms": chunk.start_ms, "end_ms": chunk.end_ms}, "exact", None
    if chunk is not None and chunk.page is not None:
        locator["page"] = chunk.page
    if source.kind == "policy" and (clause := _clause(text, start)):
        locator["clause"] = clause
    layout = db.scalar(select(L).where(L.source_version_id == version.id, L.char_start <= start).order_by(L.ordinal.desc()).limit(1))
    if layout is None:
        if version.mime.startswith("text/"):
            return {**locator, "line": text.count("\n", 0, start) + 1}, "exact", None
        if "page" in locator:
            return locator, "page", "The place on the page is not known, because this file was read by an earlier version of Stratum. Read it again to find it"
        return locator, "extract", "This kind of file has no exact places. The words were checked against its text"
    extra, spans = layout.spans[0], layout.spans[1:]
    a, b = start - layout.char_start, end - layout.char_start
    hit = [s[2] for s in spans if s[0] < b and s[1] > a]
    if not hit:
        return locator, "page" if "page" in locator else "extract", "The place on the page is not known. The words were checked against the text of the file"
    note = None
    if layout.kind in ("area", "scan"):
        locator.update(boxes=hit[:40], width=layout.width, height=layout.height)
        if layout.kind == "scan":
            locator["scanned"] = True
            note = "Read from a scan" + (", and hard to recognise. Check the words against the picture" if (layout.quality or 0) < ingestion.POOR else ". Check the words against the picture")
    elif layout.kind == "cell":
        locator.update(sheet=extra.get("sheet"), range=hit[0] if len(hit) == 1 else f"{hit[0]}:{hit[-1]}")
    elif layout.kind == "paragraph":
        locator.update(hit[0])
    elif layout.kind == "email":
        locator.update(part=hit[0]["part"], subject=extra.get("subject"), sent=extra.get("sent"), sender=extra.get("from"))
    return locator, "exact", note


def issue(db: Session, matter_id: uuid.UUID, doc: m.CaseDocument, source: m.Source, version: m.SourceVersion, quote: str | None, text: str | None = None) -> m.Citation | None:
    """A reference to a passage, or to the whole document when no quotation is given. None when the words are not in this version."""
    if doc.matter_id != matter_id or source.id != version.source_id:
        return None
    if quote:
        body = text if text is not None else ingestion.full_text(db, version.id)
        found = find(body, quote[:LONGEST])
        if found is None:
            return None
        words = body[found[0] : found[1]]
        locator, precision, limitation = place(db, version, source, *found, body)
    else:
        words, locator, precision, limitation = "", {}, "document", "Refers to the document as a whole"
    mark = hashlib.sha256(f"{locator.get('char_start')}:{locator.get('char_end')}".encode()).hexdigest()
    C = m.Citation
    db.execute(insert(C).values(id=uuid.uuid4(), created_at=m.now(), client_id=doc.client_id, matter_id=matter_id, source_version_id=version.id, reference=reference(doc, source), quote=words, locator=locator,
                                precision=precision, limitation=limitation, fingerprint=mark).on_conflict_do_nothing())  # fmt: skip
    return db.scalar(select(C).where(C.matter_id == matter_id, C.source_version_id == version.id, C.fingerprint == mark))


def allowed(db: Session, matter_id: uuid.UUID, source: m.Source) -> bool:
    """The case still may use this source. An own source stays readable after its folder was unlinked, because it was evidence here."""
    if source.matter_id == matter_id:
        return True
    return db.scalar(select(m.MatterSource.id).where(m.MatterSource.matter_id == matter_id, m.MatterSource.source_id == source.id)) is not None


def where(locator: dict[str, Any]) -> str:
    bits = []
    if locator.get("clause"):
        bits.append(f"clause {locator['clause']}")
    if locator.get("sheet"):
        bits.append(f"sheet {locator['sheet']}, {locator.get('range')}")
    elif locator.get("page"):
        bits.append(f"page {locator['page']}")
    if locator.get("table"):
        bits.append(f"table {locator['table']}, row {locator.get('row')}")
    elif locator.get("paragraph"):
        bits.append(f"paragraph {locator['paragraph']}")
    if locator.get("heading"):
        bits.append(f"under “{locator['heading'][:60]}”")
    if locator.get("line"):
        bits.append(f"line {locator['line']}")
    if locator.get("part"):
        bits.append("message header" if locator["part"] == "header" else "message text")
    if locator.get("start_ms") is not None:
        s = locator["start_ms"] // 1000
        bits.append(f"at {s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}")
    return ", ".join(bits)


STATES = {
    "current": None, "superseded": "A newer version of this document exists. This reference still shows the version that was used",
    "removed": "This document was removed from the linked folder after it was used", "excluded": "This document has since been left out of the case",
    "withdrawn": "This case may no longer use this document", "erased": "This document was permanently removed",
}  # fmt: skip


def states(db: Session, matter_id: uuid.UUID, rows: list[m.Citation]) -> dict[uuid.UUID, str]:
    from . import register

    known = {d.version.id: d for d in register.documents(db, matter_id, all_versions=True) if d.version}
    out = {}
    for c in rows:
        d = known.get(c.source_version_id)
        if d is None:
            out[c.id] = "withdrawn"
        elif d.source is not None and d.source.state == "purged":
            out[c.id] = "erased"
        elif d.doc.excluded or d.item is not None and d.item.state == "excluded":
            out[c.id] = "excluded"
        elif d.gone:
            out[c.id] = "removed"
        else:
            out[c.id] = "current" if d.is_current else "superseded"
    return out


def listing(db: Session, matter_id: uuid.UUID, ids: set[uuid.UUID]) -> dict[str, dict[str, Any]]:
    """What a script shows beside each reference. A reference of another case is never among them."""
    if not ids:
        return {}
    rows = list(db.scalars(select(m.Citation).where(m.Citation.id.in_(ids), m.Citation.matter_id == matter_id)))
    state = states(db, matter_id, rows)
    titles = {v.id: (s.title, v.number, v.mime) for v, s in db.execute(select(m.SourceVersion, m.Source).join(m.Source, m.Source.id == m.SourceVersion.source_id).where(m.SourceVersion.id.in_({c.source_version_id for c in rows})))}
    out = {}
    for c in rows:
        title, number, mime = titles[c.source_version_id]
        shut = state[c.id] in ("withdrawn", "erased")
        out[str(c.id)] = {
            "id": str(c.id), "reference": c.reference, "title": "" if shut else title, "version": number, "mime": mime, "source_version_id": str(c.source_version_id), "quote": "" if shut else c.quote,
            "where": "" if shut else where(c.locator), "precision": c.precision, "limitation": c.limitation, "state": state[c.id], "state_note": STATES[state[c.id]],
        }  # fmt: skip
    return out


def open_one(ctx: Ctx, id_: uuid.UUID) -> dict[str, Any]:
    """The passage in its surroundings, from the exact version, if this person and this case may still see it."""
    c = ctx.get(m.Citation, id_)
    ctx.get(m.Matter, c.matter_id)
    version = ctx.db.get(m.SourceVersion, c.source_version_id)
    source = ctx.db.get(m.Source, version.source_id) if version else None
    if version is None or source is None or source.state == "purged":
        raise ApiError(410, "erased", "This document was permanently removed, so the reference can no longer be opened")
    if not allowed(ctx.db, c.matter_id, source):
        raise ApiError(403, "withdrawn", "This case may no longer use this document")
    if not ingestion.usable(version):
        raise ApiError(409, "quarantined", "This file is quarantined until it passes the malware scan")
    out = listing(ctx.db, c.matter_id, {c.id})[str(c.id)]
    text = ingestion.full_text(ctx.db, version.id)
    start, end = c.locator.get("char_start"), c.locator.get("char_end")
    if start is None or end is None:
        out.update(before="", passage="", after=text[:3000], truncated=len(text) > 3000)
    else:
        a, b = max(0, start - 900), min(len(text), end + 900)
        out.update(before=text[a:start], passage=text[start:end], after=text[end:b], truncated=a > 0 or b < len(text))
    newest = ctx.db.scalar(select(m.SourceVersion.id).where(m.SourceVersion.source_id == source.id).order_by(m.SourceVersion.number.desc()).limit(1))
    out.update(locator=c.locator, source_id=str(source.id), newest_version_id=str(newest), retrieved_at=version.retrieved_at.isoformat())
    ctx.audit("citation.opened", c)
    return out
