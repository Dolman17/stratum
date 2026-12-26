"""Suggest which client an email or event belongs to. Uncertain matches always wait for a person."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models as m

PUBLIC = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "hotmail.co.uk", "live.co.uk", "live.com", "yahoo.com", "yahoo.co.uk", "icloud.com", "btinternet.com", "aol.com"}


def own_addresses(db: Session) -> set[str]:
    return {a.lower() for a in db.scalars(select(m.IntegrationAccount.external_account))} | {u.lower() for u in db.scalars(select(m.User.email))}


def candidates(db: Session, addresses: list[str]) -> list[dict[str, Any]]:
    others = {a.lower() for a in addresses if "@" in a} - own_addresses(db)
    found: dict[uuid.UUID, dict[str, Any]] = {}
    if not others:
        return []
    rows = db.execute(
        select(m.Client.id, m.Client.name, m.Contact.email).join(m.Contact, m.Contact.client_id == m.Client.id)
        .where(func.lower(m.Contact.email).in_(others), m.Contact.archived_at.is_(None), m.Client.archived_at.is_(None))
    )  # fmt: skip
    for id_, name, email in rows:
        found[id_] = {"client_id": str(id_), "name": name, "basis": f"Contact {email}", "strength": "contact"}
    domains = {a.split("@")[1] for a in others} - PUBLIC
    for client in db.scalars(select(m.Client).where(m.Client.archived_at.is_(None))):
        hit = domains & set(client.email_domains)
        if hit and client.id not in found:
            found[client.id] = {"client_id": str(client.id), "name": client.name, "basis": f"Domain {sorted(hit)[0]}", "strength": "domain"}
    return sorted(found.values(), key=lambda c: (c["strength"] != "contact", c["name"]))


def decide(options: list[dict[str, Any]]) -> tuple[str, uuid.UUID | None]:
    """Only a single exact contact match files itself. Everything else needs confirmation."""
    if not options:
        return "unmatched", None
    if len(options) == 1:
        if options[0]["strength"] == "contact":
            return "confirmed", uuid.UUID(options[0]["client_id"])
        return "suggested", None
    return "ambiguous", None
