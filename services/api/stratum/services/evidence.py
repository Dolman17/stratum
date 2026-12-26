from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import select

from .. import models as m
from ..context import Ctx
from ..errors import invalid


def normalise(text: str) -> str:
    text = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", text).strip().lower()


def quote_present(quote: str, text: str) -> bool:
    q = normalise(quote).strip(" .\"'")
    return len(q) >= 3 and q in normalise(text)


def check_quote(ctx: Ctx, version_id: uuid.UUID, quote: str) -> dict[str, Any] | None:
    """Locate a quotation in a source version. Returns its page and offsets, or None when it is not there."""
    chunks = ctx.db.scalars(select(m.SourceChunk).where(m.SourceChunk.source_version_id == version_id).order_by(m.SourceChunk.ordinal)).all()
    for i, c in enumerate(chunks):
        following = chunks[i + 1].text if i + 1 < len(chunks) else ""
        if quote_present(quote, c.text) or quote_present(quote, c.text + following):
            out: dict[str, Any] = {"char_start": c.char_start, "char_end": c.char_end}
            if c.page is not None:
                out["page"] = c.page
            if c.start_ms is not None:
                out["start_ms"] = c.start_ms
            return out
    return None


def prepare_link(ctx: Ctx, x: m.EvidenceLink, changes: dict[str, Any] | None = None) -> None:
    """A quotation must exist in the source it cites; otherwise the link is refused."""
    quote = (changes or {}).get("quote", x.quote) or ""
    version_id = x.source_version_id
    if quote and (changes is None or "quote" in changes):
        version = ctx.get(m.SourceVersion, version_id)
        if version.extraction_status == "done":
            found = check_quote(ctx, version.id, quote)
            if found is None:
                raise invalid("That quotation does not appear in the source", quote="Not found in the source")
            if changes is None:
                x.locator = {**found, **(x.locator or {})}
            else:
                changes["locator"] = {**found, **(changes.get("locator") or {})}


ENDPOINTS: dict[str, Any] = {
    "allegation": m.Allegation, "source": m.Source, "participant": m.Participant, "chronology": m.ChronologyEvent, "finding": m.Finding,
}  # fmt: skip


def check_edge(ctx: Ctx, x: m.EvidenceEdge) -> None:
    for side in ("from", "to"):
        kind, id_ = getattr(x, f"{side}_kind"), getattr(x, f"{side}_id")
        row = ctx.get(ENDPOINTS[kind], id_)
        if kind == "source":
            linked = row.matter_id == x.matter_id or ctx.db.scalar(
                select(m.MatterSource.id).where(m.MatterSource.source_id == id_, m.MatterSource.matter_id == x.matter_id)
            )
            if not linked:
                raise invalid("Link the source to this matter first", **{f"{side}_id": "Not in this matter"})
        elif row.matter_id != x.matter_id:
            raise invalid("Both ends must belong to this matter", **{f"{side}_id": "Different matter"})
    if (x.from_kind, x.from_id) == (x.to_kind, x.to_id):
        raise invalid("Link two different items", to_id="Same as the start")


def _where(ctx: Ctx, model: Any, matter_id: uuid.UUID, order: Any = None) -> list[Any]:
    where = [model.matter_id == matter_id]
    if hasattr(model, "archived_at"):
        where.append(model.archived_at.is_(None))
    return ctx.all(model, *where, order=order)


