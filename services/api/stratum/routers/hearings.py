"""Case folders at Dropbox, the document register, hearing scripts and hearing records."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Query, Response, UploadFile
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import select

from .. import models as m
from .. import storage
from ..ai import local
from ..context import Context, Ctx, Owner
from ..converter import runner
from ..converter.core import ConversionError
from ..crud import IfMatch, Page, check_version, paginate, read_schema
from ..errors import ApiError, conflict, invalid, not_found
from ..jobs import enqueue
from ..services import (
    analysis,
    citations,
    folders,
    hearing_claude,
    hearing_reader,
    hearing_records,
    hearing_settings,
    hearings,
    ingestion,
    policies,
    progress,
    register,
    scripts,
    transcript_intake,
)
from ..services.hearing_settings import HearingSettings, HearingSettingsOut

router = APIRouter()
Purpose = Literal["evidence", "policy", "template"]
ItemOut = read_schema(m.FolderItem)
RunOut = read_schema(m.PreparationRun)
IntakeOut = read_schema(m.TranscriptIntake)
ReviewOut = read_schema(m.ChairReview)
SuggestionOut = read_schema(m.CaseSuggestion, extra={"reference": (str | None, None), "source": (str | None, None)})
Name = Annotated[str, Field(max_length=300)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _case(ctx: Ctx, id_: uuid.UUID, write: bool = False) -> m.Matter:
    matter = ctx.get(m.Matter, id_)
    if write:
        ctx.require_write()
    return matter


# --- Settings -----------------------------------------------------------------------------------------------------
@router.get("/settings/hearings", response_model=HearingSettingsOut, tags=["hearings"])
def get_settings_(ctx: Context):
    return hearing_settings.load(ctx.db)


@router.put("/settings/hearings", response_model=HearingSettingsOut, tags=["hearings"])
def put_settings(body: HearingSettings, ctx: Owner):
    body.folder_exclusions = folders.clean_exclusions(body.folder_exclusions)
    out = hearing_settings.save(ctx.db, body)
    ctx.audit("settings.hearings", None)
    ctx.db.commit()
    return out


# --- Folders ------------------------------------------------------------------------------------------------------
class FolderAccount(BaseModel):
    id: uuid.UUID
    name: str
    status: str


class FolderEntry(BaseModel):
    id: str
    name: str
    path: str
    available: bool
    reason: str | None = None


class Crumb(BaseModel):
    name: str
    path: str


class FolderPage(BaseModel):
    path: str
    breadcrumbs: list[Crumb]
    folders: list[FolderEntry]
    files: int
    next_cursor: str | None


class FolderPreview(BaseModel):
    account: str | None
    folder_id: str
    name: str
    path: str
    recursive: bool
    problem: str | None
    files: int
    folders: int
    size: int
    kinds: dict[str, int]
    not_readable: list[str]
    not_readable_count: int
    more: bool  # The counts stop here, because the folder is large.
    already_shared: int


class FolderOut(BaseModel):
    id: uuid.UUID
    version: int
    client_id: uuid.UUID
    matter_id: uuid.UUID | None
    purpose: Purpose
    account_id: uuid.UUID
    account: str
    account_status: str
    path: str
    recursive: bool
    exclusions: list[str]
    interval_minutes: int
    state: Literal["active", "paused", "unlinked"]
    running: bool
    listing: bool
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    next_sync_at: datetime | None
    last_error: str | None
    counts: dict[str, int]
    matters: list[uuid.UUID]


class FolderLinkIn(Strict):
    account_id: uuid.UUID
    client_id: uuid.UUID
    matter_id: uuid.UUID | None = None
    purpose: Purpose = "evidence"
    folder_id: Annotated[str, Field(min_length=1, max_length=1000)]
    recursive: bool = True
    exclusions: list[Name] = Field(default_factory=list, max_length=50)
    matters: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    interval_minutes: int | None = Field(None, ge=1, le=1440)


class FolderChange(Strict):
    recursive: bool | None = None
    exclusions: list[Name] | None = Field(None, max_length=50)
    interval_minutes: int | None = Field(None, ge=1, le=1440)
    paused: bool | None = None
    matters: list[uuid.UUID] | None = Field(None, max_length=500)


def _folder(ctx: Ctx, id_: uuid.UUID, lock: bool = False) -> m.FolderLink:
    return ctx.get(m.FolderLink, id_, lock=lock)


def _folder_out(ctx: Ctx, rows: list[m.FolderLink]) -> list[FolderOut]:
    from sqlalchemy import func

    ids = [x.id for x in rows]
    accounts = {a.id: a for a in ctx.db.scalars(select(m.IntegrationAccount).where(m.IntegrationAccount.id.in_({x.account_id for x in rows})))}
    counts: dict[uuid.UUID, dict[str, int]] = {}
    for link, state, n in ctx.db.execute(select(m.FolderItem.link_id, m.FolderItem.state, func.count()).where(m.FolderItem.link_id.in_(ids)).group_by(m.FolderItem.link_id, m.FolderItem.state)):
        counts.setdefault(link, {})[state] = n
    shared: dict[uuid.UUID, list[uuid.UUID]] = {}
    for row in ctx.all(m.LibraryCase, m.LibraryCase.link_id.in_(ids)):
        shared.setdefault(row.link_id, []).append(row.matter_id)
    out = []
    for x in rows:
        a = accounts[x.account_id]
        out.append(FolderOut(
            id=x.id, version=x.version, client_id=x.client_id, matter_id=x.matter_id, purpose=x.purpose, account_id=a.id, account=a.external_account or a.provider, account_status=a.status, path=x.path, recursive=x.recursive, exclusions=x.exclusions,
            interval_minutes=x.interval_minutes, state=x.state, running=bool(x.running_until and x.running_until > m.now()), listing=x.listing is not None and x.listing is not False, last_attempt_at=x.last_attempt_at, last_success_at=x.last_success_at,
            next_sync_at=x.next_sync_at if x.state == "active" else None, last_error=x.last_error, counts=counts.get(x.id, {}), matters=[x.matter_id] if x.matter_id else shared.get(x.id, []),
        ))  # fmt: skip
    return out


@router.get("/folders/accounts", response_model=list[FolderAccount], tags=["folders"])
def folder_accounts(ctx: Owner):
    A = m.IntegrationAccount
    return [FolderAccount(id=a.id, name=a.external_account or "Dropbox", status=a.status) for a in ctx.db.scalars(select(A).where(A.provider == "dropbox", A.status != "disconnected").order_by(A.created_at))]


@router.get("/folders/browse", response_model=FolderPage, tags=["folders"])
def browse_folders(ctx: Owner, account_id: uuid.UUID, client_id: uuid.UUID, path: Annotated[str, Query(max_length=1000)] = "", cursor: Annotated[str | None, Query(max_length=4000)] = None):
    """One page of one folder at Dropbox. Folders that may not be linked say why."""
    ctx.client(client_id)
    return folders.browse(ctx, account_id, client_id, path, cursor)


class LookIn(Strict):
    account_id: uuid.UUID
    client_id: uuid.UUID
    matter_id: uuid.UUID | None = None
    purpose: Purpose = "evidence"
    path: Annotated[str, Field(min_length=1, max_length=1000)]
    recursive: bool = True


@router.post("/folders/preview", response_model=FolderPreview, tags=["folders"])
def preview_folder(body: LookIn, ctx: Owner):
    """What linking this folder would bring in. Nothing is linked or stored."""
    return folders.look(ctx, body.account_id, body.client_id, body.matter_id, body.purpose, body.path, body.recursive)


@router.get("/folders", response_model=list[FolderOut], tags=["folders"])
def list_folders(ctx: Context, matter_id: uuid.UUID | None = None, client_id: uuid.UUID | None = None):
    """The folders of a case, with the libraries it may use, or all folders of a client."""
    if matter_id:
        _case(ctx, matter_id)
        return _folder_out(ctx, register.links_of(ctx.db, matter_id))
    if client_id is None:
        raise invalid("Choose a case or a client", matter_id="Required")
    ctx.full_client(client_id)
    return _folder_out(ctx, ctx.all(m.FolderLink, m.FolderLink.client_id == client_id, m.FolderLink.state != "unlinked", order=m.FolderLink.created_at))


@router.post("/folders", response_model=FolderOut, status_code=201, tags=["folders"])
def link_folder(body: FolderLinkIn, ctx: Owner):
    row = folders.link(ctx, body.account_id, body.client_id, body.matter_id, body.purpose, body.folder_id, body.recursive, body.exclusions, body.matters, body.interval_minutes)
    ctx.db.commit()
    return _folder_out(ctx, [row])[0]


@router.patch("/folders/{id}", response_model=FolderOut, tags=["folders"])
def change_folder(id: uuid.UUID, body: FolderChange, ctx: Owner, if_match: IfMatch = None):
    row = _folder(ctx, id, lock=True)
    check_version(row, if_match)
    if body.matters is not None:
        folders.share(ctx, row, body.matters)
    folders.change(ctx, row, recursive=body.recursive, exclusions=body.exclusions, interval=body.interval_minutes, paused=body.paused)
    ctx.db.commit()
    return _folder_out(ctx, [row])[0]


@router.post("/folders/{id}/sync", response_model=FolderOut, status_code=202, tags=["folders"])
def sync_folder(id: uuid.UUID, ctx: Context):
    row = _folder(ctx, id, lock=True)
    ctx.require_write()
    if row.state != "active":
        raise conflict("not_active", f"This folder is {row.state}")
    folders.start(ctx.db, row, "interactive")
    ctx.audit("folder.sync", row)
    ctx.db.commit()
    return _folder_out(ctx, [row])[0]


@router.delete("/folders/{id}", status_code=204, tags=["folders"])
def unlink_folder(id: uuid.UUID, ctx: Owner):
    """Stop using the folder. Nothing at Dropbox changes, and references that were already made keep their version."""
    folders.unlink(ctx, _folder(ctx, id, lock=True))
    ctx.db.commit()


@router.get("/folders/{id}/items", response_model=Page[ItemOut], tags=["folders"])  # type: ignore[valid-type]
def folder_items(id: uuid.UUID, ctx: Context, state: str | None = None, cursor: str | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 100):
    row = _folder(ctx, id)
    I = m.FolderItem  # noqa: N806, E741
    if state and state not in I.state.type.enums:  # type: ignore[attr-defined]
        raise invalid("Choose a listed state", state="Not a listed value")
    stmt = select(I).where(I.link_id == row.id, *([I.state == state] if state else []))
    items, more = paginate(ctx, stmt, I, I.path, cursor, limit, False)
    return {"items": items, "next_cursor": more}


class ItemAction(Strict):
    action: Literal["exclude", "include", "retry"]


@router.post("/folder-items/{id}", response_model=ItemOut, tags=["folders"])
def folder_item(id: uuid.UUID, body: ItemAction, ctx: Context):
    item = ctx.get(m.FolderItem, id, lock=True)
    ctx.require_write()
    folders.set_item(ctx, item, body.action)
    ctx.db.commit()
    return item


# --- The register ---------------------------------------------------------------------------------------------------
class RegisterRow(BaseModel):
    id: uuid.UUID
    version: int
    reference: str
    number: int
    title: str
    path: str | None
    origin: str
    classification: str
    status: str
    reason: str | None
    evidence: bool
    source_id: uuid.UUID | None
    version_id: uuid.UUID | None
    version_number: int | None
    versions: int
    mime: str | None
    size: int
    pages: int | None
    quality: float | None
    reviewed_at: datetime | None
    reviewed_current: bool
    analysed_at: datetime | None
    analysed_by: str | None
    analysed_parts: str | None
    citations: int
    item_id: uuid.UUID | None
    duplicate_of: list[str]
    applies_from: str | None
    policy_version: str | None
    applicability: str
    applicability_note: str | None
    retry: bool


class CoverageRow(BaseModel):
    reference: str
    title: str
    status: str
    reason: str | None


class CoverageOut(BaseModel):
    counts: dict[str, int]
    documents: int
    analysed: int
    complete: bool
    summary: str
    missing: list[CoverageRow]
    stale_folders: list[str]
    waiting: int


class PolicyRow(BaseModel):
    id: uuid.UUID
    reference: str
    title: str
    state: Literal["applies", "assumed", "replaced", "not_yet", "copy", "later", "part", "unclear", "waiting", "yours"]
    why: str
    from_: str | None = Field(alias="from")
    from_where: str | None
    citation_id: uuid.UUID | None


class PolicyEvent(BaseModel):
    first: date
    last: date
    reference: str
    citation_id: uuid.UUID | None


class PolicyOverview(BaseModel):
    """Which version of each policy applied, from dates alone. What a person said is marked as theirs."""

    summary: str | None
    rows: list[PolicyRow]
    checked_at: datetime | None
    by: str | None  # The model that pointed at the dates, when one was needed.
    events_from: date | None
    events_to: date | None
    events: list[PolicyEvent]


class RegisterOut(BaseModel):
    rows: list[RegisterRow]
    coverage: CoverageOut
    policy_warnings: list[str]
    policies: PolicyOverview | None  # Empty when the case has no policies.
    local_ai: str | None  # Why neither the local model nor Claude can read now.


@router.get("/matters/{id}/register", response_model=RegisterOut, tags=["register"])
def get_register(id: uuid.UUID, ctx: Context):
    _case(ctx, id)
    if register.refresh(ctx.db, id):
        ctx.db.commit()
    return {"rows": register.rows(ctx, id), "coverage": register.coverage(ctx.db, id), "policy_warnings": policies.warnings(ctx.db, id), "policies": policies.overview(ctx.db, id), "local_ai": hearing_reader.Reader(ctx.db, id).why_not(ctx.db)}


class RegisterChange(Strict):
    classification: str | None = None
    excluded: bool | None = None
    exclusion_reason: str | None = Field(None, max_length=300)
    reviewed: bool | None = None
    applies_from: date | None = None
    policy_version: str | None = Field(None, max_length=100)
    applicability: Literal["not_checked", "applies", "does_not_apply", "uncertain"] | None = None
    applicability_note: str | None = Field(None, max_length=500)


@router.patch("/case-documents/{id}", response_model=RegisterRow, tags=["register"])
def change_document(id: uuid.UUID, body: RegisterChange, ctx: Context, if_match: IfMatch = None):
    doc = ctx.get(m.CaseDocument, id, lock=True)
    ctx.require_write()
    check_version(doc, if_match)
    changes = body.model_dump(exclude_unset=True)
    if (kind := changes.get("classification")) is not None:
        if kind not in m.CaseDocument.classification.type.enums:  # type: ignore[attr-defined]
            raise invalid("Choose a listed classification", classification="Not a listed value")
        doc.classification = kind
    if "excluded" in changes and changes["excluded"] is not None:
        register.exclude(ctx, doc, changes["excluded"], changes.get("exclusion_reason"))
    if "applies_from" in changes:
        before, doc.applies_from = doc.applies_from, changes["applies_from"].isoformat() if changes["applies_from"] else None
        if doc.applies_from != before:
            doc.policy_check = {**(doc.policy_check or {}), "own_date": doc.applies_from is not None}
    settles = {"classification", "applies_from", "applicability", "excluded"} & set(changes)
    for k in ("policy_version", "applicability", "applicability_note"):
        if k in changes and not (k == "applicability" and changes[k] is None):
            setattr(doc, k, changes[k])
    if changes.get("reviewed") is not None:
        found = next((d for d in register.documents(ctx.db, doc.matter_id) if d.doc.id == doc.id), None)
        on = changes["reviewed"] and found is not None and found.version is not None
        doc.reviewed_version_id = found.version.id if on and found and found.version else None
        doc.reviewed_at, doc.reviewed_by = (m.now(), ctx.user.id) if on else (None, None)
    ctx.audit("document.changed", doc, details={"fields": sorted(changes)})
    if settles:  # Another version may apply now.
        ctx.db.flush()
        policies.queue(ctx.db, doc.matter_id)
    ctx.db.commit()
    row = next((x for x in register.rows(ctx, doc.matter_id) if x["id"] == doc.id), None)
    if row is None:
        raise not_found()
    return row


@router.post("/case-documents/{id}/reprocess", status_code=202, tags=["register"])
def reprocess_document(id: uuid.UUID, ctx: Context) -> dict[str, bool]:
    doc = ctx.get(m.CaseDocument, id)
    ctx.require_write()
    register.reprocess(ctx, doc.matter_id, doc.id)
    ctx.db.commit()
    return {"queued": True}


class Queued(BaseModel):
    queued: int


@router.post("/matters/{id}/analyse", response_model=Queued, status_code=202, tags=["register"])
def analyse(id: uuid.UUID, ctx: Context):
    """Read every document that was not read yet: with the model on this server, or with Claude when that was approved with a hearing of this case."""
    matter = _case(ctx, id, write=True)
    who = hearing_reader.Reader(ctx.db, id)
    if not who.claude and (reason := local.ready(ctx.db)):
        raise ApiError(503, "local_ai_unavailable", reason)
    if not who.claude and not who.may:
        raise conflict("switched_off", "Local AI is switched off in Settings, Meetings and hearings")
    n = analysis.plan_all(ctx.db, id, "interactive")
    policies.queue(ctx.db, id, again=any(not d.doc.policy_check for d in policies.of_case(ctx.db, id)))  # The first time without waiting for the rest.
    ctx.audit("case.analyse", matter, details={"documents": n})
    ctx.db.commit()
    return {"queued": n}


class ProgressItem(BaseModel):
    key: str
    title: str
    state: Literal["running", "waiting", "stopped", "failed", "done"]
    text: str
    percent: int | None  # Empty when the step cannot be measured.
    detail: str | None
    since: datetime | None  # When the present part began.
    minutes_left: int | None  # Only after a part of the same work was timed.
    meeting_id: uuid.UUID | None


class ProgressOut(BaseModel):
    active: bool
    items: list[ProgressItem]


@router.get("/matters/{id}/ai-progress", response_model=ProgressOut, tags=["register"])
def ai_progress(id: uuid.UUID, ctx: Context):
    """How far the AI has got with this case, and what it is waiting for."""
    _case(ctx, id)
    return progress.of_case(ctx.db, id)


@router.post("/matters/{id}/policies/check", response_model=Queued, status_code=202, tags=["register"])
def check_policies(id: uuid.UUID, ctx: Context):
    """Work out again, from the dates, which version of each policy applied. What a person said is never changed."""
    matter = _case(ctx, id, write=True)
    on = policies.queue(ctx.db, id, again=True)
    ctx.audit("case.policies_checked", matter)
    ctx.db.commit()
    return {"queued": int(on)}


@router.get("/matters/{id}/suggestions", response_model=Page[SuggestionOut], tags=["register"])  # type: ignore[valid-type]
def suggestions(id: uuid.UUID, ctx: Context, kind: str | None = None, status: str = "proposed", cursor: str | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 100):
    _case(ctx, id)
    S = m.CaseSuggestion
    where = [S.matter_id == id] + ([S.kind == kind] if kind in S.kind.type.enums else []) + ([S.status == status] if status in S.status.type.enums else [])  # type: ignore[attr-defined]
    rows, more = paginate(ctx, select(S).where(*where), S, S.created_at, cursor, limit, False)
    refs = citations.listing(ctx.db, id, {x.citation_id for x in rows if x.citation_id})
    out = []
    for x in rows:
        c = refs.get(str(x.citation_id)) if x.citation_id else None
        out.append({**{a.key: getattr(x, a.key) for a in S.__mapper__.column_attrs}, "reference": c["reference"] if c else None, "source": c["title"] if c else None})
    return {"items": out, "next_cursor": more}


class Decide(Strict):
    action: Literal["accept", "dismiss"]
    text: str | None = Field(None, min_length=1, max_length=4000)
    allegation_id: uuid.UUID | None = None
    date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")


@router.post("/suggestions/{id}", response_model=SuggestionOut, tags=["register"])
def decide_suggestion(id: uuid.UUID, body: Decide, ctx: Context):
    row = ctx.get(m.CaseSuggestion, id, lock=True)
    ctx.require_write()
    analysis.decide(ctx, row, body.action, body.text, body.allegation_id, body.date)
    ctx.db.commit()
    return row


class Question(Strict):
    question: str = Field(min_length=3, max_length=1000)


class CaseAnswer(BaseModel):
    id: uuid.UUID
    status: str
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    question: str | None = None


@router.post("/matters/{id}/questions", response_model=CaseAnswer, status_code=202, tags=["register"])
def ask_case(id: uuid.UUID, body: Question, ctx: Context):
    row = analysis.question(ctx, _case(ctx, id, write=True), body.question)
    ctx.db.commit()
    return CaseAnswer(id=row.id, status=row.status, question=body.question)


@router.get("/matters/{id}/questions", response_model=list[CaseAnswer], tags=["register"])
def case_answers(id: uuid.UUID, ctx: Context):
    _case(ctx, id)
    J = m.Job
    rows = ctx.db.scalars(select(J).where(J.kind == "case.answer", J.matter_id == id).order_by(J.created_at.desc()).limit(20))
    return [CaseAnswer(id=x.id, status=x.status, result=x.result or {}, error=x.error, question=x.payload["question"]) for x in rows]


class TranscribeIn(Strict):
    permission_note: str = Field(min_length=3, max_length=1000)


@router.post("/source-versions/{id}/transcribe", status_code=202, tags=["register"])
def transcribe_source(id: uuid.UUID, body: TranscribeIn, ctx: Context) -> dict[str, bool]:
    """Turn a recording of the case into text on this server, once somebody has said that this is allowed."""
    version = ctx.get(m.SourceVersion, id)
    ctx.require_write()
    if not version.mime.startswith(ingestion.AUDIO):
        raise invalid("Only a recording can be transcribed", id="Not a recording")
    if not ingestion.usable(version):
        raise conflict("quarantined", "This file is quarantined until it passes the malware scan")
    enqueue(ctx.db, "case.transcribe", {"version_id": str(version.id)}, client_id=version.client_id, priority="routine", idempotency_key=f"case-transcribe:{version.id}")
    ctx.audit("recording.transcribe", version, details={"permission": body.permission_note})
    ctx.db.commit()
    return {"queued": True}


# --- References -----------------------------------------------------------------------------------------------------
class CitationOut(BaseModel):
    id: uuid.UUID
    reference: str
    title: str
    version: int
    mime: str
    source_version_id: uuid.UUID
    quote: str
    where: str  # The place in words, such as "page 2" or "clause 4.1".
    precision: str
    limitation: str | None
    state: Literal["current", "superseded", "removed", "excluded", "withdrawn", "erased"]
    state_note: str | None


class OpenCitation(CitationOut):
    before: str
    passage: str
    after: str
    truncated: bool
    locator: dict[str, Any]
    source_id: uuid.UUID
    newest_version_id: uuid.UUID
    retrieved_at: datetime


ProposalOut = read_schema(m.ChangeProposal, extra={"citations": (dict[str, CitationOut], Field(default_factory=dict))})


@router.get("/citations/{id}", response_model=OpenCitation, tags=["register"])
def open_citation(id: uuid.UUID, ctx: Context):
    out = citations.open_one(ctx, id)
    ctx.db.commit()
    return out


@router.get("/citations/{id}/page", tags=["register"], response_class=Response)
def citation_page(id: uuid.UUID, ctx: Context):
    """The page of a PDF that a reference points to, as a picture. The browser marks the passage on it."""
    found = citations.open_one(ctx, id)
    page, version = found["locator"].get("page"), ctx.db.get(m.SourceVersion, uuid.UUID(found["source_version_id"]))
    if version is None or version.mime != "application/pdf" or not page:
        raise ApiError(404, "no_page", "This reference has no page to show")
    pointer, size = version.pointer, version.size
    ctx.db.commit()
    path = storage.materialise(pointer, size, ".pdf")
    try:
        picture = runner.picture(path, int(page))
    except ConversionError as exc:
        raise ApiError(422, "no_page", str(exc)) from exc
    finally:
        path.unlink(missing_ok=True)
    return Response(picture, media_type="image/png", headers={"Cache-Control": "private, no-store", "Content-Security-Policy": "default-src 'none'"})


# --- Hearings -------------------------------------------------------------------------------------------------------
class HearingOut(BaseModel):
    version: int | None
    meeting_id: uuid.UUID
    matter_id: uuid.UUID | None
    title: str
    starts_at: datetime
    ends_at: datetime | None
    timezone: str
    meeting_status: str
    hearing_type: str
    chair: str
    chair_basis: str | None
    confirmed_at: datetime | None
    automation: str
    lead_minutes: int | None
    prepare_at: datetime | None
    state: str
    detail: str | None
    started_at: datetime | None
    finished_at: datetime | None
    continues_id: uuid.UUID | None
    script_id: uuid.UUID | None
    frozen_script_id: uuid.UUID | None
    progress: dict[str, Any]
    run: RunOut | None  # type: ignore[valid-type]
    proposals: int


def _hearing(ctx: Ctx, meeting: m.Meeting) -> dict[str, Any]:
    from sqlalchemy import func

    plan = ctx.db.scalar(select(m.HearingPlan).where(m.HearingPlan.meeting_id == meeting.id))
    run = ctx.db.scalar(select(m.PreparationRun).where(m.PreparationRun.meeting_id == meeting.id).order_by(m.PreparationRun.created_at.desc()).limit(1))
    P = m.ChangeProposal
    n = ctx.db.scalar(select(func.count()).select_from(P).where(P.meeting_id == meeting.id, P.target == "script", P.status == "proposed")) or 0
    matter = ctx.db.get(m.Matter, meeting.matter_id) if meeting.matter_id else None
    base = {"meeting_id": meeting.id, "matter_id": meeting.matter_id, "title": meeting.title, "starts_at": meeting.starts_at, "ends_at": meeting.ends_at, "timezone": meeting.timezone, "meeting_status": meeting.status, "run": run, "proposals": n}
    if plan is None:
        return {**base, "version": None, "hearing_type": hearings.hearing_type(meeting, matter), "chair": "undecided", "chair_basis": None, "confirmed_at": None, "automation": "default", "lead_minutes": None, "prepare_at": None, "state": "not_set_up",
                "detail": None, "started_at": None, "finished_at": None, "continues_id": None, "script_id": None, "frozen_script_id": None, "progress": {}}  # fmt: skip
    keys = ("version", "hearing_type", "chair", "chair_basis", "confirmed_at", "automation", "lead_minutes", "prepare_at", "state", "detail", "started_at", "finished_at", "continues_id", "script_id", "frozen_script_id", "progress")
    return {**base, **{k: getattr(plan, k) for k in keys}}


def _plan(ctx: Ctx, id_: uuid.UUID) -> tuple[m.Meeting, m.HearingPlan]:
    ctx.require_write()
    meeting = ctx.get(m.Meeting, id_, lock=True)
    return meeting, hearings.adopt(ctx.db, meeting)


class Candidate(BaseModel):
    meeting_id: uuid.UUID | None
    event_id: uuid.UUID | None
    title: str
    starts_at: datetime
    client_id: uuid.UUID | None
    matter_id: uuid.UUID | None


class HearingsOut(BaseModel):
    hearings: list[HearingOut]
    to_confirm: list[Candidate]


@router.get("/hearings", response_model=HearingsOut, tags=["hearings"])
def list_hearings(ctx: Context):
    """Hearings from the last month on, and meetings that may be hearings and need a decision."""
    from datetime import timedelta

    now, M = m.now(), m.Meeting
    rows = ctx.all(M, M.id.in_(select(m.HearingPlan.meeting_id)), M.starts_at > now - timedelta(days=30), M.archived_at.is_(None), order=M.starts_at, limit=200)
    return {"hearings": [_hearing(ctx, x) for x in rows], "to_confirm": hearings.candidates(ctx, now)}


class ClaudeOffer(BaseModel):
    """What the owner approves for one hearing when they confirm it."""

    switched_on: bool
    available: bool
    reason: str | None
    most: Decimal
    sensitive: bool
    sends: str
    reads: bool  # Claude reads the documents and writes the script, and not only reviews quotations.
    names: list[str]  # What the person the hearing is about is called. Kept out of everything that is sent.


class ClaudePoint(BaseModel):
    kind: Literal["conflict", "point", "question", "gap"]
    text: str
    supported: bool
    citations: list[uuid.UUID]


class ClaudeReview(ClaudeOffer):
    approved_at: datetime | None
    approved_most: Decimal | None
    approved_sensitive: bool | None
    approved_reads: bool | None
    ended: bool
    spent: Decimal
    requests: int  # How often Claude read a part of a document or wrote questions for this hearing.
    status: str | None
    error: str | None
    reviewed_at: datetime | None
    model: str | None
    held_back: int
    left_out: int
    suggested: int
    summary: str | None
    points: list[ClaudePoint]
    warnings: list[str]
    citations: dict[str, CitationOut]
    sent: str | None  # The exact text that went out, for the owner.


@router.get("/hearings/claude", response_model=ClaudeOffer, tags=["hearings"])
def claude_offer(ctx: Context, client_id: uuid.UUID | None = None, matter_id: uuid.UUID | None = None):
    if client_id:
        ctx.client(client_id)
    if matter_id:
        ctx.get(m.Matter, matter_id)
    return hearing_claude.offer(ctx, client_id, matter_id)


@router.get("/meetings/{id}/hearing/claude", response_model=ClaudeReview, tags=["hearings"])
def claude_review(id: uuid.UUID, ctx: Context):
    meeting = ctx.get(m.Meeting, id)
    return hearing_claude.view(ctx, meeting, ctx.db.scalar(select(m.HearingPlan).where(m.HearingPlan.meeting_id == id)))


@router.get("/meetings/{id}/hearing", response_model=HearingOut, tags=["hearings"])
def get_hearing(id: uuid.UUID, ctx: Context):
    return _hearing(ctx, ctx.get(m.Meeting, id))


class HearingChange(Strict):
    hearing_type: Literal["disciplinary", "grievance", "appeal", "investigation", "witness", "capability", "sickness", "probation", "redundancy", "general"] | None = None
    chair: Literal["undecided", "me", "someone_else"] | None = None
    automation: Literal["default", "on", "off"] | None = None
    lead_minutes: int | None = Field(None, ge=30, le=4320)
    claude: bool | None = None  # True approves Claude's review of this one hearing, on the terms of the offer. False withdraws it.
    claude_names: list[Annotated[str, Field(min_length=2, max_length=200)]] | None = Field(None, max_length=20)  # Every name of the person the hearing is about.


@router.patch("/meetings/{id}/hearing", response_model=HearingOut, tags=["hearings"])
def change_hearing(id: uuid.UUID, body: HearingChange, ctx: Context, if_match: IfMatch = None):
    """Say who chairs this meeting, what kind of hearing it is and when to prepare it."""
    meeting, plan = _plan(ctx, id)
    if if_match is not None:
        check_version(plan, if_match)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("hearing_type"):
        plan.hearing_type = changes["hearing_type"]
    if changes.get("chair"):
        hearings.confirm(ctx, plan, changes["chair"])
    if changes.get("automation"):
        plan.automation = changes["automation"]
    if "lead_minutes" in changes:
        plan.lead_minutes = changes["lead_minutes"]
    if "claude_names" in changes:
        plan.claude_names = [x.strip() for x in changes["claude_names"] or []] or None
    if changes.get("claude") is False or plan.chair != "me":
        hearing_claude.withdraw(ctx, plan)
    elif changes.get("claude"):
        hearing_claude.approve(ctx, plan, meeting)
    hearings.settle(ctx.db, plan, meeting, m.now(), hearing_settings.load(ctx.db))
    ctx.audit("hearing.changed", meeting, details={"fields": sorted(changes)})
    ctx.db.commit()
    return _hearing(ctx, meeting)


@router.post("/meetings/{id}/hearing/prepare", response_model=HearingOut, status_code=202, tags=["hearings"])
def prepare_hearing(id: uuid.UUID, ctx: Context):
    meeting, plan = _plan(ctx, id)
    hearings.prepare_now(ctx, plan, meeting)
    ctx.db.commit()
    return _hearing(ctx, meeting)


@router.post("/meetings/{id}/hearing/stop", response_model=HearingOut, tags=["hearings"])
def stop_preparation(id: uuid.UUID, ctx: Context):
    """Stop a preparation that is running. A script that is already there stays."""
    meeting, plan = _plan(ctx, id)
    hearings.stop(ctx, plan, meeting)
    ctx.db.commit()
    return _hearing(ctx, meeting)


class HearingAction(Strict):
    action: Literal["start", "adjourn", "resume", "finish"]


@router.post("/meetings/{id}/hearing/action", response_model=HearingOut, tags=["hearings"])
def hearing_action(id: uuid.UUID, body: HearingAction, ctx: Context):
    """Start, adjourn, resume or finish. This never starts a recording."""
    meeting, plan = _plan(ctx, id)
    hearings.act(ctx, plan, meeting, body.action)
    ctx.db.commit()
    return _hearing(ctx, meeting)


class ProgressIn(Strict):
    block_id: str | None = Field(None, max_length=120)
    state: Literal["open", "covered", "skipped", "flagged"] | None = None
    note: str | None = Field(None, max_length=5000)
    current: str | None = Field(None, max_length=120)


@router.post("/meetings/{id}/hearing/progress", response_model=HearingOut, tags=["hearings"])
def hearing_progress(id: uuid.UUID, body: ProgressIn, ctx: Context):
    meeting, plan = _plan(ctx, id)
    script = ctx.db.get(m.ScriptVersion, plan.script_id) if plan.script_id else None
    if script is None:
        raise conflict("no_script", "Prepare a script first")
    hearings.mark(plan, body.block_id, body.state, body.note, body.current, set(scripts.blocks(script.content)))
    ctx.db.commit()
    return _hearing(ctx, meeting)


class ReconveneIn(Strict):
    starts_at: AwareDatetime
    ends_at: AwareDatetime | None = None
    join_url: str | None = Field(None, max_length=2000, pattern=r"^https://")


@router.post("/meetings/{id}/hearing/reconvene", response_model=HearingOut, status_code=201, tags=["hearings"])
def reconvene_hearing(id: uuid.UUID, body: ReconveneIn, ctx: Context):
    """A further session, as a meeting of its own. No calendar is written to."""
    meeting, _ = _plan(ctx, id)
    row = hearings.reconvene(ctx, meeting, body.starts_at, body.ends_at, body.join_url)
    ctx.db.commit()
    return _hearing(ctx, row)


# --- Scripts --------------------------------------------------------------------------------------------------------
BlockId = Annotated[str, Field(min_length=1, max_length=120, pattern=r"^[\w.:-]+$")]


class ScriptBlock(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: BlockId
    type: Literal["say", "question", "follow_up", "prompt"]
    text: str = Field(min_length=1, max_length=8000)
    basis: str = "yours"  # standard, case_record, verified, unverified or yours. Set by the server.
    citations: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    edited: bool = False


class ScriptSection(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: BlockId
    title: str = Field(min_length=1, max_length=300)
    kind: Literal["standard", "issue", "topic", "own"] = "own"
    summary: str | None = Field(None, max_length=1000)
    blocks: list[ScriptBlock] = Field(max_length=400)


class ScriptOut(BaseModel):
    id: uuid.UUID
    number: int
    origin: str
    note: str | None
    created_at: datetime
    author_id: uuid.UUID | None
    sections: list[ScriptSection]
    citations: dict[str, CitationOut]
    current: bool
    used_at_start: bool


class ScriptVersionRow(BaseModel):
    id: uuid.UUID
    number: int
    origin: str
    note: str | None
    created_at: datetime
    author_id: uuid.UUID | None


def _script(ctx: Ctx, meeting: m.Meeting, row: m.ScriptVersion) -> dict[str, Any]:
    plan = ctx.db.scalar(select(m.HearingPlan).where(m.HearingPlan.meeting_id == meeting.id))
    refs = citations.listing(ctx.db, meeting.matter_id, scripts.cited(row.content)) if meeting.matter_id else {}
    return {"id": row.id, "number": row.number, "origin": row.origin, "note": row.note, "created_at": row.created_at, "author_id": row.author_id, "sections": row.content["sections"], "citations": refs,
            "current": bool(plan and plan.script_id == row.id), "used_at_start": bool(plan and plan.frozen_script_id == row.id)}  # fmt: skip


def _version(ctx: Ctx, meeting_id: uuid.UUID, script_id: uuid.UUID) -> m.ScriptVersion:
    row = ctx.get(m.ScriptVersion, script_id)
    if row.meeting_id != meeting_id:
        raise not_found()
    return row


@router.get("/meetings/{id}/script", response_model=ScriptOut | None, tags=["hearings"])
def get_script(id: uuid.UUID, ctx: Context, version_id: uuid.UUID | None = None):
    meeting = ctx.get(m.Meeting, id)
    plan = ctx.db.scalar(select(m.HearingPlan).where(m.HearingPlan.meeting_id == id))
    wanted = version_id or (plan.script_id if plan else None)
    return _script(ctx, meeting, _version(ctx, id, wanted)) if wanted else None


@router.get("/meetings/{id}/script/versions", response_model=list[ScriptVersionRow], tags=["hearings"])
def script_versions(id: uuid.UUID, ctx: Context):
    ctx.get(m.Meeting, id)
    return ctx.all(m.ScriptVersion, m.ScriptVersion.meeting_id == id, order=m.ScriptVersion.number.desc(), limit=200)


class ScriptIn(Strict):
    base: int  # The number of the version that was edited.
    note: str | None = Field(None, max_length=500)
    sections: list[ScriptSection] = Field(min_length=1, max_length=200)


def _use(ctx: Ctx, meeting: m.Meeting, plan: m.HearingPlan, base: int) -> m.ScriptVersion:
    now = ctx.db.get(m.ScriptVersion, plan.script_id) if plan.script_id else None
    if now is None:
        raise conflict("no_script", "Prepare a script first")
    if now.number != base:
        raise conflict("newer_version", "The script was changed somewhere else. Load it again, then make your change")
    return now


@router.put("/meetings/{id}/script", response_model=ScriptOut, tags=["hearings"])
def save_script(id: uuid.UUID, body: ScriptIn, ctx: Context):
    """Save an edited script as a new version. During a hearing this is recorded as an amendment."""
    meeting, plan = _plan(ctx, id)
    now = _use(ctx, meeting, plan, body.base)
    content = {**now.content, "sections": [s.model_dump(mode="json", exclude_none=True) for s in body.sections]}
    content = scripts.check(ctx.db, meeting.matter_id, content, now.content)
    row = scripts.save(ctx.db, meeting, content, "amendment" if plan.state in hearings.UNDER_WAY else "edited", parent=now, author=ctx.user.id, note=body.note)
    plan.script_id = row.id
    ctx.audit("script.saved", meeting, details={"version": row.number})
    ctx.db.commit()
    return _script(ctx, meeting, row)


class RestoreIn(Strict):
    base: int
    version_id: uuid.UUID


@router.post("/meetings/{id}/script/restore", response_model=ScriptOut, tags=["hearings"])
def restore_script(id: uuid.UUID, body: RestoreIn, ctx: Context):
    """Use an earlier version again, as a new one. Nothing in between is lost."""
    meeting, plan = _plan(ctx, id)
    now, old = _use(ctx, meeting, plan, body.base), _version(ctx, id, body.version_id)
    row = scripts.save(ctx.db, meeting, old.content, "restored", parent=now, author=ctx.user.id, note=f"Version {old.number} restored")
    plan.script_id = row.id
    ctx.audit("script.restored", meeting, details={"from": old.number, "version": row.number})
    ctx.db.commit()
    return _script(ctx, meeting, row)


@router.get("/meetings/{id}/proposals", response_model=list[ProposalOut], tags=["hearings"])  # type: ignore[valid-type]
def proposals(id: uuid.UUID, ctx: Context, target: Literal["script", "record"] = "script", status: Literal["proposed", "all"] = "proposed"):
    meeting = ctx.get(m.Meeting, id)
    P = m.ChangeProposal
    out = []
    for p in ctx.all(P, P.meeting_id == id, P.target == target, *([P.status == "proposed"] if status == "proposed" else []), order=P.created_at):
        ids = scripts.cited({"sections": [{"blocks": x.get("blocks") or [x]} for x in (p.before, p.after)]}) if target == "script" else set()
        out.append({**{a.key: getattr(p, a.key) for a in P.__mapper__.column_attrs}, "citations": citations.listing(ctx.db, meeting.matter_id, ids) if meeting.matter_id else {}})
    return out


class ProposalDecision(Strict):
    action: Literal["accept", "dismiss"]
    base: int | None = None
    text: str | None = Field(None, min_length=1, max_length=8000)  # The chair's own wording for one block.


@router.post("/proposals/{id}", response_model=ProposalOut, tags=["hearings"])
def decide_proposal(id: uuid.UUID, body: ProposalDecision, ctx: Context):
    p = ctx.get(m.ChangeProposal, id)
    meeting, plan = _plan(ctx, p.meeting_id)
    ctx.db.refresh(p)
    if p.target == "record":
        head = _record(ctx, p.meeting_id)
        hearing_records.decide(ctx, head, p, body.action == "accept")
        ctx.db.commit()
        return p
    if p.status != "proposed":
        raise conflict("already_decided", "This suggestion was already decided")
    if body.action == "dismiss":
        p.status = "dismissed"
    else:
        if body.base is None:
            raise invalid("Say which version of the script this is for", base="Required")
        now = _use(ctx, meeting, plan, body.base)
        after, own = dict(p.after), body.text is not None and p.block_id is not None and p.kind != "remove"
        if own:
            after |= {"text": body.text, "basis": "yours", "edited": True}
        content = scripts.apply(now.content, p, after)
        gone = [str(k) for k, v in _states(ctx, meeting, content).items() if v not in ("current", "superseded")] if p.kind != "remove" else []
        if set(gone) & {x for b in ([after] if p.block_id else after.get("blocks", [])) for x in b.get("citations", [])}:
            raise conflict("withdrawn", "This case may no longer use the document this suggestion rests on")
        row = scripts.save(ctx.db, meeting, content, "amendment" if plan.state in hearings.UNDER_WAY else "suggestion", parent=now, author=ctx.user.id, note=p.reason)
        plan.script_id = row.id
        p.status = "edited" if own else "accepted"
    p.decided_by, p.decided_at = ctx.user.id, m.now()
    ctx.audit(f"script.suggestion_{p.status}", p)
    ctx.db.commit()
    return p


def _states(ctx: Ctx, meeting: m.Meeting, content: dict[str, Any]) -> dict[uuid.UUID, str]:
    if meeting.matter_id is None:
        return {}
    return citations.states(ctx.db, meeting.matter_id, list(ctx.db.scalars(select(m.Citation).where(m.Citation.id.in_(scripts.cited(content))))))


# --- Transcripts ----------------------------------------------------------------------------------------------------
@router.get("/matters/{id}/transcripts", response_model=list[IntakeOut], tags=["records"])  # type: ignore[valid-type]
def case_transcripts(id: uuid.UUID, ctx: Context):
    _case(ctx, id)
    return ctx.all(m.TranscriptIntake, m.TranscriptIntake.matter_id == id, order=m.TranscriptIntake.created_at.desc(), limit=200)


@router.post("/matters/{id}/transcripts", response_model=IntakeOut, status_code=201, tags=["records"])
def upload_case_transcript(id: uuid.UUID, ctx: Context, file: Annotated[UploadFile, File()]):
    """Upload a transcript to the case. It is matched to a hearing in the same way as one found in a linked folder."""
    matter = _case(ctx, id, write=True)
    if (file.size or 0) > 30 * 1024 * 1024:
        raise ApiError(422, "too_large", "Transcripts can be up to 30 MB", {"file": "Too large"})
    row = transcript_intake.upload(ctx, matter, ingestion.safe_name(file.filename or "transcript.txt"), file.file.read())
    ctx.db.commit()
    return row


class IntakeChoice(Strict):
    meeting_id: uuid.UUID | None = None  # Empty means that it is not a transcript of a hearing.
    relation: Literal["whole", "part", "corrected"] = "whole"
    part: int = Field(1, ge=1, le=20)


@router.post("/transcripts/intake/{id}", response_model=IntakeOut, tags=["records"])
def choose_transcript(id: uuid.UUID, body: IntakeChoice, ctx: Context):
    row = ctx.get(m.TranscriptIntake, id, lock=True)
    ctx.require_write()
    transcript_intake.choose(ctx, row, body.meeting_id, body.relation, body.part)
    ctx.db.commit()
    return row


# --- Records --------------------------------------------------------------------------------------------------------
class RecordSegment(BaseModel):
    ref: str
    part: int
    start_ms: int | None
    end_ms: int | None
    speaker: str
    speaker_id: uuid.UUID | None
    confirmed: bool
    text: str
    flag: str | None


class RecordQuestion(BaseModel):
    id: str
    section_id: str
    section: str
    text: str
    status: Literal["asked", "partially_addressed", "volunteered", "no_match", "unclear"]
    asked: list[str]
    answer: list[str]
    basis: str
    reason: str | None
    note: str | None


class RecordLabel(BaseModel):
    kind: str
    ref: str
    who: str
    due: str | None
    basis: str


class RecordEntry(BaseModel):
    id: str
    block_id: str | None
    kind: Literal["planned", "follow_up", "unplanned", "other"]
    question: list[str]
    answer: list[str]
    labels: list[RecordLabel]
    note: str | None
    edited: bool = False


class RecordGap(BaseModel):
    after: str | None
    kind: str
    text: str


class RecordOut(BaseModel):
    version: int
    state: str
    detail: str | None
    id: uuid.UUID | None = None
    number: int | None = None
    origin: str | None = None
    created_at: datetime | None = None
    script_id: uuid.UUID | None = None
    script_number: int | None = None
    approved_number: int | None = None
    approved_at: datetime | None = None
    transcript_ids: list[uuid.UUID] = Field(default_factory=list)
    questions: list[RecordQuestion] = Field(default_factory=list)
    timeline: list[RecordEntry] = Field(default_factory=list)
    gaps: list[RecordGap] = Field(default_factory=list)
    segments: list[RecordSegment] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
    versions: list[ScriptVersionRow] = Field(default_factory=list)


def _record(ctx: Ctx, meeting_id: uuid.UUID) -> m.HearingRecord:
    row = next(iter(ctx.all(m.HearingRecord, m.HearingRecord.meeting_id == meeting_id, limit=1)), None)
    if row is None:
        raise ApiError(404, "no_record", "There is no hearing record yet")
    return row


def _record_out(ctx: Ctx, head: m.HearingRecord, version_id: uuid.UUID | None = None) -> dict[str, Any]:
    V = m.HearingRecordVersion
    out: dict[str, Any] = {"version": head.version, "state": head.state, "detail": head.detail}
    v = ctx.get(V, version_id or head.current_id) if version_id or head.current_id else None
    if v is None:
        return out
    if v.meeting_id != head.meeting_id:
        raise not_found()
    script = ctx.db.get(m.ScriptVersion, v.script_id) if v.script_id else None
    approved = ctx.db.get(V, head.approved_id) if head.approved_id else None
    return {**out, "id": v.id, "number": v.number, "origin": v.origin, "created_at": v.created_at, "script_id": v.script_id, "script_number": script.number if script else None, "approved_number": approved.number if approved else None, "approved_at": head.approved_at,
            "transcript_ids": v.transcript_ids, **{k: v.content[k] for k in ("questions", "timeline", "gaps", "summary")}, "segments": hearing_records.segments_of(ctx.db, v), "provenance": v.provenance, "versions": ctx.all(V, V.meeting_id == head.meeting_id, order=V.number.desc(), limit=200)}  # fmt: skip


@router.get("/meetings/{id}/record", response_model=RecordOut | None, tags=["records"])
def get_record(id: uuid.UUID, ctx: Context, version_id: uuid.UUID | None = None):
    ctx.get(m.Meeting, id)
    head = next(iter(ctx.all(m.HearingRecord, m.HearingRecord.meeting_id == id, limit=1)), None)
    return _record_out(ctx, head, version_id) if head else None


@router.post("/meetings/{id}/record", response_model=RecordOut, status_code=202, tags=["records"])
def build_record(id: uuid.UUID, ctx: Context):
    """Set the transcript beside the script. A record that was reviewed is not replaced; changes to it are suggested."""
    meeting = ctx.get(m.Meeting, id, lock=True)
    ctx.require_write()
    if not transcript_intake.current(ctx.db, id):
        raise conflict("no_transcript", "Add a transcript first")
    head = hearing_records.start(ctx.db, meeting)
    ctx.audit("record.build", meeting)
    ctx.db.commit()
    return _record_out(ctx, head)


class LabelIn(Strict):
    kind: Literal["objection", "interruption", "concession", "disputed", "commitment", "mitigation", "procedure"]
    ref: str = Field(max_length=20)
    due: str | None = Field(None, max_length=60)


class QuestionEdit(Strict):
    id: str = Field(max_length=120)
    status: Literal["asked", "partially_addressed", "volunteered", "no_match", "unclear"] | None = None
    asked: list[str] | None = Field(None, max_length=500)
    answer: list[str] | None = Field(None, max_length=2000)
    note: str | None = Field(None, max_length=5000)


class EntryEdit(Strict):
    id: str = Field(max_length=120)
    block_id: str | None = Field(None, max_length=120)
    labels: list[LabelIn] = Field(default_factory=list, max_length=50)
    note: str | None = Field(None, max_length=5000)


class RecordEdit(Strict):
    base: int
    question: QuestionEdit | None = None
    entry: EntryEdit | None = None


@router.patch("/meetings/{id}/record", response_model=RecordOut, tags=["records"])
def edit_record(id: uuid.UUID, body: RecordEdit, ctx: Context):
    ctx.require_write()
    if (body.question is None) == (body.entry is None):
        raise invalid("Change one question or one exchange", question="Required")
    head = _record(ctx, id)
    hearing_records.edit(ctx, head, body.base, body.question.model_dump(exclude_unset=True) if body.question else None, body.entry.model_dump(exclude_unset=True) if body.entry else None)
    ctx.db.commit()
    return _record_out(ctx, head)


class RecordApproval(Strict):
    base: int
    include: list[str] = Field(default_factory=list, max_length=5000)  # Questions and exchanges that drafting an outcome may use.


@router.post("/meetings/{id}/record/approve", response_model=RecordOut, tags=["records"])
def approve_record(id: uuid.UUID, body: RecordApproval, ctx: Context):
    ctx.require_write()
    head = _record(ctx, id)
    hearing_records.approve(ctx, head, body.base, body.include)
    ctx.db.commit()
    return _record_out(ctx, head)


class MinutesIn(Strict):
    replace: bool = False


@router.post("/meetings/{id}/record/minutes", response_model=RecordOut, tags=["records"])
def record_to_minutes(id: uuid.UUID, body: MinutesIn, ctx: Context):
    """Copy the approved record into the minutes, as a draft to edit."""
    ctx.require_write()
    head = _record(ctx, id)
    hearing_records.to_minutes(ctx, head, body.replace)
    ctx.db.commit()
    return _record_out(ctx, head)


# --- The chair's private review ---------------------------------------------------------------------------------------
@router.get("/meetings/{id}/chair-review", response_model=ReviewOut | None, tags=["records"])
def get_review(id: uuid.UUID, ctx: Context):
    ctx.get(m.Meeting, id)
    return next(iter(ctx.all(m.ChairReview, m.ChairReview.meeting_id == id, limit=1)), None)


class ReviewItem(Strict):
    id: str = Field(max_length=40, pattern=r"^[\w-]+$")
    kind: Literal["unresolved", "conflict", "unexplored", "mitigation", "procedure", "action"]
    text: str = Field(min_length=1, max_length=4000)
    refs: list[str] = Field(default_factory=list, max_length=100)
    state: Literal["open", "done", "dismissed"] = "open"
    note: str | None = Field(None, max_length=5000)
    yours: bool = False


class ChairReviewIn(Strict):
    items: list[ReviewItem] = Field(max_length=1000)
    notes: str | None = Field(None, max_length=50_000)


@router.put("/meetings/{id}/chair-review", response_model=ReviewOut, tags=["records"])
def save_review(id: uuid.UUID, body: ChairReviewIn, ctx: Context, if_match: IfMatch = None):
    meeting = ctx.get(m.Meeting, id, lock=True)
    ctx.require_write()
    row = next(iter(ctx.all(m.ChairReview, m.ChairReview.meeting_id == id, limit=1)), None)
    if row is None:
        row = m.ChairReview(client_id=meeting.client_id, matter_id=meeting.matter_id, meeting_id=id, items=[])
        ctx.db.add(row)
        ctx.db.flush()
    else:
        check_version(row, if_match)
    row.items, row.notes = [x.model_dump() for x in body.items], body.notes
    ctx.audit("chair_review.saved", meeting)
    ctx.db.commit()
    return row


