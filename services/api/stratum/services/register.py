"""The register of a case: every document, what it is, how far it has been read, and what was left out.

Which documents a case may use is decided here once, for analysis, questions, preparation and coverage alike."""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import models as m
from ..context import Ctx
from ..errors import conflict, invalid
from ..jobs import enqueue
from . import ingestion

PROMPT_VERSION = "2026-12-hearing-1"
CLASS_OF_KIND = {"policy": "policy", "template": "template", "transcript": "transcript", "audio": "media", "email": "correspondence"}


@dataclass
class Doc:
    doc: m.CaseDocument
    source: m.Source | None
    version: m.SourceVersion | None
    item: m.FolderItem | None
    is_current: bool = True

    @property
    def reference(self) -> str:
        from .citations import reference

        if self.source is None and self.item is not None and self.item.matter_id is None and self.doc.classification == "unclassified":
            return f"P{self.doc.number}"
        return reference(self.doc, self.source)

    @property
    def title(self) -> str:
        return self.source.title if self.source else self.item.name if self.item else "Document"

    @property
    def gone(self) -> bool:
        if self.item is not None and self.item.state == "removed":
            return True
        return self.source is not None and (self.source.archived_at is not None or self.source.state != "active")

    @property
    def usable(self) -> bool:
        """May be used as evidence now. Templates are layouts, never evidence."""
        return not self.why_not()

    def why_not(self) -> str | None:
        if self.doc.excluded or self.item is not None and self.item.state == "excluded":
            return "excluded"
        if self.gone:
            return "removed"
        if self.doc.classification == "template" or self.source is not None and self.source.kind == "template":
            return "template"
        if self.source is None or self.version is None:
            return "not read"
        if self.doc.applicability == "does_not_apply":
            return "does not apply"
        if not ingestion.usable(self.version):
            return "not scanned"
        if self.version.extraction_status != "done":
            return "not read"
        return None


def links_of(db: Session, matter_id: uuid.UUID) -> list[m.FolderLink]:
    """The case's own folders, and the libraries of the same client that this case was allowed to use."""
    shared = select(m.LibraryCase.link_id).where(m.LibraryCase.matter_id == matter_id)
    client = select(m.Matter.client_id).where(m.Matter.id == matter_id).scalar_subquery()
    return list(db.scalars(select(m.FolderLink).where(m.FolderLink.state != "unlinked", m.FolderLink.client_id == client, or_(m.FolderLink.matter_id == matter_id, m.FolderLink.id.in_(shared))).order_by(m.FolderLink.created_at)))


def refresh(db: Session, matter_id: uuid.UUID) -> int:
    """Give every document of the case its number, once. A number is never given to another document."""
    S, D, I = m.Source, m.CaseDocument, m.FolderItem  # noqa: E741
    matter = db.scalar(select(m.Matter).where(m.Matter.id == matter_id).with_for_update())
    if matter is None:
        return 0
    links = [x.id for x in links_of(db, matter_id)]
    rows = list(db.scalars(select(D).where(D.matter_id == matter_id)))
    by_source, by_item = {d.source_id: d for d in rows if d.source_id}, {d.item_id: d for d in rows if d.item_id}
    number = max((d.number for d in rows), default=0)
    added = 0

    def new(**kw: Any) -> m.CaseDocument:
        nonlocal number, added
        number, added = number + 1, added + 1
        d = D(client_id=matter.client_id, matter_id=matter_id, number=number, **kw)
        db.add(d)
        return d

    for item in db.scalars(select(I).where(I.link_id.in_(links), I.state != "removed").order_by(I.path)):
        d = by_item.get(item.id) or (by_source.get(item.source_id) if item.source_id else None)
        if d is None:
            d = new(item_id=item.id, source_id=item.source_id)
        if item.source_id and d.source_id is None:
            d.source_id = item.source_id
        d.item_id = d.item_id or item.id
        by_item[item.id] = d
        if d.source_id:
            by_source[d.source_id] = d
    linked = select(m.MatterSource.source_id).where(m.MatterSource.matter_id == matter_id)
    held = select(S).where(S.client_id == matter.client_id, S.state != "purged", S.archived_at.is_(None), or_(S.matter_id == matter_id, S.id.in_(linked)), or_(S.external_id.is_(None), ~S.external_id.like("normalised:%")))
    for s in db.scalars(held.order_by(S.created_at, S.id)):
        d = by_source.get(s.id)
        if d is None:
            d = by_source[s.id] = new(source_id=s.id)
        if d.classification == "unclassified" and s.kind in CLASS_OF_KIND:
            d.classification = CLASS_OF_KIND[s.kind]
    db.flush()
    return added


