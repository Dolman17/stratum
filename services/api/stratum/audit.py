"""Append-only, hash-chained audit log. Details carry identifiers and counts, never client content."""

from __future__ import annotations

import uuid
from datetime import UTC
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .crypto import canonical_hash
from .models import AuditEvent, now

GENESIS = "0" * 64
_LOCK = 7201


def _digest(e: AuditEvent) -> str:
    return canonical_hash(
        [e.previous_hash, e.at.astimezone(UTC).isoformat(), str(e.actor_id), str(e.client_id), e.event, e.target_type, e.target_id, e.request_id, e.details]
    )


def record(
    db: Session,
    event: str,
    *,
    actor_id: uuid.UUID | None = None,
    client_id: uuid.UUID | None = None,
    target: Any = None,
    target_type: str | None = None,
    target_id: Any = None,
    request_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    if target is not None:
        target_type, target_id = target.__tablename__, getattr(target, "id", None)
        client_id = client_id or getattr(target, "client_id", None)
    # Serialise writers so the chain has a single order.
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK})
    previous = db.scalar(select(AuditEvent.hash).order_by(AuditEvent.seq.desc()).limit(1)) or GENESIS
    row = AuditEvent(
        at=now(), actor_id=actor_id, client_id=client_id, event=event, target_type=target_type,
        target_id=str(target_id) if target_id is not None else None, request_id=request_id, details=details or {},
        previous_hash=previous,
    )  # fmt: skip
    row.hash = _digest(row)
    db.add(row)
    db.flush()


def verify_chain(db: Session) -> dict[str, Any]:
    previous, count = GENESIS, 0
    for row in db.scalars(select(AuditEvent).order_by(AuditEvent.seq).execution_options(yield_per=500)):
        if row.previous_hash != previous or row.hash != _digest(row):
            return {"valid": False, "checked": count, "broken_at": row.seq}
        previous, count = row.hash, count + 1
    return {"valid": True, "checked": count, "broken_at": None}
