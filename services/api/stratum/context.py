"""Request principal and client/matter scope (ADR-0003)."""

from __future__ import annotations

import hashlib
import hmac
import re
import uuid
from datetime import timedelta
from typing import Annotated, Any, TypeVar

from fastapi import Depends, Request
from sqlalchemy import Select, delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from . import audit
from . import models as m
from .config import get_settings
from .crypto import decrypt_bytes, encrypt_bytes
from .db import get_db, new_session
from .errors import ApiError, conflict, invalid, not_found

T = TypeVar("T")
COOKIE = "stratum_session"
SAFE = {"GET", "HEAD", "OPTIONS"}
TABLES = {mapper.class_.__tablename__: mapper.class_ for mapper in m.Base.registry.mappers}


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Ctx:
    def __init__(self, db: Session, user: m.User, session: m.UserSession | None = None, request_id: str | None = None):
        self.db, self.user, self.session, self.request_id = db, user, session, request_id
        self.is_owner = user.role == "owner"
        grants = [] if self.is_owner else list(db.scalars(select(m.ClientAccess).where(m.ClientAccess.user_id == user.id)))
        self.clients = {g.client_id for g in grants if g.matter_id is None}
        self.matters = {g.matter_id for g in grants if g.matter_id is not None}
        self.matter_clients = {g.client_id for g in grants if g.matter_id is not None}

    # --- reading -----------------------------------------------------------------
    def scope(self, stmt: Select, model: Any) -> Select:
        if self.is_owner:
            return stmt
        if model is m.Client:
            return stmt.where(m.Client.id.in_(self.clients | self.matter_clients))
        if model is m.Matter:
            return stmt.where(or_(m.Matter.client_id.in_(self.clients), m.Matter.id.in_(self.matters)))
        if hasattr(model, "client_id"):
            allowed = model.client_id.in_(self.clients)
            if hasattr(model, "matter_id"):
                allowed = or_(allowed, model.matter_id.in_(self.matters))
            if model in (m.Template, m.TemplateVersion):  # General templates hold no client content.
                allowed = or_(allowed, model.client_id.is_(None))
            return stmt.where(allowed)
        return stmt

    def get(self, model: type[T], id_: Any, lock: bool = False) -> T:
        try:
            key = id_ if isinstance(id_, uuid.UUID) else uuid.UUID(str(id_))
        except ValueError as exc:
            raise not_found() from exc
        stmt = self.scope(select(model).where(model.id == key), model)  # type: ignore[attr-defined]
        if lock:
            stmt = stmt.with_for_update()
        row = self.db.scalar(stmt)
        if row is None:
            raise not_found()
        return row

    def all(self, model: type[T], *where: Any, order: Any = None, limit: int = 1000) -> list[T]:
        stmt = self.scope(select(model).where(*where), model).limit(limit)
        return list(self.db.scalars(stmt.order_by(order) if order is not None else stmt))

    def client(self, client_id: Any) -> m.Client:
        return self.get(m.Client, client_id)

    def full_client(self, client_id: Any) -> m.Client:
        """Access to the whole client, not only to one of its matters."""
        client = self.client(client_id)
        if not self.is_owner and client.id not in self.clients:
            raise not_found()
        return client

    # --- writing -----------------------------------------------------------------
    def require_write(self) -> None:
        if self.user.role == "readonly":
            raise ApiError(403, "forbidden", "Your account has read-only access")

    def require_owner(self) -> None:
        if not self.is_owner:
            raise ApiError(403, "forbidden", "Only the owner can do this")

    def check_refs(self, obj: Any) -> None:
        """Every referenced client-owned row must be visible and belong to the same client (and matter)."""
        matter_id = getattr(obj, "matter_id", None)
        if matter_id is not None:
            matter = self.get(m.Matter, matter_id)
            if getattr(obj, "client_id", None) is None:
                obj.client_id = matter.client_id
            if obj.client_id != matter.client_id:
                raise invalid("The matter belongs to a different client", matter_id="Different client")
        client_id = getattr(obj, "client_id", None)
        if client_id is not None:
            if matter_id is None:
                self.full_client(client_id)
        elif hasattr(obj, "client_id") and not type(obj).__table__.c.client_id.nullable or hasattr(obj, "client_id") and not self.is_owner:
            raise invalid("Choose a client", client_id="Required")

        for constraint in type(obj).__table__.foreign_key_constraints:
            target = TABLES.get(constraint.referred_table.name)
            columns = [c.name for c in constraint.columns if c.name not in ("client_id", "matter_id")]
            if target is None or target in (m.Client, m.User) or len(columns) != 1:
                continue
            value = getattr(obj, columns[0])
            if value is None:
                continue
            row = self.db.get(target, value)
            name = columns[0]
            if row is None:
                raise invalid("A linked record does not exist", **{name: "Not found"})
            if hasattr(row, "client_id"):
                self.get(target, value)
                if row.client_id != client_id and not (row.client_id is None and target in (m.Template, m.TemplateVersion)):
                    raise invalid("A linked record belongs to a different client", **{name: "Different client"})
            strict = any(c.name == "matter_id" for c in constraint.columns)
            if strict and getattr(row, "matter_id", None) != matter_id:
                raise invalid("A linked record belongs to a different matter", **{name: "Different matter"})
            if target is m.SourceVersion:
                self.check_source_for_matter(row, matter_id, name)

    def check_source_for_matter(self, version: m.SourceVersion, matter_id: Any, name: str = "source_version_id") -> None:
        source = self.db.get(m.Source, version.source_id)
        if source is None or source.access_scope != "matter" or matter_id is None or source.matter_id == matter_id:
            return
        linked = self.db.scalar(
            select(m.MatterSource.id).where(m.MatterSource.source_id == source.id, m.MatterSource.matter_id == matter_id)
        )
        if not linked:
            raise invalid("That source is restricted to another matter", **{name: "Restricted source"})

    def audit(self, event: str, target: Any = None, **kw: Any) -> None:
        audit.record(self.db, event, actor_id=self.user.id, target=target, request_id=self.request_id, **kw)


