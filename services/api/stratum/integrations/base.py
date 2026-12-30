"""Shared provider plumbing: typed errors, OAuth with PKCE, encrypted tokens and refresh."""

from __future__ import annotations

import base64
import hashlib
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import connections
from .. import models as m
from ..config import get_settings
from ..context import token_hash
from ..crypto import decrypt_json, encrypt_bytes, encrypt_json
from ..db import outside
from ..errors import ApiError, conflict, invalid

_transport: httpx.BaseTransport | None = None


def use_fixture_transport(transport: httpx.BaseTransport | None) -> None:
    """Replay recorded provider replies. Refused outside automated tests."""
    global _transport
    if get_settings().environment != "test":
        raise RuntimeError("Fixture transports are for automated tests only")
    _transport = transport


def http(timeout: float = 60) -> httpx.Client:
    return httpx.Client(timeout=timeout, transport=_transport, follow_redirects=False)


class ProviderError(Exception):
    """Message is safe to show."""

    status = 502


class AuthExpired(ProviderError):
    pass


class Forbidden(ProviderError):
    status = 403


class NotFound(ProviderError):
    pass


class CursorExpired(ProviderError):
    pass


class Conflict(ProviderError):
    status = 409


class Changed(ProviderError):
    """The item is no longer as it was when the change was prepared."""

    status = 409


class Uncertain(ProviderError):
    """The request may have been carried out; check before trying again."""


class Temporary(ProviderError):
    def __init__(self, message: str, after: float | None = None):
        super().__init__(message)
        self.after = after


def check(reply: httpx.Response, name: str) -> httpx.Response:
    if reply.is_success:
        return reply
    code = reply.status_code
    if code == 401:
        raise AuthExpired(f"{name} needs to be connected again")
    if code == 403 and any(w in reply.text for w in ("rateLimitExceeded", "userRateLimitExceeded")):
        raise Temporary(f"{name} asked Stratum to slow down", 60)
    if code == 403:
        raise Forbidden(f"{name} refused access. The account may lack permission for this item")
    if code == 404:
        raise NotFound(f"{name} could not find this item")
    if code == 409:
        raise Conflict(f"{name} reported a conflict")
    if code == 410:
        raise CursorExpired(f"{name} asked for a fresh sync")
    if code == 412:
        raise Changed(f"{name} reports that this item has changed since. Nothing was written")
    if code == 429 or code >= 500:
        raw = reply.headers.get("retry-after", "")
        raise Temporary(f"{name} is temporarily unavailable ({code})", float(raw) if raw.isdigit() else None)
    raise ProviderError(f"{name} rejected the request ({code})")


@dataclass(frozen=True)
class OAuth:
    provider: str
    label: str
    authorise_url: str
    token_url: str
    scope_sets: dict[str, list[str]]
    extra: dict[str, str] = field(default_factory=dict)
    capabilities: dict[str, str] = field(default_factory=dict)
    application: str | None = None  # Set when it is not the provider's usual application.

    @property
    def key(self) -> str:
        """The name of this connection in Settings and in addresses."""
        return self.application or self.provider

    @property
    def credentials(self) -> tuple[str | None, SecretStr | None]:
        client = connections.oauth_client(self.key)
        return client.client_id, client.secret

    @property
    def configured(self) -> bool:
        return all(self.credentials)

    @property
    def redirect_uri(self) -> str:
        return f"{get_settings().public_url.rstrip('/')}/api/v1/integrations/callback"


FROM_APP = "app."


def start(db: Session, oauth: OAuth, scope_set: str, user_id: uuid.UUID, desktop: bool = False) -> str:
    client_id, secret = oauth.credentials
    if not client_id or not secret:
        raise conflict("not_configured", f"{oauth.label} needs a client ID and secret. Choose Set up in Settings, Connections")
    if scope_set not in oauth.scope_sets:
        raise invalid("Choose a listed permission set", scope_set="Unknown")
    # The prefix is covered by the stored hash. It says where to send the person afterwards.
    state, verifier = (FROM_APP if desktop else "") + secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    scopes = oauth.scope_sets[scope_set]
    db.add(m.OAuthState(state_hash=token_hash(state), provider=oauth.key, verifier=encrypt_bytes(verifier.encode()), scopes=scopes, user_id=user_id, expires_at=m.now() + timedelta(minutes=10)))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = {
        "client_id": client_id, "redirect_uri": oauth.redirect_uri, "response_type": "code", "scope": " ".join(scopes), "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256", **oauth.extra,
    }  # fmt: skip
    return f"{oauth.authorise_url}?{urlencode(query)}"


def _token_request(oauth: OAuth, data: dict[str, str]) -> dict[str, Any]:
    client_id, secret = oauth.credentials
    if not client_id or not secret:
        raise ProviderError(f"{oauth.label} is not set up. Choose Set up in Settings, Connections")
    outside()
    try:
        with http(30) as c:
            reply = c.post(oauth.token_url, data={"client_id": client_id, "client_secret": secret.get_secret_value(), **data})
    except httpx.HTTPError as exc:
        raise Temporary(f"{oauth.label} could not be reached") from exc
    if reply.status_code in (400, 401) and any(w in reply.text for w in ("invalid_client", "unauthorized_client")):
        raise ProviderError(f"{oauth.label} did not accept the client ID and secret. Check them with Set up")
    if reply.status_code in (400, 401):
        raise AuthExpired(f"{oauth.label} needs to be connected again")
    return check(reply, oauth.label).json()


