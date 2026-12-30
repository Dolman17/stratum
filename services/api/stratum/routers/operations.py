"""Integrations, approvals, jobs, audit, retention, backup and live events."""

from __future__ import annotations

import asyncio
import html
import json
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import date, datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Header, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select

from .. import approvals, audit, connections, health
from .. import models as m
from ..config import get_settings
from ..context import Context, Ctx, Db, Owner, load_session, token_hash
from ..crud import IfMatch, Page, Resource, byte_range, check_version, paginate, read_schema
from ..crypto import decrypt_bytes, encrypt_json
from ..db import new_session
from ..errors import ApiError, conflict, invalid, not_found, temporary
from ..integrations import base, calendar_sync, calendar_write, crm, dropbox, google, microsoft, sync
from ..jobs import enqueue, replay
from ..services import calendar_view, documents, erase, ops, schedule, sending, subject
from .intake import ApprovalOut, JobRef

router = APIRouter()
AccountOut = read_schema(m.IntegrationAccount)
CalendarOut = read_schema(m.Calendar)
RunOut = read_schema(m.SyncRun)
JobOut = read_schema(m.Job, exclude=("payload", "checkpoint", "idempotency_key"), name="JobDetail")
AuditOut = read_schema(m.AuditEvent)
BackupOut = read_schema(m.BackupRun)
PurgeOut = read_schema(m.PurgeRun)
IDENTITY = {"google": google.identity, "dropbox": dropbox.identity, "microsoft": microsoft.identity}


# --- Integrations -----------------------------------------------------------------------------------------------
class ProviderOut(BaseModel):
    provider: str
    label: str
    configured: bool
    source: Literal["app", "server"] | None
    client_id: str | None
    tenant: str | None
    saved_at: datetime | None
    secret_expires_on: date | None = None
    redirect_uri: str
    scope_sets: dict[str, list[str]]
    accounts: list[AccountOut]  # type: ignore[valid-type]


@router.get("/integrations", response_model=list[ProviderOut], tags=["integrations"])
def integrations(ctx: Owner):
    out = []
    writing = calendar_write.mode(ctx.db) != "off"
    for name in sync.CONNECTIONS:
        o = sync.oauth_for(name)
        rows = ctx.db.scalars(select(m.IntegrationAccount).where(m.IntegrationAccount.provider == o.provider, m.IntegrationAccount.application.is_not_distinct_from(o.application), m.IntegrationAccount.archived_at.is_(None))).all()
        client = connections.oauth_client(name)
        out.append({"provider": name, "label": o.label, "configured": client.source is not None, "source": client.source, "client_id": client.client_id, "tenant": client.tenant, "saved_at": client.saved_at, "secret_expires_on": client.secret_expires_on, "redirect_uri": o.redirect_uri, "scope_sets": {k: v for k, v in o.scope_sets.items() if k != "calendar_write" or writing}, "accounts": rows})
    return out


class SetupIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    client_id: str = Field(min_length=1, max_length=300, pattern=r"^[\x21-\x7e]+$")
    client_secret: str | None = Field(None, min_length=1, max_length=1000, description="Leave out to keep the saved one")
    tenant: str | None = Field(None, max_length=100, description="Microsoft Teams only")
    secret_expires_on: date | None = Field(None, description="The last day of the client secret, for a reminder. Leave out to keep the saved one")


def _known(provider: str) -> str:
    if provider not in sync.CONNECTIONS:
        raise invalid("Choose a listed provider", provider="Unknown")
    return provider


@router.put("/integrations/{provider}/setup", status_code=204, tags=["integrations"])
def save_setup(provider: str, body: SetupIn, ctx: Owner) -> None:
    """The secret is stored encrypted. It can be replaced or removed, but not read back."""
    before = connections.oauth_client(_known(provider)).secret_expires_on
    ends = before if "secret_expires_on" not in body.model_fields_set else str(body.secret_expires_on) if body.secret_expires_on else None
    connections.save_oauth_client(ctx.db, _known(provider), body.client_id, body.client_secret, body.tenant, ends)
    ctx.audit("integration.setup_saved", None, details={"provider": provider, "client_id": body.client_id, "secret_replaced": body.client_secret is not None})
    ctx.db.commit()


@router.delete("/integrations/{provider}/setup", status_code=204, tags=["integrations"])
def remove_setup(provider: str, ctx: Owner) -> None:
    connections.forget_oauth_client(ctx.db, _known(provider))
    ctx.audit("integration.setup_removed", None, details={"provider": provider})
    ctx.db.commit()


class ConnectIn(BaseModel):
    scope_set: str = "read"
    desktop: bool = Field(False, description="Started in the Windows app, so the browser that finishes it may not be signed in")


@router.post("/integrations/{provider}/connect", tags=["integrations"])
def connect(provider: str, body: ConnectIn, ctx: Owner) -> dict[str, str]:
    if body.scope_set == "calendar_write":
        calendar_write.require_on(ctx.db)
    url = base.start(ctx.db, sync.oauth_for(_known(provider)), body.scope_set, ctx.user.id, body.desktop)
    ctx.audit("integration.connect_started", None, details={"provider": provider, "scope_set": body.scope_set})
    ctx.db.commit()
    return {"url": url}


