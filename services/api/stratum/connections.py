"""Connection details entered in the app. Secrets are encrypted with the master key, and values here win over the server's files."""

from __future__ import annotations

import base64
import ipaddress
import re
import socket
from datetime import date
from typing import Any, Literal, NamedTuple
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from .config import get_settings
from .crypto import decrypt_json, encrypt_json
from .db import outside
from .errors import ApiError, invalid

TAILNET = ipaddress.ip_network("100.64.0.0/10")
AI_KEYS = {"anthropic": ("Anthropic", "https://api.anthropic.com/v1/models"), "openai": ("OpenAI", "https://api.openai.com/v1/models")}


class Client(NamedTuple):
    client_id: str | None
    secret: SecretStr | None
    source: Literal["app", "server"] | None
    saved_at: str | None = None
    tenant: str | None = None
    secret_expires_on: str | None = None


def _stored(name: str) -> dict[str, Any]:
    from .db import read_session

    with read_session() as db:
        return dict(db.scalar(select(m.Setting.value).where(m.Setting.key == f"connection:{name}")) or {})


def _open(value: dict[str, Any]) -> SecretStr:
    return SecretStr(decrypt_json(base64.b64decode(value["sealed"]))["secret"])


def _save(db: Session, name: str, secret: str | None, **plain: str | None) -> None:
    row = db.get(m.Setting, f"connection:{name}", with_for_update=True)
    sealed = base64.b64encode(encrypt_json({"secret": secret})).decode() if secret else (row.value.get("sealed") if row else None)
    value = {**plain, "saved_at": m.now().isoformat(), **({"sealed": sealed} if sealed else {})}
    if row:
        row.value = value
    else:
        db.add(m.Setting(key=f"connection:{name}", value=value))
    db.flush()


def _forget(db: Session, name: str) -> None:
    if row := db.get(m.Setting, f"connection:{name}"):
        db.delete(row)
        db.flush()


# --- Google, Dropbox and Microsoft applications ------------------------------------------------------------------
# A personal Microsoft account cannot use the application and tenant that read Teams transcripts, so calendars have their own.
# Accounts remember it in ``application``; empty means the provider's usual one.
PERSONAL_CALENDAR = "microsoft_calendar"


def _from_server(provider: str) -> Client:
    if provider == PERSONAL_CALENDAR:
        return Client(None, None, None, None, "consumers")
    s = get_settings()
    client_id, secret = getattr(s, f"{provider}_client_id") or None, getattr(s, f"{provider}_client_secret")
    return Client(client_id, secret, "server" if client_id and secret else None, None, s.microsoft_tenant if provider == "microsoft" else None)


def oauth_client(provider: str) -> Client:
    if value := _stored(provider):
        return Client(value["client_id"], _open(value), "app", value["saved_at"], value.get("tenant"), value.get("secret_expires_on"))
    return _from_server(provider)


def _signed_in_with_another(db: Session, provider: str) -> None:
    """A provider's tokens belong to one application, so accounts connected through another one stop working."""
    A = m.IntegrationAccount
    used = A.application == provider if provider == PERSONAL_CALENDAR else (A.provider == provider) & A.application.is_(None)
    rows = db.scalars(select(A).where(used, A.status != "disconnected"))
    for row in rows:
        row.status, row.last_error = "expired", "The application behind this connection has changed. Connect again"


def save_oauth_client(db: Session, provider: str, client_id: str, secret: str | None, tenant: str | None, secret_expires_on: str | None = None) -> None:
    before = oauth_client(provider)
    if not secret and not (before.source == "app" and before.client_id == client_id):
        raise invalid("Enter the client secret", client_secret="Paste the secret that belongs to this client ID")  # noqa: S106
    if provider == "microsoft":
        tenant = tenant or "organizations"
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]|\.(?!\.)){0,98}[A-Za-z0-9]", tenant):
            raise invalid("Check the tenant", tenant="Enter a tenant ID or a domain, such as example.com")
    else:
        tenant = "consumers" if provider == PERSONAL_CALENDAR else None
    _save(db, provider, secret, client_id=client_id, tenant=tenant, secret_expires_on=secret_expires_on)
    if before.client_id != client_id or before.tenant != tenant:
        _signed_in_with_another(db, provider)