def load_session(db: Session, request: Request) -> m.UserSession:
    header = request.headers.get("authorization", "")
    bearer = header[7:] if header.lower().startswith("bearer ") else None
    token = bearer or request.cookies.get(COOKIE)
    if not token:
        raise ApiError(401, "unauthenticated", "Sign in to continue")
    session = db.scalar(select(m.UserSession).where(m.UserSession.token_hash == token_hash(token)))
    s, at = get_settings(), m.now()
    if session is None or session.revoked_at or session.expires_at <= at or session.kind != ("desktop" if bearer else "web"):
        raise ApiError(401, "unauthenticated", "Your session has ended. Sign in again")
    if session.kind == "web":
        if session.last_seen_at + timedelta(minutes=s.session_idle_minutes) <= at:
            raise ApiError(401, "unauthenticated", "Your session timed out. Sign in again")
        if request.method not in SAFE and not hmac.compare_digest(
            request.headers.get("x-csrf-token", ""), session.csrf_token or "-"
        ):
            raise ApiError(403, "csrf", "Security check failed. Reload the page and try again")
    if at - session.last_seen_at > timedelta(seconds=60):
        session.last_seen_at = at
        db.commit()
    return session


# "function": the connection goes back before the reply is sent, so a slow download or stream does not keep it.
Db = Annotated[Session, Depends(get_db, scope="function")]


def session_ctx(request: Request, db: Db) -> Ctx:
    """Signed in, but possibly before MFA. Used only by authentication routes."""
    session = load_session(db, request)
    user = db.get(m.User, session.user_id)
    if user is None or not user.is_active:
        raise ApiError(401, "unauthenticated", "This account is disabled")
    return Ctx(db, user, session, request.state.request_id)


SessionCtx = Annotated[Ctx, Depends(session_ctx)]


def full_ctx(request: Request, ctx: SessionCtx) -> Ctx:
    if get_settings().require_mfa and not ctx.session.mfa_verified_at:  # type: ignore[union-attr]
        raise ApiError(403, "mfa_enrolment_required", "Set up two-step verification to continue")
    if request.method not in SAFE:
        ctx.require_write()
        _idempotent(request, ctx)
    return ctx


KEY = re.compile(r"[\w-]{8,100}")


class Replay(Exception):
    """This request was already handled: send the stored reply."""

    def __init__(self, status: int, body: bytes):
        self.status, self.body = status, body


def _idempotent(request: Request, ctx: Ctx) -> None:
    key = request.headers.get("idempotency-key")
    if not key or request.method != "POST" or getattr(request.state, "idempotency", None):
        return
    if not KEY.fullmatch(key):
        raise invalid("Send an Idempotency-Key of 8 to 100 letters, digits or hyphens", **{"Idempotency-Key": "Invalid"})
    body = getattr(request, "_body", b"")
    digest = hashlib.sha256(f"{request.url.path}?{request.url.query}\n".encode() + body).hexdigest()
    I = m.IdempotencyKey  # noqa: E741
    # Committed before the work starts, so two copies of the request cannot both run.
    claimed = ctx.db.scalar(insert(I).values(user_id=ctx.user.id, key=key, request_hash=digest, created_at=m.now()).on_conflict_do_nothing().returning(I.key))
    ctx.db.commit()
    if claimed is None:
        row = ctx.db.get(I, (ctx.user.id, key), populate_existing=True)
        if row is None:
            raise conflict("idempotency_retry", "Send this request again")
        if row.request_hash != digest:
            raise conflict("idempotency_reused", "That Idempotency-Key was used for a different request")
        if row.status is None or row.reply is None:
            raise conflict("idempotency_in_progress", "This request is still being handled")
        raise Replay(row.status, decrypt_bytes(row.reply))
    request.state.idempotency = (ctx.user.id, key)


def finish_idempotent(owner: tuple[uuid.UUID, str], status: int, body: bytes) -> None:
    """Keep a successful reply. A failed request changed nothing, so its key becomes free again."""
    I = m.IdempotencyKey  # noqa: E741
    where = (I.user_id == owner[0], I.key == owner[1])
    with new_session() as db:
        db.execute(update(I).where(*where).values(status=status, reply=encrypt_bytes(body)) if status < 400 else delete(I).where(*where))
        db.commit()


Context = Annotated[Ctx, Depends(full_ctx)]


def owner_ctx(ctx: Context) -> Ctx:
    ctx.require_owner()
    return ctx


Owner = Annotated[Ctx, Depends(owner_ctx)]
