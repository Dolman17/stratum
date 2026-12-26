from __future__ import annotations

import hashlib
import logging
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import select, update

from .. import audit
from .. import models as m
from ..config import get_settings
from ..context import COOKIE, Context, Ctx, Db, Owner, SessionCtx, token_hash
from ..crypto import decrypt_bytes, encrypt_bytes
from ..errors import ApiError, conflict, invalid
from ..ratelimit import limit

log = logging.getLogger("stratum.auth")
router = APIRouter(prefix="/auth", tags=["auth"])
hasher = PasswordHasher()  # Argon2id defaults: 64 MiB, 3 passes, 4 lanes
_DUMMY = hasher.hash(secrets.token_hex(16))
MIN_PASSWORD = 12
Password = Annotated[str, Field(min_length=MIN_PASSWORD, max_length=200)]
ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"


class Me(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    role: str
    mfa_enabled: bool
    mfa_required: bool
    csrf_token: str | None
    preferences: dict[str, Any]
    expires_at: datetime


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)
    code: str | None = Field(None, max_length=20)


class CodeIn(BaseModel):
    code: str = Field(max_length=20)


class EnrolOut(BaseModel):
    secret: str
    otpauth_uri: str
    qr_svg: str


class RecoveryOut(BaseModel):
    recovery_codes: list[str]


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    kind: str
    device_name: str | None
    user_agent: str | None
    created_at: datetime
    last_seen_at: datetime
    current: bool = False


class PreferencesIn(BaseModel):
    theme: Literal["dark", "light"] | None = None
    panes: dict[str, float] | None = None
    working_hours: dict[str, str] | None = None
    hotkeys: dict[str, str] | None = None


class PasswordIn(BaseModel):
    current: str = Field(max_length=200)
    new: Password


class DeviceStart(BaseModel):
    device_name: str = Field(min_length=1, max_length=200)


class DeviceStarted(BaseModel):
    device_code: str
    user_code: str
    expires_in: int
    interval: int = 3


class DeviceDecision(BaseModel):
    user_code: str = Field(max_length=12)
    approve: bool


class DeviceToken(BaseModel):
    device_code: str = Field(max_length=100)


class RefreshIn(BaseModel):
    refresh_token: str = Field(max_length=100)


class Tokens(BaseModel):
    access_token: str
    refresh_token: str
    expires_in: int


class UserIn(BaseModel):
    email: EmailStr
    display_name: str = Field(min_length=1, max_length=200)
    password: Password
    role: Literal["member", "readonly"] = "member"


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    email: str
    display_name: str
    role: str
    is_active: bool
    mfa_enabled: bool


class GrantIn(BaseModel):
    client_id: uuid.UUID
    matter_id: uuid.UUID | None = None


class GrantOut(GrantIn):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID


def _me(ctx: Ctx) -> Me:
    s = ctx.session
    assert s is not None
    return Me(
        id=ctx.user.id, email=ctx.user.email, display_name=ctx.user.display_name, role=ctx.user.role,
        mfa_enabled=ctx.user.mfa_enabled, mfa_required=get_settings().require_mfa and not s.mfa_verified_at,
        csrf_token=s.csrf_token, preferences=ctx.user.preferences, expires_at=s.expires_at,
    )  # fmt: skip


def check_code(user: m.User, code: str) -> bool:
    """Accept a TOTP code once, or a single-use recovery code."""
    code = code.replace(" ", "").replace("-", "").upper()
    if user.mfa_secret and code.isdigit() and len(code) == 6:
        totp = pyotp.TOTP(decrypt_bytes(user.mfa_secret).decode())
        step = int(m.now().timestamp()) // 30
        for candidate in (step, step - 1, step + 1):
            if (user.mfa_last_step or 0) < candidate and secrets.compare_digest(totp.at(candidate * 30), code):
                user.mfa_last_step = candidate
                return True
        return False
    digest = hashlib.sha256(code.encode()).hexdigest()
    if digest in user.recovery_codes:
        user.recovery_codes = [c for c in user.recovery_codes if c != digest]
        return True
    return False