def source_titles(ctx: Ctx, version_ids: set[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    rows = ctx.db.execute(select(m.SourceVersion, m.Source).join(m.Source, m.Source.id == m.SourceVersion.source_id).where(m.SourceVersion.id.in_(version_ids or {uuid.uuid4()})))
    return {v.id: {"title": s.title, "number": v.number, "source_id": s.id, "kind": s.kind} for v, s in rows}


def matrix(ctx: Ctx, matter_id: uuid.UUID) -> dict[str, Any]:
    """Allegations against people. An empty cell is 'not assessed', never a silent blank."""
    ctx.get(m.Matter, matter_id)
    allegations = _where(ctx, m.Allegation, matter_id, m.Allegation.number)
    people = _where(ctx, m.Participant, matter_id, m.Participant.created_at)
    links = _where(ctx, m.EvidenceLink, matter_id, m.EvidenceLink.created_at)
    gaps = [g for g in _where(ctx, m.EvidenceGap, matter_id) if g.state == "open"]
    titles = source_titles(ctx, {x.source_version_id for x in links})
    rows = []
    for a in allegations:
        cells = []
        for person in [*people, None]:
            pid = person.id if person else None
            mine = [x for x in links if x.allegation_id == a.id and x.participant_id == pid]
            flags = [g for g in gaps if g.allegation_id == a.id and g.participant_id == pid]
            relations = {x.relation for x in mine}
            if any(g.kind == "not_applicable" for g in flags):
                state = "not_applicable"
            elif any(g.kind == "conflicting" for g in flags) or {"supports", "contradicts"} <= relations:
                state = "conflicting"
            elif any(g.kind == "missing" for g in flags):
                state = "missing"
            elif relations & {"supports", "contradicts"}:
                state = "supports" if "supports" in relations else "contradicts"
            elif relations:
                state = "context"
            else:
                state = "not_assessed"
            cells.append({
                "participant_id": pid, "state": state,
                "links": [{"id": x.id, "version": x.version, "relation": x.relation, "quote": x.quote, "verification": x.verification, "locator": x.locator,
                           "source_version_id": x.source_version_id, **{k: titles[x.source_version_id][k] for k in ("title", "number")}} for x in mine],
                "gaps": [{"id": g.id, "kind": g.kind, "description": g.description} for g in flags],
            })  # fmt: skip
        relations = {x.relation for x in links if x.allegation_id == a.id}
        rows.append({
            "allegation": {"id": a.id, "number": a.number, "text": a.text, "status": a.status}, "cells": cells,
            "one_sided": bool(relations) and not {"supports", "contradicts"} <= relations and bool(relations & {"supports", "contradicts"}),
        })  # fmt: skip
    return {"participants": [{"id": p.id, "name": p.name, "role": p.role} for p in people], "rows": rows}


def graph(ctx: Ctx, matter_id: uuid.UUID) -> dict[str, Any]:
    ctx.get(m.Matter, matter_id)
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []

    def add(kind: str, id_: Any, label: str) -> str:
        key = f"{kind}:{id_}"
        nodes.setdefault(key, {"id": key, "kind": kind, "label": label[:140]})
        return key

    for a in _where(ctx, m.Allegation, matter_id, m.Allegation.number):
        add("allegation", a.id, f"{a.number}. {a.text}")
    for p in _where(ctx, m.Participant, matter_id):
        add("participant", p.id, p.name)
    links = _where(ctx, m.EvidenceLink, matter_id)
    titles = source_titles(ctx, {x.source_version_id for x in links})
    for x in links:
        t = titles[x.source_version_id]
        edges.append({"from": add("source", t["source_id"], t["title"]), "to": f"allegation:{x.allegation_id}", "relation": x.relation, "id": str(x.id), "derived": True})
        if x.participant_id:
            edges.append({"from": f"participant:{x.participant_id}", "to": f"source:{t['source_id']}", "relation": "mentions", "id": f"p-{x.id}", "derived": True})
    for f in _where(ctx, m.Finding, matter_id):
        if f.status != "superseded":
            key = add("finding", f.id, f"{f.finding_type}: {f.outcome}")
            if f.allegation_id:
                edges.append({"from": key, "to": f"allegation:{f.allegation_id}", "relation": "relates_to", "id": f"f-{f.id}", "derived": True})
    for e in _where(ctx, m.EvidenceEdge, matter_id):
        for side in ("from", "to"):
            kind, id_ = getattr(e, f"{side}_kind"), getattr(e, f"{side}_id")
            if f"{kind}:{id_}" not in nodes:
                row = ctx.db.get(ENDPOINTS[kind], id_)
                add(kind, id_, getattr(row, "title", None) or getattr(row, "text", None) or getattr(row, "name", "") if row else "Removed item")
        edges.append({"from": f"{e.from_kind}:{e.from_id}", "to": f"{e.to_kind}:{e.to_id}", "relation": e.relation, "id": str(e.id), "version": e.version, "derived": False})
    return {"nodes": list(nodes.values()), "edges": edges}


def finalise_finding(ctx: Ctx, f: m.Finding) -> None:
    """A final finding needs a named human, a rationale, and an explicit view of the contrary evidence."""
    from .workflow import check_finding

    check_finding(ctx, f)
    missing = {}
    if not f.rationale.strip():
        missing["rationale"] = "Explain the reasoning"
    if f.finding_type == "finding":
        links = ctx.db.scalars(select(m.EvidenceLink).join(m.FindingEvidence, m.FindingEvidence.evidence_link_id == m.EvidenceLink.id).where(m.FindingEvidence.finding_id == f.id)).all()
        if not links:
            missing["evidence"] = "Link the evidence this finding relies on"
        contrary = ctx.db.scalars(
            select(m.EvidenceLink.id).where(m.EvidenceLink.allegation_id == f.allegation_id, m.EvidenceLink.relation == "contradicts", m.EvidenceLink.archived_at.is_(None))
        ).all()
        if set(contrary) - {x.id for x in links}:
            missing["evidence"] = "Include the contradicting evidence recorded for this allegation"
        if not f.contrary_evidence.strip():
            missing["contrary_evidence"] = "Address contrary evidence, or state that none was found"
        if not f.limitations.strip():
            missing["limitations"] = "State the limitations, or state that there are none"
    if missing:
        raise invalid("The finding is not complete", **missing)