FINISHED = """<!doctype html><html lang="en-GB"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Stratum</title>
<h1>{text}</h1><p>Return to the Stratum app. You can close this page.</p></html>"""


@router.get("/integrations/callback", tags=["integrations"], response_class=RedirectResponse)
def callback(request: Request, db: Db, state: str = "", code: str = "", error: str = ""):
    """The provider returns here. SameSite=Strict cookies are not sent on this navigation, so the one-use state identifies the person."""

    def back(**query: str) -> Response:
        if state.startswith(base.FROM_APP):
            return HTMLResponse(FINISHED.format(text=html.escape(query["error"] if "error" in query else f"{sync.oauth_for(query['connected']).label} is connected.")))
        return RedirectResponse(f"/settings/integrations?{urlencode(query)}", 303)

    row = db.scalar(select(m.OAuthState).where(m.OAuthState.state_hash == token_hash(state)).with_for_update())
    if row is None or row.used_at or row.expires_at <= m.now():
        return back(error="This connection request has expired. Start again")
    row.used_at = m.now()
    user = db.get(m.User, row.user_id)
    provider, scopes_user = row.provider, row.user_id
    verifier = decrypt_bytes(row.verifier).decode()
    db.commit()
    if error or not code or user is None or not user.is_active:
        return back(error="The provider did not grant access")
    oauth = sync.oauth_for(provider)
    try:
        tokens = base.exchange(db, oauth, row, code, verifier)
        scopes = base.granted(tokens)
        probe = m.IntegrationAccount(provider=oauth.provider, application=oauth.application, external_account="", status="connected", capabilities={k: v in scopes for k, v in oauth.capabilities.items()})
        probe.token, probe.token_expires_at = encrypt_json({"access_token": tokens["access_token"], "refresh_token": None}), m.now() + timedelta(minutes=30)
        account = base.save_account(db, oauth, tokens, IDENTITY[oauth.provider](base.Api(db, oauth, probe)))
    except (base.ProviderError, KeyError) as exc:
        db.rollback()
        return back(error=str(exc) if isinstance(exc, base.ProviderError) else "The provider sent an unexpected reply")
    audit.record(db, "integration.connected", actor_id=scopes_user, target=account, request_id=request.state.request_id, details={"provider": provider, "scopes": account.scopes})
    sync.start(db, account)
    db.commit()
    return back(connected=provider)


class ConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    labels: list[str] = Field([], max_length=50)


@router.patch("/integrations/accounts/{id}", response_model=AccountOut, tags=["integrations"])
def configure(id: uuid.UUID, body: ConfigIn, ctx: Owner, if_match: IfMatch = None):
    row = ctx.get(m.IntegrationAccount, id, lock=True)
    check_version(row, if_match)
    row.config = {**row.config, "labels": body.labels}
    ctx.audit("integration.configured", row)
    ctx.db.commit()
    return row


@router.post("/integrations/accounts/{id}/sync", status_code=202, tags=["integrations"])
def sync_now(id: uuid.UUID, ctx: Owner) -> dict[str, int]:
    row = ctx.get(m.IntegrationAccount, id)
    if row.status in ("disconnected", "expired"):
        raise conflict("not_connected", "Connect this account again first")
    jobs = sync.start(ctx.db, row, priority="interactive")
    if not jobs:
        raise conflict("permission_missing", "This account has not granted the permission needed to synchronise")
    ctx.db.commit()
    return {"started": len(jobs)}


@router.post("/integrations/accounts/{id}/disconnect", response_model=AccountOut, tags=["integrations"])
def disconnect(id: uuid.UUID, ctx: Owner):
    """Forget the tokens. Imported records stay. Also remove Stratum in the provider's own security page."""
    row = ctx.get(m.IntegrationAccount, id, lock=True)
    row.token = row.token_expires_at = None
    row.status, row.capabilities = "disconnected", {}
    ctx.audit("integration.disconnected", row, details={"provider": row.provider})
    ctx.db.commit()
    return row


@router.get("/integrations/accounts/{id}/runs", response_model=list[RunOut], tags=["integrations"])
def runs(id: uuid.UUID, ctx: Owner):
    ctx.get(m.IntegrationAccount, id)
    return ctx.db.scalars(select(m.SyncRun).where(m.SyncRun.account_id == id).order_by(m.SyncRun.created_at.desc()).limit(50)).all()


@router.get("/calendars", response_model=list[CalendarOut], tags=["integrations"])
def calendars(ctx: Owner):
    """The calendars of every connected account, as last listed by its provider."""
    C, A = m.Calendar, m.IntegrationAccount
    return ctx.db.scalars(select(C).join(A, A.id == C.account_id).where(A.status != "disconnected", A.archived_at.is_(None)).order_by(A.created_at, C.is_primary.desc(), C.name)).all()


class CalendarIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_read: bool | None = None
    is_test: bool | None = Field(None, description="Holds only made-up events, so Stratum may write to it before governance sign-off")