def _fail(db: Any, user: m.User | None, request: Request) -> ApiError:
    s = get_settings()
    if user:
        user.failed_logins += 1
        if user.failed_logins >= s.login_max_failures:
            user.locked_until, user.failed_logins = m.now() + timedelta(minutes=s.login_lock_minutes), 0
        audit.record(db, "auth.login_failed", actor_id=user.id, request_id=request.state.request_id)
        db.commit()
    return ApiError(401, "invalid_credentials", "The email, password or code is not correct")


@router.post("/login", response_model=Me)
def login(body: LoginIn, request: Request, response: Response, db: Db):
    limit(f"login:{request.client.host if request.client else '-'}", 20, 300)
    user = db.scalar(select(m.User).where(m.User.email == body.email.lower()).with_for_update())
    try:
        valid = hasher.verify(user.password_hash if user else _DUMMY, body.password) and user is not None
    except (VerifyMismatchError, InvalidHashError):
        valid = False
    if user and user.locked_until and user.locked_until > m.now():
        raise ApiError(429, "locked", "Too many failed attempts. Wait a few minutes and try again")
    if not valid or user is None or not user.is_active:
        raise _fail(db, user, request)
    if user.mfa_enabled:
        if not body.code:
            raise ApiError(401, "mfa_required", "Enter the code from your authenticator app")
        if not check_code(user, body.code):
            raise _fail(db, user, request)
    if hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hasher.hash(body.password)
    user.failed_logins, user.locked_until = 0, None
    s, token = get_settings(), secrets.token_urlsafe(32)
    session = m.UserSession(
        user_id=user.id, token_hash=token_hash(token), csrf_token=secrets.token_urlsafe(32),
        mfa_verified_at=m.now() if user.mfa_enabled else None, expires_at=m.now() + timedelta(hours=s.session_absolute_hours),
        user_agent=(request.headers.get("user-agent") or "")[:400],
    )  # fmt: skip
    db.add(session)
    db.flush()
    audit.record(db, "auth.login", actor_id=user.id, target=session, request_id=request.state.request_id)
    db.commit()
    response.set_cookie(COOKIE, token, httponly=True, secure=s.secure_cookies, samesite="strict", path="/api", max_age=s.session_absolute_hours * 3600)
    return _me(Ctx(db, user, session))


@router.post("/logout", status_code=204)
def logout(ctx: SessionCtx, response: Response):
    ctx.session.revoked_at = m.now()  # type: ignore[union-attr]
    ctx.audit("auth.logout", ctx.session)
    ctx.db.commit()
    response.delete_cookie(COOKIE, path="/api")


@router.get("/me", response_model=Me)
def me(ctx: SessionCtx):
    return _me(ctx)


@router.patch("/me/preferences", response_model=Me)
def preferences(body: PreferencesIn, ctx: SessionCtx):
    ctx.user.preferences = {**ctx.user.preferences, **body.model_dump(exclude_none=True)}
    ctx.db.commit()
    return _me(ctx)


@router.post("/mfa/enrol", response_model=EnrolOut)
def enrol(ctx: SessionCtx):
    import io

    import segno

    if ctx.user.mfa_enabled:
        raise conflict("mfa_enabled", "Two-step verification is already on")
    secret = pyotp.random_base32()
    ctx.user.mfa_secret = encrypt_bytes(secret.encode())
    ctx.db.commit()
    uri = pyotp.TOTP(secret).provisioning_uri(ctx.user.email, issuer_name="Stratum")
    out = io.BytesIO()
    segno.make(uri).save(out, kind="svg", scale=4, xmldecl=False, svgns=True, light="#ffffff")
    return EnrolOut(secret=secret, otpauth_uri=uri, qr_svg=out.getvalue().decode())


@router.post("/mfa/verify", response_model=RecoveryOut)
def verify(body: CodeIn, ctx: SessionCtx):
    limit(f"mfa:{ctx.user.id}", 10, 300)
    if ctx.user.mfa_enabled:
        raise conflict("mfa_enabled", "Two-step verification is already on")
    if not ctx.user.mfa_secret or not check_code(ctx.user, body.code):
        raise invalid("That code is not correct", code="Check the code and try again")
    codes = [secrets.token_hex(5).upper() for _ in range(10)]
    ctx.user.recovery_codes = [hashlib.sha256(c.encode()).hexdigest() for c in codes]
    ctx.user.mfa_enabled = True
    ctx.session.mfa_verified_at = m.now()  # type: ignore[union-attr]
    ctx.audit("auth.mfa_enabled", ctx.user)
    ctx.db.commit()
    return RecoveryOut(recovery_codes=codes)


