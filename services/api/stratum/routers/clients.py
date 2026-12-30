from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select

from .. import models as m
from ..context import Context, Ctx, Owner
from ..crud import IfMatch, Resource, check_version, read_schema
from ..errors import invalid
from ..services import reports

router = APIRouter()
ReportOut = read_schema(m.Report)
PolicyVersionOut = read_schema(m.ClientPolicyVersion, name="PolicyVersionDetail")


def _client(ctx: Ctx, x: m.Client, changes: dict[str, Any] | None = None) -> None:
    ctx.require_owner()
    values = changes if changes is not None else {k: getattr(x, k) for k in ("email_domains", "synthetic")}
    if values.get("email_domains"):
        domains = [d.lower().lstrip("@") for d in values["email_domains"]]
        if any("." not in d or " " in d for d in domains):
            raise invalid("Enter domains such as example.co.uk", email_domains="Not a domain")
        if changes is not None:
            changes["email_domains"] = domains
        else:
            x.email_domains = domains
    if values.get("synthetic") is False:
        from ..services.ops import governance_signed_off

        if not governance_signed_off(ctx.db):
            raise invalid(
                "Real client data is locked until governance sign-off is recorded in Settings", synthetic="Governance sign-off is missing"
            )


CLIENT = ["name", "status", "sector", "structure", "commercial_scope", "communication_preferences", "recurring_meetings", "jurisdiction", "email_domains", "notes", "synthetic"]
Resource(m.Client, "/clients", create=CLIENT, update=CLIENT, filters=["status"], search=["name", "sector"], order="name", descending=False,
         before_create=_client, before_update=_client).install(router)  # fmt: skip
Resource(m.Contact, "/contacts", create=["client_id", "name", "role_title", "email", "phone", "is_primary", "notes"],
         update=["name", "role_title", "email", "phone", "is_primary", "notes"], filters=["client_id"], search=["name", "email"],
         order="name", descending=False).install(router)  # fmt: skip
Resource(m.ClientRelationship, "/relationships", create=["client_id", "contact_id", "related_contact_id", "kind", "notes"],
         update=["kind", "notes"], filters=["client_id", "contact_id"]).install(router)  # fmt: skip


def _root(ctx: Ctx, x: m.ClientFolderRoot, changes: dict[str, Any] | None = None) -> None:
    path = (changes or {}).get("path", x.path)
    if not path.startswith("/") or path.rstrip("/") == "" or ".." in path.split("/"):
        raise invalid("Choose a folder below the Dropbox root", path="Must start with / and cannot be the whole account")
    clean = path.rstrip("/")
    for other in ctx.db.scalars(select(m.ClientFolderRoot).where(m.ClientFolderRoot.archived_at.is_(None), m.ClientFolderRoot.id != x.id)):
        a, b = clean.lower() + "/", other.path.lower() + "/"
        if other.client_id != x.client_id and (a.startswith(b) or b.startswith(a)):
            raise invalid("This folder overlaps another client's folder", path="Overlaps another client")
    L = m.FolderLink
    for link in ctx.db.scalars(select(L).where(L.state != "unlinked", L.client_id != x.client_id)):
        a, b = clean.lower() + "/", link.path.lower() + "/"
        if a.startswith(b) or b.startswith(a):
            raise invalid("This folder overlaps a folder that is linked for another client", path="Overlaps another client")
    if changes is None:
        x.path = clean
    elif "path" in changes:
        changes["path"] = clean


Resource(m.ClientFolderRoot, "/folder-roots", create=["client_id", "path", "writeback_allowed"], update=["path", "writeback_allowed"],
         filters=["client_id"], owner_only=True, before_create=_root, before_update=_root).install(router)  # fmt: skip


# --- Client policies --------------------------------------------------------------------------------------------
Resource(m.ClientPolicy, "/policies", create=["client_id", "title", "kind"], update=["title", "kind"], filters=["client_id"], search=["title"],
         order="title", descending=False).install(router)  # fmt: skip


def _policy_version(ctx: Ctx, x: m.ClientPolicyVersion) -> None:
    policy = ctx.get(m.ClientPolicy, x.policy_id)
    x.client_id = policy.client_id
    x.number = (ctx.db.scalar(select(func.max(m.ClientPolicyVersion.number)).where(m.ClientPolicyVersion.policy_id == policy.id)) or 0) + 1


Resource(m.ClientPolicyVersion, "/policy-versions", create=["policy_id", "source_version_id", "effective_from", "effective_to"],
         update=["effective_from", "effective_to"], filters=["client_id", "policy_id"], order="number", before_create=_policy_version,
         before_update=lambda c, x, ch: setattr(x, "approved_at", None) if ch else None).install(router)  # fmt: skip


@router.post("/policy-versions/{id}/approve", response_model=PolicyVersionOut, tags=["policy-versions"])
def approve_policy(id: uuid.UUID, ctx: Owner, if_match: IfMatch = None):
    row = ctx.get(m.ClientPolicyVersion, id, lock=True)
    check_version(row, if_match)
    row.approved_at, row.approved_by = m.now(), ctx.user.id
    ctx.audit("policy.approved", row)
    ctx.db.commit()
    return row


# --- Briefing and activity --------------------------------------------------------------------------------------
class PeriodIn(BaseModel):
    period_start: date
    period_end: date


@router.post("/clients/{id}/briefing", response_model=ReportOut, tags=["clients"])
def briefing(id: uuid.UUID, ctx: Context):
    client = ctx.full_client(id)
    row = reports.client_briefing(ctx.db, client, ctx.user.id)
    ctx.audit("client.briefing", client)
    ctx.db.commit()
    return row


@router.post("/clients/{id}/activity-report", response_model=ReportOut, tags=["clients"])
def activity(id: uuid.UUID, body: PeriodIn, ctx: Context):
    client = ctx.full_client(id)
    if body.period_end < body.period_start:
        raise invalid("The end date is before the start date", period_end="Before the start")
    row = reports.client_activity(ctx.db, client, body.period_start, body.period_end, ctx.user.id)
    ctx.audit("client.activity_report", client)
    ctx.db.commit()
    return row


@router.get("/clients/{id}/reports", response_model=list[ReportOut], tags=["clients"])
def client_reports(id: uuid.UUID, ctx: Context):
    ctx.full_client(id)
    return ctx.all(m.Report, m.Report.client_id == id, order=m.Report.created_at.desc(), limit=50)