@router.patch("/calendars/{id}", response_model=CalendarOut, tags=["integrations"])
def choose_calendar(id: uuid.UUID, body: CalendarIn, ctx: Owner, if_match: IfMatch = None):
    """Read this calendar's events or stop. Stopping hides the events already read and deletes nothing."""
    row = ctx.get(m.Calendar, id, lock=True)
    check_version(row, if_match)
    if body.is_read is None and body.is_test is None:
        raise invalid("Choose what to change", is_read="Required")
    if body.is_test and (row.is_primary or row.access != "owner"):
        raise conflict("cannot_be_test", "Only an extra calendar of your own can be a test calendar. Never your main one")
    if body.is_test is not None and body.is_test != row.is_test:
        row.is_test = body.is_test
        ctx.audit("calendar.test_on" if body.is_test else "calendar.test_off", row)
    if body.is_read is None:
        ctx.db.commit()
        return row
    if body.is_read and row.access == "free_busy":
        raise conflict("calendar_not_readable", "Only free and busy times are shared with you, so its events cannot be read")
    if body.is_read and not row.is_read:
        row.full_read_at = None
    row.is_read = body.is_read
    ctx.audit("calendar.read_on" if body.is_read else "calendar.read_off", row)
    account = ctx.db.get(m.IntegrationAccount, row.account_id)
    if body.is_read and account and account.status in ("connected", "error"):
        sync.start(ctx.db, account, "sync.calendar")
    ctx.db.commit()
    return row


@router.post("/calendar-changes", response_model=ApprovalOut, status_code=201, tags=["integrations"])
def request_change(body: calendar_write.ChangeIn, ctx: Owner):
    """Prepare one change to a calendar. Nothing is written until the returned approval is approved and carried out."""
    row = calendar_write.request(ctx, body)
    ctx.db.commit()
    return row


@router.get("/calendar-changes", response_model=list[calendar_write.ChangeOut], tags=["integrations"])
def unfinished_changes(ctx: Owner):
    """Approved changes that have not been confirmed, or that failed."""
    return calendar_write.unfinished(ctx.db)


@router.post("/calendar-changes/{id}/check", response_model=JobRef, status_code=202, tags=["integrations"])
def check_change(id: uuid.UUID, ctx: Owner):
    """Look in the calendar for a change that was not confirmed, and make it only if it is not there."""
    job = calendar_write.check_again(ctx, id)
    ctx.db.commit()
    return job


@router.post("/calendar-changes/{id}/dismiss", status_code=204, tags=["calendar"])
def dismiss_change(id: uuid.UUID, ctx: Owner) -> None:
    """Take a failed change off the list. Nothing in any calendar changes."""
    calendar_write.dismiss(ctx, id)
    ctx.db.commit()


class WritingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["off", "test"] = Field(description="Off: Stratum changes no calendar. Test: only calendars that are marked as test calendars")


@router.get("/calendar-writing", response_model=WritingIn, tags=["calendar"])
def writing(ctx: Owner):
    return {"mode": calendar_write.mode(ctx.db)}


@router.put("/calendar-writing", response_model=WritingIn, tags=["calendar"])
def set_writing(body: WritingIn, ctx: Owner):
    """Allow changes to test calendars, or stop all changes to calendars at once."""
    ops.put_setting(ctx.db, "calendar_writing", {"mode": body.mode})
    ctx.audit("calendar.writing", None, details={"mode": body.mode})
    ctx.db.commit()
    return body


def _sync(ctx: Ctx, id: uuid.UUID) -> m.CalendarSync:
    row = ctx.get(m.CalendarSync, id, lock=True)
    if row.archived_at:
        raise not_found()
    return row


@router.get("/calendar-writing/calendars", response_model=list[calendar_view.WritableCalendarOut], tags=["calendar"])
def writable_calendars(ctx: Owner):
    """Calendars in which an event can be made now. Empty while changing calendars is switched off."""
    return calendar_view.writable(ctx)


def _shown(ctx: Ctx, row: m.CalendarSync) -> calendar_sync.SyncOut:
    ctx.db.commit()
    return calendar_sync.shown(ctx.db, row)


@router.get("/calendar-syncs", response_model=list[calendar_sync.SyncOut], tags=["calendar"])
def calendar_syncs(ctx: Owner):
    return calendar_sync.listed(ctx.db)


@router.post("/calendar-syncs", response_model=calendar_sync.SyncOut, status_code=201, tags=["calendar"])
def add_calendar_sync(body: calendar_sync.SyncIn, ctx: Owner):
    """Prepare to keep two calendars in step. Nothing is copied until its rules are approved."""
    return _shown(ctx, calendar_sync.create(ctx, body))


@router.patch("/calendar-syncs/{id}", response_model=calendar_sync.SyncOut, tags=["calendar"])
def change_calendar_sync(id: uuid.UUID, body: calendar_sync.RulesIn, ctx: Owner, if_match: IfMatch = None):
    """Prepare other rules. Those in force stay until the new ones are approved."""
    row = _sync(ctx, id)
    check_version(row, if_match)
    calendar_sync.change(ctx, row, body.rules)
    return _shown(ctx, row)