def exchange(db: Session, oauth: OAuth, state_row: m.OAuthState, code: str, verifier: str) -> dict[str, Any]:
    return _token_request(oauth, {"grant_type": "authorization_code", "code": code, "redirect_uri": oauth.redirect_uri, "code_verifier": verifier})


def granted(tokens: dict[str, Any]) -> list[str]:
    """The permissions that were given. Microsoft writes some of them in full, as addresses, and some not."""
    given = tokens.get("scope") or ""
    out = {s.removeprefix("https://graph.microsoft.com/") for s in (given.split() if isinstance(given, str) else given)}
    if "Calendars.ReadWrite" in out:  # Includes reading, and Microsoft may then name only this one.
        out.add("Calendars.Read")
    return sorted(out)


def save_account(db: Session, oauth: OAuth, tokens: dict[str, Any], external_account: str) -> m.IntegrationAccount:
    row = db.scalar(select(m.IntegrationAccount).where(m.IntegrationAccount.provider == oauth.provider, m.IntegrationAccount.external_account == external_account))
    if row is None:
        row = m.IntegrationAccount(provider=oauth.provider, external_account=external_account)
        db.add(row)
    elif row.application != oauth.application and row.status != "disconnected":
        raise Conflict(f"{external_account} is already in use by another connection on this page. Disconnect it there before you connect it as {oauth.label}")
    row.application = oauth.application
    previous = decrypt_json(row.token) if row.token else {}
    refresh = tokens.get("refresh_token") or previous.get("refresh_token")
    row.token = encrypt_json({"access_token": tokens["access_token"], "refresh_token": refresh})
    row.token_expires_at = m.now() + timedelta(seconds=int(tokens.get("expires_in", 3600)))
    row.scopes = granted(tokens)
    row.status, row.last_error, row.archived_at = "connected", None, None
    row.capabilities = {name: scope in row.scopes for name, scope in oauth.capabilities.items()}
    db.flush()
    return row


def access_token(db: Session, oauth: OAuth, account: m.IntegrationAccount) -> str:
    if account.status == "disconnected" or not account.token:
        raise AuthExpired(f"{oauth.label} is not connected")
    tokens = decrypt_json(account.token)
    if account.token_expires_at and account.token_expires_at - m.now() > timedelta(seconds=90):
        return tokens["access_token"]
    if not tokens.get("refresh_token"):
        account.status = "expired"
        db.commit()
        raise AuthExpired(f"{oauth.label} needs to be connected again")
    try:
        fresh = _token_request(oauth, {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]})
    except AuthExpired:
        account.status, account.last_error = "expired", "The connection expired. Connect again"
        db.commit()
        raise
    account.token = encrypt_json({"access_token": fresh["access_token"], "refresh_token": fresh.get("refresh_token") or tokens["refresh_token"]})
    account.token_expires_at = m.now() + timedelta(seconds=int(fresh.get("expires_in", 3600)))
    db.commit()
    return fresh["access_token"]


class Api:
    """Authenticated requests for one account."""

    def __init__(self, db: Session, oauth: OAuth, account: m.IntegrationAccount):
        self.db, self.oauth, self.account = db, oauth, account
        self.read_only = False

    def request(self, method: str, url: str, *, mutating: bool = False, headers: dict[str, str] | None = None, timeout: float = 60, **kw: Any) -> httpx.Response:
        if self.read_only and (mutating or method != "GET"):
            raise RuntimeError("This connection may only read")
        token = access_token(self.db, self.oauth, self.account)
        outside()
        try:
            with http(timeout) as c:
                reply = c.request(method, url, headers={"Authorization": f"Bearer {token}", **(headers or {})}, **kw)
        except httpx.ConnectError as exc:
            raise Temporary(f"{self.oauth.label} could not be reached") from exc
        except httpx.HTTPError as exc:
            if mutating:
                raise Uncertain(f"{self.oauth.label} did not confirm the request") from exc
            raise Temporary(f"{self.oauth.label} did not answer in time") from exc
        if mutating and reply.status_code >= 500:
            raise Uncertain(f"{self.oauth.label} did not confirm the request ({reply.status_code})")
        return check(reply, self.oauth.label)

    def get(self, url: str, **params: Any) -> dict[str, Any]:
        # None, not an empty set: httpx takes an empty set to mean "remove the query", which breaks links to a next page.
        return self.request("GET", url, params={k: v for k, v in params.items() if v is not None} or None).json()

    def post(self, url: str, body: Any = None, mutating: bool = False) -> dict[str, Any]:
        return self.request("POST", url, json=body, mutating=mutating).json()


def require(account: m.IntegrationAccount, capability: str, label: str) -> None:
    if not account.capabilities.get(capability):
        raise ApiError(409, "permission_missing", f"The connected account has not granted permission: {label}")