def documents(db: Session, matter_id: uuid.UUID, all_versions: bool = False) -> list[Doc]:
    """The register as the case may see it now. Something of a library that the case may no longer use is not in it."""
    D, S, V, I = m.CaseDocument, m.Source, m.SourceVersion, m.FolderItem  # noqa: E741
    links = {x.id for x in links_of(db, matter_id)}
    linked = set(db.scalars(select(m.MatterSource.source_id).where(m.MatterSource.matter_id == matter_id)))
    docs = list(db.scalars(select(D).where(D.matter_id == matter_id).order_by(D.number)))
    sources = {s.id: s for s in db.scalars(select(S).where(S.id.in_({d.source_id for d in docs if d.source_id})))}
    items = {i.id: i for i in db.scalars(select(I).where(I.id.in_({d.item_id for d in docs if d.item_id})))}
    versions: dict[uuid.UUID, list[m.SourceVersion]] = {}
    for v in db.scalars(select(V).where(V.source_id.in_(sources)).order_by(V.number)):
        versions.setdefault(v.source_id, []).append(v)
    out = []
    for d in docs:
        source, item = sources.get(d.source_id) if d.source_id else None, items.get(d.item_id) if d.item_id else None
        if source is not None and source.matter_id != matter_id and source.id not in linked and not (item is not None and item.link_id in links):
            continue
        if source is None and (item is None or item.link_id not in links):
            continue
        have = versions.get(source.id, []) if source else []
        now = next((v for v in have if item is not None and v.id == item.version_id), have[-1] if have else None)
        if not all_versions:
            out.append(Doc(d, source, now, item))
        else:
            out += [Doc(d, source, v, item, v is now) for v in have] or [Doc(d, source, None, item)]
    return out


def eligible(db: Session, matter_id: uuid.UUID) -> list[Doc]:
    return [d for d in documents(db, matter_id) if d.usable]


def _facts(db: Session, matter_id: uuid.UUID, versions: set[uuid.UUID]) -> tuple[dict[uuid.UUID, m.DocumentAnalysis], set[uuid.UUID], dict[uuid.UUID, float]]:
    A, C, L = m.DocumentAnalysis, m.SourceChunk, m.SourceLayout
    read = {a.source_version_id: a for a in db.scalars(select(A).where(A.matter_id == matter_id, A.source_version_id.in_(versions), A.prompt_version == PROMPT_VERSION))}
    waiting = set(db.scalars(select(C.source_version_id).where(C.source_version_id.in_(versions), C.embedding_model.is_(None)).distinct()))
    held = set(db.scalars(select(C.source_version_id).where(C.source_version_id.in_(versions)).distinct()))
    quality = {i: float(q or 0) for i, q in db.execute(select(L.source_version_id, func.min(L.quality)).where(L.source_version_id.in_(versions), L.quality.is_not(None)).group_by(L.source_version_id)).tuples()}
    return read, held - waiting, quality


def status(d: Doc, read: dict[uuid.UUID, m.DocumentAnalysis], indexed: set[uuid.UUID]) -> tuple[str, str | None]:
    """One word for how far a document has come, and why it goes no further."""
    if d.doc.excluded:
        return "excluded", d.doc.exclusion_reason or "Left out by you"
    if d.item is not None and d.item.state == "excluded":
        return "excluded", d.item.reason
    if d.gone:
        return "removed", "No longer in the linked folder" if d.item is not None else "Archived"
    if d.item is not None and d.item.state in ("blocked", "failed") and (d.version is None or d.item.revision != d.item.stored_revision):
        return "failed", d.item.reason
    if d.version is None:
        return "discovered", "Waiting to be read"
    v = d.version
    if v.scan_status == "infected":
        return "failed", "Malware was found. The file is quarantined"
    if v.extraction_status == "failed":
        return "failed", v.extraction_error
    if v.extraction_status == "not_applicable":
        return "discovered", "A recording. Confirm that it may be transcribed, and Stratum turns it into text"
    if v.extraction_status == "pending" or not ingestion.usable(v):
        return "discovered", "Waiting to be scanned and read"
    a = read.get(v.id)
    if a is not None and a.status == "done":
        return "analysed", v.extraction_error
    if a is not None and a.status in ("partial", "failed"):
        return "indexed" if v.id in indexed else "extracted", a.error or "Not all of it could be read"
    return ("indexed" if v.id in indexed else "extracted"), v.extraction_error