@router.post("/calendar-syncs/{id}/trial", response_model=JobRef, status_code=202, tags=["calendar"])
def trial_calendar_sync(id: uuid.UUID, ctx: Owner):
    """Read both calendars and list what the prepared rules would do. Writes nothing to any calendar."""
    row = _sync(ctx, id)
    calendar_sync.check_calendars(ctx.db, row, calendar_sync.Rules.model_validate(row.rules), writing=False)
    job = calendar_sync.start(ctx.db, row, trial=True)
    ctx.db.commit()
    return job


@router.post("/calendar-syncs/{id}/approval", response_model=ApprovalOut, status_code=201, tags=["calendar"])
def approve_calendar_sync(id: uuid.UUID, ctx: Owner):
    """Ask for approval of the exact rules. Carrying out the approval starts the synchronisation."""
    row = calendar_sync.ask(ctx, _sync(ctx, id))
    ctx.db.commit()
    return row


@router.post("/calendar-syncs/{id}/pause", response_model=calendar_sync.SyncOut, tags=["calendar"])
def pause_calendar_sync(id: uuid.UUID, ctx: Owner):
    """Stop at once. Copies stay. Writes that have not begun are dropped."""
    row = _sync(ctx, id)
    calendar_sync.pause(ctx, row)
    return _shown(ctx, row)


@router.post("/calendar-syncs/{id}/run", response_model=JobRef, status_code=202, tags=["calendar"])
def run_calendar_sync(id: uuid.UUID, ctx: Owner):
    row = _sync(ctx, id)
    if row.state != "active":
        raise conflict("not_running", "This synchronisation is not running")
    job = calendar_sync.start(ctx.db, row)
    ctx.db.commit()
    return job


@router.get("/calendar-syncs/{id}/runs", response_model=list[calendar_sync.CalendarRunOut], tags=["calendar"])
def calendar_sync_runs(id: uuid.UUID, ctx: Owner):
    """Trial runs, and runs that changed something or failed. The newest is first."""
    return calendar_sync.runs(ctx.db, ctx.get(m.CalendarSync, id))


@router.post("/calendar-syncs/{id}/remove-copies", response_model=ApprovalOut, status_code=201, tags=["calendar"])
def remove_calendar_copies(id: uuid.UUID, ctx: Owner):
    """Ask for approval to delete an exact list of copies: those that wait for a decision, or else all that are still to come."""
    row = calendar_sync.ask_removal(ctx, _sync(ctx, id))
    ctx.db.commit()
    return row


@router.post("/calendar-syncs/{id}/keep-copies", response_model=calendar_sync.SyncOut, tags=["calendar"])
def keep_calendar_copies(id: uuid.UUID, ctx: Owner):
    """Leave the copies that would have been deleted at once."""
    row = _sync(ctx, id)
    calendar_sync.keep_copies(ctx, row)
    return _shown(ctx, row)


@router.post("/calendar-syncs/{id}/archive", status_code=204, tags=["calendar"])
def archive_calendar_sync(id: uuid.UUID, ctx: Owner) -> None:
    """Take a stopped synchronisation away. Its copies stay in the calendars."""
    calendar_sync.archive(ctx, _sync(ctx, id))
    ctx.db.commit()


@router.get("/calendar-conflicts", response_model=list[calendar_sync.ConflictOut], tags=["calendar"])
def calendar_conflicts(ctx: Owner):
    return calendar_sync.conflicts(ctx.db)


class SettleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    choice: Literal["restore", "keep", "check"]


@router.post("/calendar-conflicts/{id}/settle", status_code=204, tags=["calendar"])
def settle_calendar_conflict(id: uuid.UUID, body: SettleIn, ctx: Owner) -> None:
    calendar_sync.settle(ctx, id, body.choice)
    ctx.db.commit()


@router.get("/integrations/crm", tags=["integrations"])
def crm_capability(ctx: Owner) -> dict[str, Any]:
    return {"available": False, "detail": "No CRM is connected. Capsule, Zoho and CSV adapters can be added through the adapter interface.", "operations": [n for n in dir(crm.CrmAdapter) if not n.startswith("_")]}


# --- Approvals --------------------------------------------------------------------------------------------------
@router.get("/approvals", response_model=list[ApprovalOut], tags=["approvals"])
def list_approvals(ctx: Context, status: str = "pending"):
    if status not in m.Approval.status.type.enums:  # type: ignore[attr-defined]
        raise invalid("Choose a listed state", status="Unknown")
    where = [m.Approval.status == status] + ([m.Approval.expires_at > m.now()] if status in ("pending", "approved") else [])
    return ctx.all(m.Approval, *where, order=m.Approval.created_at.desc(), limit=200)


@router.get("/approvals/{id}", response_model=ApprovalOut, tags=["approvals"])
def read_approval(id: uuid.UUID, ctx: Context):
    return ctx.get(m.Approval, id)


class DecisionIn(BaseModel):
    approve: bool
    payload_hash: str = Field(min_length=64, max_length=64, description="The hash of the preview that you looked at")