def forget_oauth_client(db: Session, provider: str) -> None:
    before, after = oauth_client(provider), _from_server(provider)
    _forget(db, provider)
    if before.client_id != after.client_id:
        _signed_in_with_another(db, provider)


def secrets_ending(db: Session) -> list[tuple[str, date]]:
    """Connections whose client secret has a known last day."""
    rows = db.scalars(select(m.Setting).where(m.Setting.key.like("connection:%"), m.Setting.value["secret_expires_on"].astext.is_not(None)))
    return [(row.key.removeprefix("connection:"), date.fromisoformat(row.value["secret_expires_on"])) for row in rows]


# --- AI keys -----------------------------------------------------------------------------------------------------
def ai_key(provider: str) -> tuple[SecretStr | None, Literal["app", "server"] | None]:
    if value := _stored(provider):
        return _open(value), "app"
    s = get_settings()
    key = {"anthropic": s.anthropic_api_key, "openai": s.openai_api_key}.get(provider)
    return key, "server" if key else None


def save_ai_key(db: Session, provider: str, key: str) -> None:
    """Ask the provider for its list of models, which costs nothing and sends no text, then save."""
    from .integrations.base import http

    name, url = AI_KEYS[provider]
    if not re.fullmatch(r"[\x21-\x7e]+", key):
        raise invalid("Check the API key", key="The key has a space or an unusual character in it")
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01"} if provider == "anthropic" else {"Authorization": f"Bearer {key}"}
    outside()
    try:
        with http(20) as c:
            code = c.get(url, headers=headers).status_code
    except httpx.HTTPError as exc:
        raise ApiError(503, "provider_unreachable", f"{name} could not be reached to check the key, so it was not saved. Try again") from exc
    if code == 401:
        raise invalid(f"{name} rejected this key", key=f"{name} rejected this key. Copy it again, or make a new one")
    if code not in (200, 403):  # 403: a valid key that is limited to some requests may not list models.
        raise ApiError(503, "provider_unreachable", f"{name} could not check the key ({code}), so it was not saved. Try again")
    _save(db, provider, key)


def forget_ai_key(db: Session, provider: str) -> None:
    _forget(db, provider)


# --- Ollama ------------------------------------------------------------------------------------------------------
def own_network(host: str) -> bool:
    """Client text goes to this address without approval, so it must be this server, your network or your tailnet."""
    try:
        found = {ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError, ValueError):
        return False
    return bool(found) and all(
        (ip.is_private or ip.is_loopback or (ip.version == 4 and ip in TAILNET)) and not (ip.is_link_local or ip.is_unspecified or ip.is_multicast) for ip in found
    )


def ollama_url() -> tuple[str, Literal["app", "server"]]:
    if value := _stored("ollama"):
        return value["url"], "app"
    return get_settings().ollama_url, "server"


def save_ollama_url(db: Session, url: str | None) -> None:
    if not url:
        return _forget(db, "ollama")
    url = url.strip().rstrip("/")
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname, parts.port
    except ValueError:
        host = None
        parts = urlsplit("")
    if not host or parts.scheme not in ("http", "https") or parts.username or parts.password or parts.path or parts.query or parts.fragment:
        raise invalid("Check the address", url="Enter an address such as http://192.168.1.20:11434")
    if not own_network(host):
        raise invalid("Check the address", url="This is not on your own network or tailnet, or its name was not found. Client text may only go to your own computers")
    outside()
    try:
        with httpx.Client(timeout=5, trust_env=False) as c:
            reply = c.get(f"{url}/api/version")
            found = reply.is_success and "version" in reply.json()
    except (httpx.HTTPError, ValueError):
        found = False
    if not found:
        raise invalid("Ollama did not answer", url="Ollama did not answer at this address. Check that it is running and accepts connections from other computers")
    _save(db, "ollama", None, url=url)