def coverage(db: Session, matter_id: uuid.UUID) -> dict[str, Any]:
    """What the case holds and what was really read. Says plainly when something is missing."""
    docs = documents(db, matter_id)
    read, indexed, _ = _facts(db, matter_id, {d.version.id for d in docs if d.version})
    counts: Counter[str] = Counter()
    missing = []
    for d in docs:
        word, why = status(d, read, indexed)
        kind = "template" if d.why_not() == "template" else word
        counts[kind] += 1
        if kind in ("discovered", "failed") or kind in ("extracted", "indexed"):
            missing.append({"reference": d.reference, "title": d.title, "status": word, "reason": why or "Not analysed yet"})
    links = links_of(db, matter_id)
    wanted = sum(counts[k] for k in ("discovered", "extracted", "indexed", "analysed", "failed"))
    waiting = db.scalar(select(func.count()).select_from(m.FolderItem).where(m.FolderItem.link_id.in_([x.id for x in links]), m.FolderItem.state == "waiting")) or 0
    stale = [x.path for x in links if x.last_success_at is None or x.last_error or x.state == "paused" or x.listing]
    whole = bool(wanted) and counts["analysed"] == wanted and not waiting and not stale
    by = [a.model or "" for v, a in read.items() if a.status == "done" and a.parts]
    claude = sum("Claude" in x for x in by)
    who = "the local model" if not claude else "Claude" if claude == len(by) else f"Claude ({claude}) and the local model"
    if not wanted:
        text = "There are no documents in this case yet"
    elif whole:
        text = f"All {wanted} documents were read and analysed by {who}"
    else:
        text = f"{counts['analysed']} of {wanted} documents were analysed by {who}. {len(missing)} still {'needs' if len(missing) == 1 else 'need'} attention or time" + (", and a linked folder is not up to date" if stale else "")
    return {"counts": dict(counts), "documents": wanted, "analysed": counts["analysed"], "complete": whole, "summary": text, "missing": missing[:200], "stale_folders": stale, "waiting": waiting}


def rows(ctx: Ctx, matter_id: uuid.UUID) -> list[dict[str, Any]]:
    db = ctx.db
    docs = documents(db, matter_id)
    ids = {d.version.id for d in docs if d.version}
    read, indexed, quality = _facts(db, matter_id, ids)
    every = {v: s for v, s in db.execute(select(m.SourceVersion.id, m.SourceVersion.source_id).where(m.SourceVersion.source_id.in_({d.source.id for d in docs if d.source}))).tuples()}
    used: Counter[uuid.UUID] = Counter()
    for v in db.scalars(select(m.EvidenceLink.source_version_id).where(m.EvidenceLink.matter_id == matter_id, m.EvidenceLink.archived_at.is_(None))):
        if v in every:
            used[every[v]] += 1
    for c in scripted(db, matter_id):
        if c.source_version_id in every:
            used[every[c.source_version_id]] += 1
    twins: dict[str, list[Doc]] = {}
    for d in docs:
        if d.version:
            twins.setdefault(d.version.sha256, []).append(d)
    out = []
    for d in docs:
        word, why = status(d, read, indexed)
        a, got = read.get(d.version.id) if d.version else None, d.version
        out.append({
            "id": d.doc.id, "version": d.doc.version, "reference": d.reference, "number": d.doc.number, "title": d.title, "path": d.item.path if d.item else d.source.path if d.source else None,
            "origin": "Dropbox" if d.item else {"upload": "Uploaded", "gmail": "Email", "recording": "Recording", "generated": "Made by Stratum", "microsoft": "Teams"}.get(d.source.provider if d.source else "", "Added"),
            "classification": d.doc.classification, "status": word, "reason": why, "evidence": d.why_not() != "template", "source_id": d.source.id if d.source else None, "version_id": got.id if got else None, "version_number": got.number if got else None,
            "versions": sum(s == d.source.id for s in every.values()) if d.source else 0, "mime": got.mime if got else None, "size": got.size if got else d.item.size if d.item else 0, "pages": got.page_count if got else None,
            "quality": quality.get(got.id) if got else None, "reviewed_at": d.doc.reviewed_at, "reviewed_current": bool(got and d.doc.reviewed_version_id == got.id), "analysed_at": a.finished_at if a else None,
            "analysed_by": a.model if a else None, "analysed_parts": f"{a.parts_done} of {a.parts}" if a and a.parts else None, "citations": used[d.source.id] if d.source else 0, "item_id": d.item.id if d.item else None,
            "duplicate_of": [x.reference for x in twins.get(got.sha256, []) if x.doc.id != d.doc.id] if got else [], "applies_from": d.doc.applies_from, "policy_version": d.doc.policy_version, "applicability": d.doc.applicability,
            "applicability_note": d.doc.applicability_note, "retry": word == "failed",
        })  # fmt: skip
    return out