@router.post("/approvals/{id}/decide", response_model=ApprovalOut, tags=["approvals"])
def decide(id: uuid.UUID, body: DecisionIn, ctx: Owner):
    row = ctx.get(m.Approval, id, lock=True)
    approvals.decide(ctx, row, body.approve, body.payload_hash)
    if row.action == sending.ACTION and (draft := ctx.db.get(m.OutboundDraft, uuid.UUID(row.target_id))) and draft.approval_id == row.id:
        draft.status = "approved" if body.approve else "draft"
    if row.action == "ai.disclose" and not body.approve and (ai := ctx.db.get(m.AiJob, uuid.UUID(row.target_id))):
        ai.status = "draft"
    ctx.db.commit()
    return row


@router.post("/approvals/{id}/execute", status_code=202, response_model=dict[str, str], tags=["approvals"])
def execute(id: uuid.UUID, ctx: Owner):
    """Carry out the approved action once. The content is compared with the approved hash again."""
    from ..ai import runner

    row = ctx.get(m.Approval, id)
    result: dict[str, str] = {"action": row.action}
    if row.action == sending.ACTION:
        draft = ctx.get(m.OutboundDraft, row.target_id, lock=True)
        if draft.approval_id != row.id:
            raise conflict("approval_required", "This email has a newer approval request")
        result["job_id"] = str(sending.execute(ctx, draft).id)
    elif row.action == documents.PUBLISH:
        result["job_id"] = str(documents.publish(ctx, ctx.db.get(m.DocumentExport, uuid.UUID(row.target_id)), row.id).id)  # type: ignore[arg-type]
    elif row.action == "ai.disclose":
        ai = ctx.get(m.AiJob, row.target_id, lock=True)
        if ai.approval_id != row.id:
            raise conflict("approval_required", "The context has changed since this approval")
        runner.submit(ctx, ai)
        result["status"] = ai.status
    elif row.action == "retention.purge":
        result["purge_run_id"] = str(ops.purge(ctx, row.id).id)
    elif row.action == calendar_write.ACTION:
        result["job_id"] = str(calendar_write.execute(ctx, row).id)
    elif row.action == calendar_sync.ACTION:
        result["job_id"] = str(calendar_sync.activate(ctx, row).id)
    elif row.action == calendar_sync.REMOVE:
        result["copies"] = str(calendar_sync.remove_copies(ctx, row))
    elif row.action == erase.ACTION:
        result["purge_run_id"] = str(erase.execute(ctx, row).id)
    else:
        raise conflict("unknown_action", "This approval has no action to carry out")
    ctx.db.commit()
    return result


# --- Health, jobs, audit ----------------------------------------------------------------------------------------
@router.get("/ops/status", response_model=dict[str, Any], tags=["ops"])
def status(ctx: Owner, range: Literal["15m", "1h", "24h", "7d"] = "1h"):
    return {**ops.system_status(ctx.db), "health": health.page(range)}


@router.get("/ops/jobs", response_model=Page[JobOut], tags=["ops"])
def list_jobs(ctx: Owner, status: str | None = None, queue: str | None = None, cursor: str | None = None, limit: int = 50):
    J = m.Job
    stmt = select(J)
    for column, value in ((J.status, status), (J.queue, queue)):
        if value:
            if value not in column.type.enums:  # type: ignore[attr-defined]
                raise invalid("Choose a listed filter value")
            stmt = stmt.where(column == value)
    rows, following = paginate(ctx, stmt, J, J.created_at, cursor, max(1, min(limit, 200)))
    return {"items": rows, "next_cursor": following}


@router.get("/ops/jobs/{id}", response_model=JobOut, tags=["ops"])
def read_job(id: uuid.UUID, ctx: Context):
    return ctx.get(m.Job, id)


@router.post("/ops/jobs/{id}/retry", response_model=JobOut, tags=["ops"])
def retry(id: uuid.UUID, ctx: Owner):
    row = ctx.get(m.Job, id, lock=True)
    if row.status not in ("dead", "failed", "cancelled"):
        raise conflict("wrong_state", f"This job is {row.status}")
    if row.kind in ("email.send", "document.publish", "calendar.write"):
        raise conflict("approval_required", "Resolve or approve this delivery on its own page")
    replay(ctx.db, row)
    ctx.audit("job.retried", row, details={"kind": row.kind})
    ctx.db.commit()
    return row


@router.post("/ops/jobs/{id}/cancel", response_model=JobOut, tags=["ops"])
def cancel_job(id: uuid.UUID, ctx: Owner):
    row = ctx.get(m.Job, id, lock=True)
    if row.status != "queued":
        raise conflict("wrong_state", f"This job is {row.status}")
    if row.kind in ("email.send", "calendar.write"):
        raise conflict("already_sending", "An approved email or calendar change cannot be withdrawn here")
    row.status, row.finished_at = "cancelled", m.now()
    ctx.audit("job.cancelled", row, details={"kind": row.kind})
    ctx.db.commit()
    return row


