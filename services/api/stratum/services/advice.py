from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from .. import models as m
from ..ai.redaction import Redactor, known_names, residual
from ..context import Ctx
from ..errors import conflict, invalid
from .evidence import check_quote, quote_present


def check_citations(ctx: Ctx, a: m.Advice, citations: list[Any]) -> list[dict[str, Any]]:
    """Each citation must point at a stored version, and any quotation must be in it."""
    out: list[dict[str, Any]] = []
    for n, c in enumerate(citations):
        name = f"citations.{n}"
        if not isinstance(c, dict):
            raise invalid("A citation is not valid", **{name: "Invalid"})
        quote = str(c.get("quote") or "").strip()[:2000]
        if c.get("legal_version_id"):
            try:
                version = ctx.db.get(m.LegalVersion, uuid.UUID(str(c["legal_version_id"])))
            except ValueError:
                version = None
            source = ctx.db.get(m.LegalSource, version.legal_source_id) if version else None
            if version is None or source is None:
                raise invalid("A cited legal source does not exist", **{name: "Not found"})
            if quote and not quote_present(quote, version.text):
                raise invalid("A quotation is not in the cited legal text", **{name: "Quotation not found"})
            out.append({"legal_source_id": str(source.id), "legal_version_id": str(version.id), "title": source.title, "section": str(c.get("section") or "")[:300], "quote": quote, "url": source.url})
        elif c.get("source_version_id"):
            v = ctx.get(m.SourceVersion, c["source_version_id"])
            if v.client_id != a.client_id:
                raise invalid("A cited source belongs to a different client", **{name: "Different client"})
            ctx.check_source_for_matter(v, a.matter_id, name)
            locator = check_quote(ctx, v.id, quote) if quote else {}
            if locator is None:
                raise invalid("A quotation is not in the cited source", **{name: "Quotation not found"})
            source_row = ctx.db.get(m.Source, v.source_id)
            out.append({"source_version_id": str(v.id), "title": source_row.title if source_row else v.filename, "quote": quote, "locator": locator})
        else:
            raise invalid("Every citation needs a stored source", **{name: "No source"})
    return out


def before_update(ctx: Ctx, a: m.Advice, changes: dict[str, Any]) -> None:
    if a.status == "closed":
        raise conflict("advice_closed", "This advice is closed. Reopen it before editing")
    if "citations" in changes:
        changes["citations"] = check_citations(ctx, a, changes["citations"] or [])
    if set(changes) - {"follow_up_at"}:
        if a.status in ("approved", "delivered", "follow_up"):
            ctx.audit("advice.reopened", a, details={"from": a.status})
            changes.update(status="draft", approved_at=None, approved_by=None)
        elif changes.get("draft"):
            changes["status"] = "draft"
        elif a.status == "question" and changes.get("research"):
            changes["status"] = "research"


def approve(ctx: Ctx, a: m.Advice, acknowledge_unsupported: bool) -> None:
    ctx.require_owner()
    if a.status != "draft":
        raise conflict("not_draft", "Only draft advice can be approved")
    if not a.draft.strip():
        raise invalid("Write the advice first", draft="Required")
    if not a.citations and not acknowledge_unsupported:
        raise conflict("unsupported", "This advice cites no source. Add citations, or confirm that you are approving it as unsupported")
    a.approved_text, a.status, a.approved_at, a.approved_by, a.needs_review = a.draft, "approved", m.now(), ctx.user.id, False


def all_names(ctx: Ctx) -> list[tuple[str, str]]:
    names: list[tuple[str, str]] = []
    for client_id in ctx.db.scalars(select(m.Client.id)):
        names += known_names(ctx.db, client_id)
    return names


def anonymisation_flags(ctx: Ctx, text: str) -> list[str]:
    """Names and identifiers still present, checked against every client's known names."""
    redactor = Redactor(all_names(ctx))
    redactor(text)
    return sorted({v for v in redactor.map.values()} | set(residual(text)))[:100]


def decide_precedent(ctx: Ctx, a: m.Advice, approve_it: bool) -> None:
    ctx.require_owner()
    if a.precedent_status != "proposed":
        raise conflict("not_proposed", "No anonymised version is waiting for approval")
    if approve_it:
        redactor = Redactor(all_names(ctx))
        redactor(a.precedent_text or "")
        if redactor.map:
            raise invalid("The text still contains identifying details", precedent_text=", ".join(sorted(set(redactor.map.values()))[:10]))
    a.precedent_status = "approved" if approve_it else "none"