@router.post("/password", status_code=204)
def change_password(body: PasswordIn, ctx: Context):
    limit(f"password:{ctx.user.id}", 5, 300)
    try:
        hasher.verify(ctx.user.password_hash, body.current)
    except VerifyMismatchError as exc:
        raise invalid("The current password is not correct", current="Not correct") from exc
    ctx.user.password_hash = hasher.hash(body.new)
    ctx.db.execute(
        update(m.UserSession)
        .where(m.UserSession.user_id == ctx.user.id, m.UserSession.id != (ctx.session.id if ctx.session else None), m.UserSession.revoked_at.is_(None))
        .values(revoked_at=m.now())
    )
    ctx.audit("auth.password_changed", ctx.user)
    ctx.db.commit()


@router.get("/sessions", response_model=list[SessionOut])
def sessions(ctx: Context):
    rows = ctx.db.scalars(
        select(m.UserSession)
        .where(m.UserSession.user_id == ctx.user.id, m.UserSession.revoked_at.is_(None))
        .where((m.UserSession.expires_at > m.now()) | (m.UserSession.refresh_expires_at > m.now()))
        .order_by(m.UserSession.last_seen_at.desc())
    )
    out = [SessionOut.model_validate(r) for r in rows]
    for item in out:
        item.current = item.id == ctx.session.id  # type: ignore[union-attr]
    return out


@router.delete("/sessions/{id}", status_code=204)
def revoke(id: uuid.UUID, ctx: Context):
    row = ctx.db.scalar(select(m.UserSession).where(m.UserSession.id == id, m.UserSession.user_id == ctx.user.id))
    if row is None:
        raise ApiError(404, "not_found", "That session does not exist")
    row.revoked_at = m.now()
    ctx.audit("auth.session_revoked", row)
    ctx.db.commit()


# --- Desktop sign-in: the device shows a code, the person approves it in the signed-in browser. ---------------
@router.post("/device/start", response_model=DeviceStarted)
def device_start(body: DeviceStart, request: Request, db: Db):
    limit(f"device:{request.client.host if request.client else '-'}", 10, 300)
    code = secrets.token_urlsafe(32)
    user_code = "".join(secrets.choice(ALPHABET) for _ in range(4)) + "-" + "".join(secrets.choice(ALPHABET) for _ in range(4))
    db.add(m.DeviceLogin(device_hash=token_hash(code), user_code=user_code, device_name=body.device_name, expires_at=m.now() + timedelta(minutes=10)))
    db.commit()
    return DeviceStarted(device_code=code, user_code=user_code, expires_in=600)


@router.post("/device/decide", status_code=204)
def device_decide(body: DeviceDecision, ctx: Context):
    limit(f"device-decide:{ctx.user.id}", 10, 300)
    row = ctx.db.scalar(select(m.DeviceLogin).where(m.DeviceLogin.user_code == body.user_code.strip().upper()).with_for_update())
    if row is None or row.status != "pending" or row.expires_at <= m.now():
        raise invalid("That device code is not valid or has expired", user_code="Not valid")
    row.status, row.user_id = ("approved" if body.approve else "denied"), ctx.user.id
    ctx.audit(f"auth.device_{row.status}", row, details={"device_name": row.device_name})
    ctx.db.commit()


def _desktop_tokens(session: m.UserSession) -> Tokens:
    s = get_settings()
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    session.token_hash, session.refresh_hash = token_hash(access), token_hash(refresh)
    session.expires_at = m.now() + timedelta(minutes=s.desktop_access_minutes)
    session.last_seen_at = m.now()
    return Tokens(access_token=access, refresh_token=refresh, expires_in=s.desktop_access_minutes * 60)