@router.get("/ops/audit", response_model=Page[AuditOut], tags=["ops"])
def audit_log(ctx: Owner, event: str | None = None, client_id: uuid.UUID | None = None, before: int | None = None, limit: int = 100):
    A = m.AuditEvent
    stmt = select(A)
    if event:
        stmt = stmt.where(A.event.startswith(event, autoescape=True))
    if client_id:
        stmt = stmt.where(A.client_id == client_id)
    if before:
        stmt = stmt.where(A.seq < before)
    limit = max(1, min(limit, 500))
    rows = list(ctx.db.scalars(stmt.order_by(A.seq.desc()).limit(limit + 1)))
    return {"items": rows[:limit], "next_cursor": str(rows[limit - 1].seq) if len(rows) > limit else None}


@router.get("/ops/audit/verify", response_model=dict[str, Any], tags=["ops"])
def verify_audit(ctx: Owner):
    return audit.verify_chain(ctx.db)


# --- Governance, retention, holds, backup -----------------------------------------------------------------------
@router.get("/ops/governance", response_model=dict[str, Any], tags=["ops"])
def governance(ctx: Context):
    return ops.governance(ctx.db)


class GateIn(BaseModel):
    confirmed: bool
    note: str = Field(min_length=3, max_length=2000)


@router.put("/ops/governance/{gate}", response_model=dict[str, Any], tags=["ops"])
def set_gate(gate: str, body: GateIn, ctx: Owner):
    if gate not in ops.GATES:
        raise invalid("Unknown sign-off item", gate="Unknown")
    if gate == "restore_drill" and body.confirmed and not ctx.db.scalar(select(m.BackupRun.id).where(m.BackupRun.kind == "restore_drill", m.BackupRun.status == "succeeded").limit(1)):
        raise conflict("drill_missing", "Run a successful restore drill first")
    row = ctx.db.get(m.Setting, "governance")
    gates = dict(row.value.get("gates", {})) if row else {}
    gates[gate] = {"confirmed_at": m.now().isoformat() if body.confirmed else None, "note": body.note, "by": str(ctx.user.id)}
    ops.put_setting(ctx.db, "governance", {"gates": gates})
    ctx.audit("governance.gate", None, details={"gate": gate, "confirmed": body.confirmed})
    ctx.db.commit()
    return ops.governance(ctx.db)


Resource(m.RetentionRule, "/retention-rules", create=["category", "client_id", "days", "basis", "enabled"], update=["days", "basis", "enabled"], filters=["category", "client_id"], owner_only=True,
         before_create=lambda c, x: _days(x.days), before_update=lambda c, x, ch: _days(ch.get("days", x.days))).install(router)  # fmt: skip


def _days(days: int) -> None:
    if days < 1:
        raise invalid("Keep records for at least one day", days="Too short")


def _hold(ctx: Ctx, x: m.LegalHold) -> None:
    raise conflict("release_required", "Release a legal hold with a reason instead of archiving it")


Resource(m.LegalHold, "/legal-holds", create=["client_id", "matter_id", "reason"], update=["reason"], filters=["client_id", "matter_id"], owner_only=True, before_archive=_hold).install(router)
HoldOut = read_schema(m.LegalHold, name="LegalHoldDetail")


class ReleaseIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


@router.post("/legal-holds/{id}/release", response_model=HoldOut, tags=["legal-holds"])
def release_hold(id: uuid.UUID, body: ReleaseIn, ctx: Owner):
    row = ctx.get(m.LegalHold, id, lock=True)
    if row.released_at:
        raise conflict("already_released", "This hold has already ended")
    row.released_at, row.release_reason = m.now(), body.reason
    ctx.audit("legal_hold.released", row)
    ctx.db.commit()
    return row


@router.get("/ops/retention/preview", response_model=dict[str, Any], tags=["ops"])
def retention_preview(ctx: Owner):
    return ops.preview(ctx.db)


@router.post("/ops/retention/request", response_model=ApprovalOut, status_code=201, tags=["ops"])
def retention_request(ctx: Owner):
    row, _ = ops.request_purge(ctx)
    ctx.db.commit()
    return row


class EraseIn(BaseModel):
    kind: str = Field(max_length=40, description="The record's path, such as matters or notes")
    id: uuid.UUID


@router.post("/ops/erase/request", response_model=ApprovalOut, status_code=201, tags=["ops"])
def erase_request(body: EraseIn, ctx: Owner):
    """List everything that would be permanently removed with a closed matter or an archived record, for approval."""
    row = erase.request(ctx, body.kind, body.id)
    ctx.db.commit()
    return row


@router.get("/ops/purges", response_model=list[PurgeOut], tags=["ops"])
def purges(ctx: Owner):
    return ctx.db.scalars(select(m.PurgeRun).order_by(m.PurgeRun.created_at.desc()).limit(50)).all()


@router.get("/ops/backups", response_model=list[BackupOut], tags=["ops"])
def backups(ctx: Owner):
    return ctx.db.scalars(select(m.BackupRun).order_by(m.BackupRun.created_at.desc()).limit(50)).all()


@router.post("/ops/backups", status_code=202, tags=["ops"])
def backup(ctx: Owner, drill: bool = False) -> dict[str, str]:
    job = enqueue(ctx.db, "ops.restore_drill", priority="interactive", max_attempts=1) if drill else ops.request_backup(ctx.db)[0]
    ctx.audit("backup.requested", None, details={"drill": drill})
    ctx.db.commit()
    return {"job_id": str(job.id)}