def scripted(db: Session, matter_id: uuid.UUID) -> list[m.Citation]:
    """The references in the newest script of every hearing of the case."""
    from .scripts import cited

    P = m.HearingPlan
    ids: set[uuid.UUID] = set()
    for s in db.scalars(select(m.ScriptVersion).join(P, P.script_id == m.ScriptVersion.id).where(m.ScriptVersion.matter_id == matter_id)):
        ids |= cited(s.content)
    return list(db.scalars(select(m.Citation).where(m.Citation.id.in_(ids), m.Citation.matter_id == matter_id)))


def policy_warnings(db: Session, matter_id: uuid.UUID) -> list[str]:
    """Policies whose use is not certain. The newest one is never assumed to be the one that applied."""
    out: list[str] = []
    names: dict[str, list[Doc]] = {}
    for d in eligible(db, matter_id):
        if d.doc.classification != "policy" and (d.source is None or d.source.kind != "policy"):
            continue
        if d.doc.applicability in ("not_checked", "uncertain"):
            known = f"dated {d.doc.applies_from}" if d.doc.applies_from else "with no date found in it"
            out.append(f"{d.reference} {d.title}, {known}: confirm that this version applied at the time of the events")
        names.setdefault(" ".join(w for w in d.title.lower().replace("_", " ").rsplit(".", 1)[0].split() if not any(c.isdigit() for c in w)), []).append(d)
    for same in names.values():
        if len(same) > 1 and sum(d.doc.applicability == "applies" for d in same) != 1:
            out.append(f"{', '.join(d.reference for d in same)} look like versions of the same policy. Decide which one applied")
    return out


def exclude(ctx: Ctx, doc: m.CaseDocument, on: bool, reason: str | None) -> None:
    from . import folders

    if doc.item_id and (item := ctx.db.get(m.FolderItem, doc.item_id)) is not None and item.matter_id == doc.matter_id and (item.state == "excluded") != on:
        ctx.require_owner()
        folders.set_item(ctx, item, "exclude" if on else "include")
    doc.excluded, doc.exclusion_reason = on, reason if on else None
    ctx.audit("register.excluded" if on else "register.included", doc)


def reprocess(ctx: Ctx, matter_id: uuid.UUID, doc_id: uuid.UUID) -> None:
    d = next((x for x in documents(ctx.db, matter_id) if x.doc.id == doc_id), None)
    if d is None:
        raise invalid("That document is not in this case")
    if d.version is None or d.item is not None and d.item.state in ("blocked", "failed"):
        from . import folders

        if d.item is None:
            raise conflict("nothing_to_retry", "There is no file to read again")
        folders.set_item(ctx, d.item, "retry")
        return
    if d.version.scan_status == "infected":
        raise conflict("quarantined", "An infected file cannot be processed")
    if d.version.extraction_status == "not_applicable":
        raise conflict("recording", "This is a recording. Confirm that it may be transcribed instead")
    analysis = ctx.db.scalar(select(m.DocumentAnalysis).where(m.DocumentAnalysis.matter_id == matter_id, m.DocumentAnalysis.source_version_id == d.version.id, m.DocumentAnalysis.prompt_version == PROMPT_VERSION))
    if analysis is not None and analysis.status != "running":
        analysis.status, analysis.parts_done, analysis.error, analysis.rejected = "waiting", 0, None, 0
    if d.version.extraction_status == "failed":
        d.version.extraction_status, d.version.extraction_error = "pending", None
    enqueue(ctx.db, "ingest.process", {"version_id": str(d.version.id)}, client_id=d.version.client_id, matter_id=matter_id, priority="interactive")
    ctx.audit("register.reprocessed", d.doc)
