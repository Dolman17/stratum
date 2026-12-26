"""Exact-payload, one-use approvals (ADR-0006)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import models as m
from .context import Ctx
from .crypto import canonical_hash
from .errors import conflict, invalid

LIFETIME = timedelta(hours=24)


def request(ctx: Ctx, action: str, target_id: Any, payload: dict[str, Any], summary: dict[str, Any], client_id: uuid.UUID | None) -> m.Approval:
    """Open an approval for ``payload``. Earlier open approvals of the same action and target are closed."""
    ctx.db.execute(
        update(m.Approval)
        .where(m.Approval.action == action, m.Approval.target_id == str(target_id), m.Approval.status.in_(("pending", "approved")))
        .values(status="expired", version=m.Approval.version + 1)
        .execution_options(synchronize_session="fetch")
    )
    row = m.Approval(
        action=action, target_id=str(target_id), payload_hash=canonical_hash(payload), summary=summary, client_id=client_id,
        requested_by=ctx.user.id, expires_at=m.now() + LIFETIME,
    )  # fmt: skip
    ctx.db.add(row)
    ctx.db.flush()
    ctx.audit("approval.requested", row, details={"action": action, "payload_hash": row.payload_hash})
    return row


def decide(ctx: Ctx, row: m.Approval, approve: bool, payload_hash: str) -> m.Approval:
    ctx.require_owner()
    if row.status != "pending":
        raise conflict("approval_closed", f"This approval is already {row.status}")
    if row.expires_at <= m.now():
        row.status = "expired"
        ctx.db.commit()
        raise conflict("approval_expired", "This approval has expired. Request it again")
    if payload_hash != row.payload_hash:
        raise conflict("payload_changed", "The content changed after this preview. Review it again")
    row.status = "approved" if approve else "rejected"
    row.approver_id, row.decided_at = ctx.user.id, m.now()
    ctx.audit(f"approval.{row.status}", row, details={"action": row.action, "payload_hash": row.payload_hash})
    return row


def consume(db: Session, approval_id: uuid.UUID | None, action: str, target_id: Any, payload: dict[str, Any]) -> m.Approval:
    """Use an approval for exactly this payload. Fails if it was changed, used, expired or meant for something else."""
    if approval_id is None:
        raise conflict("approval_required", "This action needs approval first")
    row = db.scalar(select(m.Approval).where(m.Approval.id == approval_id).with_for_update())
    if row is None or row.action != action or row.target_id != str(target_id):
        raise invalid("That approval is for a different action")
    if row.status != "approved":
        raise conflict("approval_required", f"This action needs approval (current state: {row.status})")
    if row.expires_at <= m.now():
        row.status = "expired"
        raise conflict("approval_expired", "The approval has expired. Request it again")
    if row.payload_hash != canonical_hash(payload):
        raise conflict("payload_changed", "The content changed after approval. Approve it again")
    row.status = "used"
    return row