# The Windows app asks for a backup, follows it, downloads it in parts, and reports whether the file matched.
class CopyRequested(BaseModel):
    job_id: uuid.UUID
    joined: bool = Field(description="A backup was already waiting or running, and this request follows it")


class CopyOut(BaseModel):
    status: Literal["queued", "running", "succeeded", "failed"]
    error: str | None
    backup: BackupOut | None  # type: ignore[valid-type]


@router.post("/ops/backups/copies", response_model=CopyRequested, status_code=202, tags=["ops"])
def request_copy(ctx: Owner):
    job, joined = ops.request_backup(ctx.db, for_computer=True)
    ctx.audit("backup.requested", None, details={"for_computer": True, "joined": joined, "device": _device(ctx)})
    ctx.db.commit()
    return {"job_id": job.id, "joined": joined}


@router.get("/ops/backups/copies/{job_id}", response_model=CopyOut, tags=["ops"])
def copy_state(job_id: uuid.UUID, ctx: Owner):
    job = ctx.db.get(m.Job, job_id)
    if job is None or job.kind != "ops.backup":
        raise not_found()
    run = None
    if job.status == "succeeded":
        run = ctx.db.scalar(select(m.BackupRun).where(m.BackupRun.kind == "backup", m.BackupRun.status == "succeeded", m.BackupRun.filename == job.result.get("filename")).limit(1))
    status = job.status if job.status in ("queued", "running", "succeeded") else "failed"
    return {"status": status, "error": job.error if status == "failed" else None, "backup": run}


def _device(ctx: Ctx) -> str | None:
    return ctx.session.device_name if ctx.session else None


def _finished_backup(ctx: Ctx, id_: uuid.UUID, lock: bool = False) -> m.BackupRun:
    run = ctx.db.get(m.BackupRun, id_, with_for_update=lock)
    if run is None or run.kind != "backup" or run.status != "succeeded" or not run.filename:
        raise not_found()
    return run


@router.get("/ops/backups/{id}/archive", tags=["ops"], response_class=StreamingResponse)
def archive(id: uuid.UUID, request: Request, ctx: Owner):
    """The encrypted archive exactly as it is on the server, with byte ranges so that a download can continue."""
    run = _finished_backup(ctx, id)
    folder = get_settings().backup_dir.resolve()
    path = (folder / str(run.filename)).resolve()
    if path.parent != folder or not path.is_file():
        raise ApiError(410, "backup_gone", "That backup is no longer on the server. Make a new one")
    size = path.stat().st_size
    start, end, status = byte_range(request.headers.get("range"), size)
    if start == 0:
        ctx.audit("backup.downloaded", run, details={"device": _device(ctx)})
        ctx.db.commit()
    headers = {"Content-Length": str(end - start), "Accept-Ranges": "bytes", "Cache-Control": "private, no-store", "Content-Disposition": f'attachment; filename="{run.filename}"'}
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end - 1}/{size}"

    def parts() -> Iterator[bytes]:
        with path.open("rb") as fh:
            fh.seek(start)
            left = end - start
            while left and (piece := fh.read(min(left, 1 << 20))):
                left -= len(piece)
                yield piece

    return StreamingResponse(parts(), status, headers, media_type="application/octet-stream")


class ReceiptIn(BaseModel):
    outcome: Literal["verified", "failed"]
    sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    reason: str | None = Field(None, max_length=300)


@router.post("/ops/backups/{id}/receipt", status_code=204, tags=["ops"])
def receipt(id: uuid.UUID, body: ReceiptIn, ctx: Owner) -> None:
    """What happened to a copy on a computer. A verified copy must have the hash that the server recorded."""
    run = _finished_backup(ctx, id, lock=True)
    device = _device(ctx)
    if body.outcome == "failed":
        ctx.audit("backup.copy_failed", run, details={"device": device, "reason": body.reason})
    else:
        if body.sha256 != run.sha256:
            raise invalid("The copy does not match the backup on the server", sha256="Does not match")
        copies = list(run.verification.get("copies", []))
        if not any(c["device"] == device for c in copies):
            run.verification = {**run.verification, "copies": [*copies, {"device": device, "at": m.now().isoformat()}]}
            ctx.audit("backup.copy_verified", run, details={"device": device, "sha256": run.sha256})
    ctx.db.commit()


class ScheduleOut(BaseModel):
    name: str
    label: str
    enabled: bool
    every: int | None
    at: str | None
    weekday: int | None
    last_run: datetime | None


class ScheduleIn(BaseModel):
    enabled: bool = True
    every: int | None = Field(None, ge=5, le=1440, description="Minutes")
    at: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="London time")
    weekday: int | None = Field(None, ge=0, le=6)


@router.get("/ops/schedules", response_model=list[ScheduleOut], tags=["ops"])
def schedules(ctx: Owner):
    row = ctx.db.get(m.Setting, "schedules")
    saved = row.value if row else {}
    last = dict(ctx.db.execute(select(m.ScheduleRun.schedule, func.max(m.ScheduleRun.created_at)).group_by(m.ScheduleRun.schedule)).tuples().all())
    out = []
    for s in schedule.DEFAULTS:
        c = saved.get(s.name, {})
        out.append({"name": s.name, "label": s.label, "enabled": c.get("enabled", True), "last_run": last.get(s.name), **{k: c[k] if c.get(k) is not None else getattr(s, k) for k in ("every", "at", "weekday")}})
    return out


