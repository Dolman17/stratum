"""Client-scoped hybrid search. Scope filters are part of the SQL, before any ranking."""

from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Select, func, or_, select

from .. import models as m
from ..config import get_settings
from ..context import Ctx
from .ingestion import usable_statuses

RRF = 60


@dataclass
class Hit:
    chunk: m.SourceChunk
    version: m.SourceVersion
    source: m.Source
    score: float = 0.0
    matched: list[str] = field(default_factory=list)


def scoped(ctx: Ctx, stmt: Select, client_id: uuid.UUID, matter_id: uuid.UUID | None, all_versions: bool = False) -> Select:
    """Restrict a SourceChunk ⋈ SourceVersion ⋈ Source statement to what this search may see."""
    S, V, C = m.Source, m.SourceVersion, m.SourceChunk
    if matter_id:
        ctx.get(m.Matter, matter_id)
        in_matter = or_(S.matter_id == matter_id, S.id.in_(select(m.MatterSource.source_id).where(m.MatterSource.matter_id == matter_id)))
        allowed = in_matter
        if ctx.is_owner or client_id in ctx.clients:
            allowed = or_(in_matter, (S.kind == "policy") & (S.access_scope == "client"))
        left_out = select(m.CaseDocument.source_id).where(m.CaseDocument.matter_id == matter_id, m.CaseDocument.excluded, m.CaseDocument.source_id.is_not(None))
        stmt = stmt.where(S.id.not_in(left_out))
    else:
        ctx.full_client(client_id)
        allowed = S.access_scope == "client"
    stmt = stmt.where(
        C.client_id == client_id, V.client_id == client_id, S.client_id == client_id, allowed,
        V.scan_status.in_(usable_statuses()), S.state.in_(("active", "missing", "deleted_at_origin")), S.archived_at.is_(None),
    )  # fmt: skip
    if not all_versions:
        newest = select(func.max(m.SourceVersion.number)).where(m.SourceVersion.source_id == S.id).correlate(S).scalar_subquery()
        stmt = stmt.where(V.number == newest)
    return stmt


def base() -> Select:
    return select(m.SourceChunk, m.SourceVersion, m.Source).join(m.SourceVersion, m.SourceVersion.id == m.SourceChunk.source_version_id).join(m.Source, m.Source.id == m.SourceVersion.source_id)


def terms(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9']+", text.lower()) if len(t) > 2]


def _rerank(query: str, hits: list[Hit]) -> None:
    """Prefer chunks that cover more of the question's words, and exact phrases."""
    wanted = set(terms(query))
    phrase = " ".join(query.lower().split())
    for h in hits:
        body = " ".join(h.chunk.text.lower().split())
        present = set(terms(body))
        coverage = len(wanted & present) / len(wanted) if wanted else 0
        h.score += 0.02 * coverage + (0.02 if len(phrase) > 6 and phrase in body else 0)


def query_vector(query: str) -> list[float] | None:
    from ..ai import ollama

    model = get_settings().embedding_model
    try:
        if ollama.available() and ollama.has_model(model):
            return ollama.embed(model, [query])[0]
    except Exception:  # Search falls back to keywords, and the reply says so.
        return None
    return None


def search(
    ctx: Ctx, client_id: uuid.UUID, query: str, matter_id: uuid.UUID | None = None, limit: int = 20, kinds: list[str] | None = None,
    any_term: bool = False,
) -> tuple[list[Hit], str]:  # fmt: skip
    found: dict[uuid.UUID, Hit] = {}
    stmt = scoped(ctx, base(), client_id, matter_id)
    if kinds:
        stmt = stmt.where(m.Source.kind.in_(kinds))
    words = terms(query)
    ts = func.to_tsquery("english", " | ".join(re.sub(r"[^a-z0-9]", "", w) for w in words if re.sub(r"[^a-z0-9]", "", w)) or "''") if any_term else func.websearch_to_tsquery("english", query)
    ranked = stmt.where(m.SourceChunk.tsv.op("@@")(ts)).order_by(func.ts_rank_cd(m.SourceChunk.tsv, ts).desc(), m.SourceChunk.id).limit(limit * 3)
    for rank, (c, v, s) in enumerate(ctx.db.execute(ranked)):
        found[c.id] = Hit(c, v, s, 1 / (RRF + rank), ["keyword"])
    vector = query_vector(query)
    if vector is not None:
        near = (
            stmt.where(m.SourceChunk.embedding_model == get_settings().embedding_model)
            .order_by(m.SourceChunk.embedding.cosine_distance(vector))
            .limit(limit * 3)
        )
        for rank, (c, v, s) in enumerate(ctx.db.execute(near)):
            hit = found.setdefault(c.id, Hit(c, v, s))
            hit.score += 1 / (RRF + rank)
            hit.matched.append("meaning")
    hits = list(found.values())
    _rerank(query, hits)
    hits.sort(key=lambda h: (-h.score, str(h.chunk.id)))
    return hits[:limit], "hybrid" if vector is not None else "keyword"


def locator(chunk: m.SourceChunk) -> dict[str, Any]:
    out: dict[str, Any] = {"char_start": chunk.char_start, "char_end": chunk.char_end}
    if chunk.page is not None:
        out["page"] = chunk.page
    if chunk.start_ms is not None:
        out.update(start_ms=chunk.start_ms, end_ms=chunk.end_ms)
    return out


def tokens(text: str) -> int:
    """Conservative estimate: about 3.5 characters per token of English."""
    return math.ceil(len(text) / 3.5)
