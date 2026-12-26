import uuid
from datetime import timedelta

import pytest
from stratum import approvals
from stratum import models as m
from stratum.errors import ApiError


@pytest.fixture
def ctx(owner, db):
    from stratum.context import Ctx

    return Ctx(db, db.get(m.User, owner.user.id), db.query(m.UserSession).first())


def ask(ctx, world, payload=None):
    row = approvals.request(ctx, "gmail.send", "x", payload or {"a": 1}, {}, uuid.UUID(world.a["id"]))
    ctx.db.commit()
    return row


def use(db, row, payload=None, target="x"):
    approvals.consume(db, row.id, "gmail.send", target, payload or {"a": 1})


def test_exact_payload_target_single_use_and_expiry(ctx, owner, world, db):
    row = ask(ctx, world)
    with pytest.raises(ApiError):
        use(db, row)
    db.rollback()
    owner.post(f"/approvals/{row.id}/decide", {"approve": True, "payload_hash": row.payload_hash})
    for bad in ({"payload": {"a": 2}}, {"target": "y"}):
        with pytest.raises(ApiError):
            use(db, row, **bad)
        db.rollback()
    use(db, row)
    db.commit()
    with pytest.raises(ApiError):
        use(db, row)
    db.rollback()
    late = ask(ctx, world, {"b": 1})
    owner.post(f"/approvals/{late.id}/decide", {"approve": True, "payload_hash": late.payload_hash})
    db.refresh(late)
    late.expires_at = m.now() - timedelta(seconds=1)
    db.commit()
    with pytest.raises(ApiError):
        use(db, late, {"b": 1})


def test_rejection_is_final_and_members_cannot_decide(ctx, owner, world, db, http):
    from conftest import sign_in

    row = ask(ctx, world)
    member = sign_in(db, http, "member")
    member.post(f"/approvals/{row.id}/decide", {"approve": True, "payload_hash": row.payload_hash}, expect=403)
    owner.post(f"/approvals/{row.id}/decide", {"approve": False, "payload_hash": row.payload_hash})
    owner.post(f"/approvals/{row.id}/decide", {"approve": True, "payload_hash": row.payload_hash}, expect=409)