@router.put("/ops/schedules/{name}", response_model=list[ScheduleOut], tags=["ops"])
def set_schedule(name: str, body: ScheduleIn, ctx: Owner):
    known = next((s for s in schedule.DEFAULTS if s.name == name), None)
    if known is None:
        raise invalid("Unknown schedule", name="Unknown")
    keep = {"enabled": body.enabled, **({"every": body.every} if known.every else {"at": body.at, "weekday": body.weekday if known.weekday is not None else None})}
    row = ctx.db.get(m.Setting, "schedules")
    ops.put_setting(ctx.db, "schedules", {**(row.value if row else {}), name: keep})
    ctx.audit("schedule.changed", None, details={"schedule": name, **keep})
    ctx.db.commit()
    return schedules(ctx)


class SubjectIn(BaseModel):
    client_id: uuid.UUID
    names: list[str] = Field(min_length=1, max_length=20)


@router.post("/ops/subject-access", response_model=list[dict[str, Any]], tags=["ops"])
def subject_access(body: SubjectIn, ctx: Owner):
    """Find a person's data for a subject access request. Other people's names are masked for you to check."""
    rows = subject.search(ctx, body.client_id, body.names)
    ctx.audit("subject_access.searched", None, client_id=body.client_id, details={"passages": len(rows)})
    ctx.db.commit()
    return rows


@router.post("/ops/subject-access/gaps", response_model=dict[str, list[dict[str, Any]]], tags=["ops"])
def subject_gaps(body: SubjectIn, ctx: Owner):
    """Files and recordings that the search cannot read, and matters to read in full."""
    return subject.gaps(ctx, body.client_id, body.names)


# --- Live events ------------------------------------------------------------------------------------------------
def _poll(user_id: uuid.UUID, session_id: uuid.UUID, after: int) -> tuple[list[dict[str, Any]], int] | None:
    """New events this person may see now. Returns None once their session has ended."""
    with new_session() as db:
        s, user = db.get(m.UserSession, session_id), db.get(m.User, user_id)
        if s is None or s.revoked_at or s.expires_at <= m.now() or user is None or not user.is_active:
            return None
        return _events_after(Ctx(db, user, s), after)


def _events_after(ctx: Ctx, after: int) -> tuple[list[dict[str, Any]], int]:
    E = m.LiveEvent
    stmt = select(E).where(E.id > after)
    if not ctx.is_owner:
        stmt = stmt.where(or_(E.client_id.in_(ctx.clients), E.matter_id.in_(ctx.matters)))
    rows = list(ctx.db.scalars(stmt.order_by(E.id).limit(200)))
    return [{"id": e.id, "topic": e.topic, "data": e.data} for e in rows], rows[-1].id if rows else after


@router.get("/events", tags=["events"], response_class=StreamingResponse)
async def events(request: Request, db: Db, last_event_id: Annotated[str | None, Header()] = None, cursor: int | None = None, once: bool = False):
    session = await run_in_threadpool(load_session, db, request)
    if get_settings().require_mfa and not session.mfa_verified_at:
        raise ApiError(403, "mfa_enrolment_required", "Set up two-step verification to continue")
    newest = await run_in_threadpool(lambda: db.scalar(select(func.max(m.LiveEvent.id))) or 0)
    start = int(last_event_id) if last_event_id and last_event_id.isdigit() else cursor
    position = newest if start is None else start
    user_id, session_id = session.user_id, session.id
    await run_in_threadpool(db.close)

    async def stream() -> AsyncIterator[str]:
        nonlocal position
        yield f"retry: 3000\nid: {position}\nevent: ready\ndata: {{}}\n\n"
        idle = 0
        while not await request.is_disconnected():
            try:
                found = await run_in_threadpool(_poll, user_id, session_id, position)
            except Exception as exc:
                if not temporary(exc):
                    raise
                yield ": waiting for the database\n\n"  # Kept open, so that every browser does not reconnect at once.
                await asyncio.sleep(5)
                continue
            if found is None:
                yield "event: ended\ndata: {}\n\n"
                return
            rows, position = found
            for e in rows:
                yield f"id: {e['id']}\nevent: {e['topic']}\ndata: {json.dumps(e['data'])}\n\n"
            if once and not rows:
                return
            idle = 0 if rows else idle + 1
            if idle % 15 == 14:
                yield ": keep-alive\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/events/poll", response_model=dict[str, Any], tags=["events"])
def poll(ctx: Context, cursor: int | None = None):
    """Fallback for clients that cannot hold a stream open."""
    if cursor is None:
        return {"events": [], "cursor": ctx.db.scalar(select(func.max(m.LiveEvent.id))) or 0}
    # The request has just checked this session and person, on the connection that it already holds.
    found, newest = _events_after(ctx, cursor)
    return {"events": found, "cursor": newest}