@router.post("/device/token", response_model=Tokens)
def device_token(body: DeviceToken, request: Request, db: Db):
    limit(f"device-token:{request.client.host if request.client else '-'}", 300, 600)
    row = db.scalar(select(m.DeviceLogin).where(m.DeviceLogin.device_hash == token_hash(body.device_code)).with_for_update())
    if row is None or row.expires_at <= m.now() or row.status in ("denied", "used"):
        raise ApiError(401, "device_denied", "Sign-in was declined or expired. Start again")
    if row.status == "pending":
        raise ApiError(409, "authorization_pending", "Waiting for approval in the browser")
    row.status = "used"
    session = m.UserSession(
        user_id=row.user_id, kind="desktop", device_name=row.device_name, mfa_verified_at=m.now(), token_hash="", expires_at=m.now(),
        refresh_expires_at=m.now() + timedelta(days=get_settings().desktop_refresh_days),
    )  # fmt: skip
    tokens = _desktop_tokens(session)
    db.add(session)
    db.flush()
    audit.record(db, "auth.desktop_login", actor_id=row.user_id, target=session, request_id=request.state.request_id)
    db.commit()
    return tokens


@router.post("/refresh", response_model=Tokens)
def refresh(body: RefreshIn, request: Request, db: Db):
    limit(f"refresh:{request.client.host if request.client else '-'}", 60, 300)
    session = db.scalar(select(m.UserSession).where(m.UserSession.refresh_hash == token_hash(body.refresh_token)).with_for_update())
    if session is None or session.revoked_at or not session.refresh_expires_at or session.refresh_expires_at <= m.now():
        raise ApiError(401, "unauthenticated", "Sign in again on this device")
    user = db.get(m.User, session.user_id)
    if user is None or not user.is_active:
        raise ApiError(401, "unauthenticated", "This account is disabled")
    tokens = _desktop_tokens(session)
    db.commit()
    return tokens


# --- People with limited access --------------------------------------------------------------------------------
@router.get("/users", response_model=list[UserOut])
def users(ctx: Owner):
    return ctx.db.scalars(select(m.User).order_by(m.User.created_at)).all()


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(body: UserIn, ctx: Owner):
    user = m.User(email=body.email.lower(), display_name=body.display_name, password_hash=hasher.hash(body.password), role=body.role)
    ctx.db.add(user)
    ctx.db.flush()
    ctx.audit("user.created", user, details={"role": user.role})
    ctx.db.commit()
    return user


@router.post("/users/{id}/active", response_model=UserOut)
def set_active(id: uuid.UUID, active: bool, ctx: Owner):
    user = ctx.get(m.User, id)
    if user.role == "owner":
        raise invalid("The owner account cannot be disabled here")
    user.is_active = active
    if not active:
        ctx.db.execute(update(m.UserSession).where(m.UserSession.user_id == id, m.UserSession.revoked_at.is_(None)).values(revoked_at=m.now()))
    ctx.audit("user.enabled" if active else "user.disabled", user)
    ctx.db.commit()
    return user


@router.get("/users/{id}/access", response_model=list[GrantOut])
def grants(id: uuid.UUID, ctx: Owner):
    return ctx.db.scalars(select(m.ClientAccess).where(m.ClientAccess.user_id == id)).all()


@router.post("/users/{id}/access", response_model=GrantOut, status_code=201)
def grant(id: uuid.UUID, body: GrantIn, ctx: Owner):
    ctx.get(m.User, id)
    row = m.ClientAccess(user_id=id, client_id=body.client_id, matter_id=body.matter_id)
    ctx.check_refs(row)
    ctx.db.add(row)
    ctx.db.flush()
    ctx.audit("access.granted", row, details={"user_id": str(id)})
    ctx.db.commit()
    return row


@router.delete("/users/{id}/access/{grant_id}", status_code=204)
def revoke_grant(id: uuid.UUID, grant_id: uuid.UUID, ctx: Owner):
    row = ctx.db.scalar(select(m.ClientAccess).where(m.ClientAccess.id == grant_id, m.ClientAccess.user_id == id))
    if row:
        ctx.audit("access.revoked", row, details={"user_id": str(id)})
        ctx.db.delete(row)
        ctx.db.commit()
