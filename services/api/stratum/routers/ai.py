from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from .. import connections
from .. import models as m
from ..ai import benchmark, gpu, install, ollama, prompts, providers, redaction, registry, runner
from ..config import get_settings
from ..context import Context, Ctx, Owner
from ..crud import IfMatch, Page, Resource, check_version, paginate, read_schema
from ..errors import conflict, invalid
from ..jobs import enqueue
from ..services.ops import put_setting

router = APIRouter()
JobOut = read_schema(m.AiJob, exclude=("redacted_context",), name="AiJobDetail")
OutputOut = read_schema(m.AiOutput)
ItemOut = read_schema(m.AiContextItem)
RunOut = read_schema(m.AiRun)
ModelOut = read_schema(m.AiModel, name="AiModelDetail")
BenchmarkOut = read_schema(m.AiBenchmark)


class AiIn(BaseModel):
    client_id: uuid.UUID | None = None
    matter_id: uuid.UUID | None = None
    task: str = "answer"
    mode: str = "hr_adviser"
    instruction: str = Field("", max_length=20_000)
    provider: Literal["default", "local", "anthropic", "openai", "handoff"] = "local"
    source_version_ids: list[uuid.UUID] = Field([], max_length=200)
    legal_chunk_ids: list[uuid.UUID] = Field([], max_length=50)
    use_search: bool = False
    comprehensive: bool = False
    redact: bool = True
    cost_cap: Decimal | None = Field(None, ge=0, max_digits=10, decimal_places=4)


class AiFull(BaseModel):
    job: JobOut  # type: ignore[valid-type]
    items: list[ItemOut]  # type: ignore[valid-type]
    output: OutputOut | None  # type: ignore[valid-type]
    runs: list[RunOut]  # type: ignore[valid-type]
    redacted_context: str | None
    check_by_eye: list[str]
    approval_status: str | None


def _full(ctx: Ctx, row: m.AiJob) -> dict[str, Any]:
    approval = ctx.db.get(m.Approval, row.approval_id) if row.approval_id else None
    return {
        "job": row, "items": runner.items_for(ctx.db, row.id), "output": ctx.db.scalar(select(m.AiOutput).where(m.AiOutput.ai_job_id == row.id)),
        "runs": ctx.db.scalars(select(m.AiRun).where(m.AiRun.ai_job_id == row.id).order_by(m.AiRun.created_at)).all(), "redacted_context": row.redacted_context,
        "check_by_eye": redaction.residual(row.redacted_context or "") if row.redacted_context else [], "approval_status": approval.status if approval else None,
    }  # fmt: skip


@router.get("/ai/jobs", response_model=Page[JobOut], tags=["ai"])
def list_jobs(ctx: Context, client_id: uuid.UUID | None = None, matter_id: uuid.UUID | None = None, status: str | None = None, cursor: str | None = None, limit: int = 50):
    J = m.AiJob
    stmt = ctx.scope(select(J).where(J.archived_at.is_(None)), J)
    if client_id:
        stmt = stmt.where(J.client_id == client_id)
    if matter_id:
        stmt = stmt.where(J.matter_id == matter_id)
    if status:
        if status not in J.status.type.enums:  # type: ignore[attr-defined]
            raise invalid("Choose a listed state", status="Unknown")
        stmt = stmt.where(J.status == status)
    rows, following = paginate(ctx, stmt, J, J.created_at, cursor, max(1, min(limit, 200)))
    return {"items": rows, "next_cursor": following}


@router.post("/ai/jobs", response_model=AiFull, status_code=201, tags=["ai"])
def create_job(body: AiIn, ctx: Context):
    """Prepare a job and its exact context. Nothing runs or leaves the machine until it is submitted."""
    if body.task not in prompts.TASKS or body.mode not in prompts.MODES:
        raise invalid("Choose a listed task and mode", task="Unknown")
    provider = registry.default_provider(ctx.db, ctx.is_owner) if body.provider == "default" else body.provider
    if provider != "local":
        ctx.require_owner()
    row = m.AiJob(user_id=ctx.user.id, provider=provider, **body.model_dump(exclude={"provider", "source_version_ids", "legal_chunk_ids", "use_search"}))
    ctx.check_refs(row)
    ctx.db.add(row)
    ctx.db.flush()
    runner.build_context(ctx, row, body.source_version_ids, body.use_search, body.legal_chunk_ids)
    ctx.audit("ai.prepared", row, details={"task": row.task, "provider": row.provider})
    ctx.db.commit()
    return _full(ctx, row)


@router.get("/ai/jobs/{id}", response_model=AiFull, tags=["ai"])
def read_job(id: uuid.UUID, ctx: Context):
    return _full(ctx, ctx.get(m.AiJob, id))


class ContextEdit(BaseModel):
    redacted_context: str | None = Field(None, max_length=1_000_000)
    redact: bool | None = None


@router.patch("/ai/jobs/{id}/context", response_model=AiFull, tags=["ai"])
def edit_context(id: uuid.UUID, body: ContextEdit, ctx: Owner, if_match: IfMatch = None):
    """Edit what an external provider would see. Any earlier approval ends."""
    row = ctx.get(m.AiJob, id, lock=True)
    check_version(row, if_match)
    if row.provider == "local" or row.status not in ("draft", "awaiting_approval"):
        raise conflict("wrong_state", "This context can no longer be edited")
    if body.redact is not None and body.redact != row.redact:
        row.redact = body.redact
        runner.refresh(ctx.db, row)
    if body.redacted_context is not None:
        runner.refresh(ctx.db, row, body.redacted_context)
    ctx.audit("ai.context_edited", row, details={"redacted": row.redact})
    ctx.db.commit()
    return _full(ctx, row)


@router.post("/ai/jobs/{id}/submit", response_model=AiFull, status_code=202, tags=["ai"])
def submit(id: uuid.UUID, ctx: Context, if_match: IfMatch = None):
    """Local jobs are queued. External jobs first create an approval for the exact context, then run once approved."""
    row = ctx.get(m.AiJob, id, lock=True)
    check_version(row, if_match)
    if row.provider != "local":
        ctx.require_owner()
    runner.submit(ctx, row)
    ctx.db.commit()
    return _full(ctx, row)


@router.post("/ai/jobs/{id}/cancel", response_model=AiFull, tags=["ai"])
def cancel(id: uuid.UUID, ctx: Context):
    row = ctx.get(m.AiJob, id, lock=True)
    if row.status in ("completed", "failed", "cancelled"):
        raise conflict("already_finished", f"This job is already {row.status}")
    row.status = "cancelled"
    ctx.audit("ai.cancelled", row)
    ctx.db.commit()
    return _full(ctx, row)


@router.get("/ai/jobs/{id}/export", response_model=dict[str, str], tags=["ai"])
def export_context(id: uuid.UUID, ctx: Owner):
    """The approved package, for you to paste into a provider yourself."""
    row = ctx.get(m.AiJob, id)
    if row.provider != "handoff" or row.status != "awaiting_import":
        raise conflict("approval_required", "Approve this context before exporting it")
    ctx.audit("ai.exported", row, details={"context_hash": row.context_hash})
    ctx.db.commit()
    return {"text": runner.export_package(row)}


class ImportIn(BaseModel):
    text: str = Field(min_length=1, max_length=1_000_000)
    provider_name: str = Field(min_length=1, max_length=100)


@router.post("/ai/jobs/{id}/import", response_model=AiFull, tags=["ai"])
def import_reply(id: uuid.UUID, body: ImportIn, ctx: Owner):
    row = ctx.get(m.AiJob, id, lock=True)
    if row.provider != "handoff" or row.status != "awaiting_import":
        raise conflict("wrong_state", "This job is not waiting for a pasted answer")
    runner.accept_reply(ctx.db, row, body.text)
    row.route_reason = f"Pasted by hand from {body.provider_name}"
    ctx.audit("ai.imported", row)
    ctx.db.commit()
    return _full(ctx, row)


class ReviewIn(BaseModel):
    review: Literal["accepted", "rejected"]


@router.post("/ai/jobs/{id}/review", response_model=AiFull, tags=["ai"])
def review(id: uuid.UUID, body: ReviewIn, ctx: Context):
    row = ctx.get(m.AiJob, id)
    out = ctx.db.scalar(select(m.AiOutput).where(m.AiOutput.ai_job_id == id).with_for_update())
    if out is None:
        raise conflict("no_output", "There is no output to review yet")
    out.review, out.reviewer_id, out.reviewed_at = body.review, ctx.user.id, m.now()
    ctx.audit("ai.reviewed", row, details={"review": body.review, "unsupported": out.unsupported_count})
    ctx.db.commit()
    return _full(ctx, row)


class ApplyIn(BaseModel):
    items: list[int] = Field(min_length=1, max_length=100)


@router.post("/ai/jobs/{id}/apply", response_model=dict[str, int], status_code=201, tags=["ai"])
def apply_items(id: uuid.UUID, body: ApplyIn, ctx: Context):
    """Create the ticked suggestions as records. Each keeps a note of where it came from."""
    from ..services.captures import when

    row = ctx.get(m.AiJob, id, lock=True)
    out = ctx.db.scalar(select(m.AiOutput).where(m.AiOutput.ai_job_id == id).with_for_update())
    if out is None or row.client_id is None:
        raise conflict("no_output", "There is nothing to apply")
    refs = {i.reference: i for i in runner.items_for(ctx.db, id)}
    items, made = out.content["items"], 0
    applied = set(out.content.get("applied", []))
    for n in dict.fromkeys(body.items):
        if n < 0 or n >= len(items) or n in applied:
            continue
        x = items[n]
        cited = next((refs[c["ref"]] for c in x["citations"] if c["ref"] in refs), None)
        at = when(x.get("date"))
        new: Any
        if x["type"] == "task":
            new = m.Task(client_id=row.client_id, matter_id=row.matter_id, title=x["text"][:300], due_at=at, owner_id=ctx.user.id, basis=f"AI suggestion, accepted by {ctx.user.display_name}")
        elif x["type"] == "commitment":
            new = m.Commitment(client_id=row.client_id, matter_id=row.matter_id, text=x["text"], due_at=at, source=(cited.label if cited else "AI suggestion")[:300])
        elif x["type"] == "chronology" and row.matter_id and at:
            new = m.ChronologyEvent(client_id=row.client_id, matter_id=row.matter_id, occurred_at=at, precision="day", event_type="document" if cited else "note", text=x["text"],
                                    source_version_id=cited.source_version_id if cited else None, locator=cited.locator if cited else {}, author_id=ctx.user.id)  # fmt: skip
        elif x["type"] == "question" and row.matter_id:
            new = m.MeetingQuestion(client_id=row.client_id, matter_id=row.matter_id, text=x["text"], suggested=True)
        else:
            continue
        ctx.check_refs(new)
        ctx.db.add(new)
        applied.add(n)
        made += 1
    out.content = {**out.content, "applied": sorted(applied)}
    ctx.audit("ai.applied", row, details={"created": made})
    ctx.db.commit()
    return {"created": made}


# --- Models, providers and budget -------------------------------------------------------------------------------
class ProviderOut(BaseModel):
    id: str
    label: str
    configured: bool
    enabled: bool
    ready: bool
    detail: str
    source: Literal["app", "server"] | None = None
    url: str | None = None


@router.get("/ai/providers", response_model=list[ProviderOut], tags=["ai"])
def list_providers(ctx: Context):
    caps = registry.budget(ctx.db)
    names = {x["name"] for x in ollama.installed()} if ollama.available() else set()
    local = bool(names)
    address, source = connections.ollama_url()
    out = [{"id": "local", "label": "Local model", "configured": ollama.available(), "url": address if ctx.is_owner else None, "source": source, "enabled": True, "ready": local,
            "detail": f"{len(names)} model(s) installed" if local else "Ollama is not reachable, or has no models"}]  # fmt: skip
    for pid, label in (("anthropic", "Claude API"), ("openai", "OpenAI API")):
        ok, on, terms = providers.configured(pid), pid in caps["enabled_providers"], pid in caps["terms_verified"]
        out.append({"id": pid, "label": label, "configured": ok, "source": connections.ai_key(pid)[1], "enabled": on, "ready": ok and on and terms,
                    "detail": "Ready. Each job still needs approval" if ok and on and terms else "Needs an API key" if not ok else "Confirm the data-handling terms in Settings" if on else "Switched off"})  # fmt: skip
    out.append({"id": "handoff", "label": "Copy and paste", "configured": True, "enabled": True, "ready": True, "detail": "Export an approved, redacted package and paste the answer back"})
    return out


class KeyIn(BaseModel):
    key: str = Field(min_length=8, max_length=500)


Outside = Literal["anthropic", "openai"]


@router.put("/ai/providers/{provider}/key", status_code=204, tags=["ai"])
def save_key(provider: Outside, body: KeyIn, ctx: Owner) -> None:
    """Checked with the provider, then stored encrypted. It can be replaced or removed, but not read back."""
    connections.save_ai_key(ctx.db, provider, body.key.strip())
    ctx.audit("ai.key_saved", None, details={"provider": provider})
    ctx.db.commit()


@router.delete("/ai/providers/{provider}/key", status_code=204, tags=["ai"])
def remove_key(provider: Outside, ctx: Owner) -> None:
    connections.forget_ai_key(ctx.db, provider)
    ctx.audit("ai.key_removed", None, details={"provider": provider})
    ctx.db.commit()


class LocalIn(BaseModel):
    url: str | None = Field(None, max_length=300, description="Leave out to use the server's own Ollama")


@router.put("/ai/providers/local", status_code=204, tags=["ai"])
def save_local(body: LocalIn, ctx: Owner) -> None:
    connections.save_ollama_url(ctx.db, body.url)
    ctx.audit("ai.local_address_saved", None, details={"url": body.url})
    ctx.db.commit()


class Download(BaseModel):
    job_id: uuid.UUID
    model: str
    status: str
    done: int
    total: int
    error: str | None


class Installed(BaseModel):
    ollama: list[str]
    whisper: list[str]
    speech_model: str
    recording: bool
    downloads: list[Download]


def _recording() -> Path:
    return get_settings().data_dir / "benchmark" / "speech.wav"


@router.get("/ai/models/installed", response_model=Installed, tags=["ai"])
def installed_models(ctx: Owner):
    rows = ctx.db.scalars(select(m.Job).where(m.Job.kind == "ai.install", m.Job.created_at > m.now() - timedelta(days=1)).order_by(m.Job.created_at.desc()).limit(20)).all()
    return {
        "ollama": [x["name"] for x in ollama.installed()], "whisper": install.speech_installed(), "speech_model": registry.speech_model(ctx.db), "recording": _recording().is_file(),
        "downloads": [{"job_id": r.id, "model": r.payload["model"], "status": r.status, "done": r.checkpoint.get("done", 0), "total": r.checkpoint.get("total", 0), "error": r.error} for r in rows],
    }  # fmt: skip


@router.post("/ai/models/{id}/install", status_code=202, tags=["ai"])
def install_model(id: uuid.UUID, ctx: Owner) -> dict[str, str]:
    row = ctx.get(m.AiModel, id, lock=True)
    if not row.licence_accepted:
        raise conflict("licence", "Accept the model's licence first")
    if wrong := install.problem(row.provider, row.name):
        raise conflict("not_installable", wrong)
    if row.provider == "ollama" and not ollama.available():
        raise conflict("local_ai_unavailable", "Ollama is not reachable. Check its address in Settings, AI")
    payload = {"provider": row.provider, "model": row.name}
    job = ctx.db.scalar(select(m.Job).where(m.Job.kind == "ai.install", m.Job.status.in_(("queued", "running")), m.Job.payload == payload).limit(1))
    if job is None:
        job = enqueue(ctx.db, "ai.install", payload, priority="interactive", max_attempts=3)
        ctx.audit("ai.model_download_requested", row, details=payload)
    ctx.db.commit()
    return {"job_id": str(job.id)}


@router.post("/ai/benchmarks/recording", status_code=204, tags=["ai"])
def add_recording(ctx: Owner, file: UploadFile) -> None:
    """A short recording with no client information, used only to measure how fast transcription is."""
    data = file.file.read(50 * 1024 * 1024 + 1)
    if len(data) > 50 * 1024 * 1024:
        raise invalid("The recording is too large", file="Choose a recording under 50 MB")
    if not (data[:4] in (b"RIFF", b"fLaC", b"OggS") or data[:3] == b"ID3" or data[4:8] == b"ftyp"):
        raise invalid("This is not an audio recording", file="Choose a WAV, MP3, M4A, FLAC or OGG recording")
    path = _recording()
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_bytes(data)
    part.replace(path)
    ctx.audit("ai.speech_sample_added", None, details={"size": len(data)})
    ctx.db.commit()


def _model(ctx: Ctx, x: m.AiModel, changes: dict[str, Any] | None = None) -> None:
    ctx.require_owner()
    value = lambda k: (changes or {}).get(k, getattr(x, k))  # noqa: E731
    if value("enabled") and not value("licence_accepted"):
        raise invalid("Accept the model's licence or terms first", licence_accepted="Required")
    if value("enabled") and x.provider in ("anthropic", "openai") and (value("input_price") is None or value("output_price") is None):
        raise invalid("Enter current prices in pounds for each million tokens", input_price="Required", output_price="Required")


MODEL = ["capabilities", "context_tokens", "licence", "licence_accepted", "enabled", "preferred", "input_price", "output_price"]
Resource(m.AiModel, "/ai/models", create=["provider", "name", "quantisation", *MODEL], update=MODEL, filters=["provider", "enabled"], order="name", descending=False, before_create=_model, before_update=_model).install(router)


@router.post("/ai/models/{id}/benchmark", status_code=202, tags=["ai"])
def run_benchmark(id: uuid.UUID, ctx: Owner) -> dict[str, str]:
    row = ctx.get(m.AiModel, id)
    if not row.licence_accepted:
        raise conflict("licence", "Accept the model's licence first")
    if row.provider not in ("ollama", "whisper"):
        raise conflict("not_local", "Only local models are benchmarked")
    job = enqueue(ctx.db, "ai.benchmark", {"provider": row.provider, "model": row.name}, priority="interactive", max_attempts=1)
    ctx.db.commit()
    return {"job_id": str(job.id)}


class BenchmarkReport(BaseModel):
    results: list[BenchmarkOut]  # type: ignore[valid-type]
    live_ready: bool
    live_detail: str
    gpu: dict[str, Any] | None
    compute_type: str


@router.get("/ai/benchmarks", response_model=BenchmarkReport, tags=["ai"])
def benchmarks(ctx: Context):
    ready, detail = benchmark.live_ready(ctx.db)
    info = gpu.status() if get_settings().gpu_enabled else None
    return {"results": ctx.db.scalars(select(m.AiBenchmark).order_by(m.AiBenchmark.created_at.desc()).limit(200)).all(), "live_ready": ready, "live_detail": detail, "gpu": info, "compute_type": gpu.compute_type(info)}


Money = Annotated[Decimal, Field(ge=0, le=100_000, max_digits=10, decimal_places=2)]


class BudgetIn(BaseModel):
    monthly_cap: Money
    per_task_cap: Money
    enabled_providers: list[Literal["anthropic", "openai"]] = []
    terms_verified: list[Literal["anthropic", "openai"]] = []
    default_provider: Literal["local", "anthropic", "openai"] = "local"


class BudgetOut(BudgetIn):
    spent_this_month: Decimal
    jobs_this_month: int


def _budget(ctx: Ctx) -> dict[str, Any]:
    start = m.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    jobs = ctx.db.scalar(select(func.count()).select_from(m.AiRun).where(m.AiRun.created_at >= start, m.AiRun.provider.in_(("anthropic", "openai")))) or 0
    return {**registry.budget(ctx.db), "spent_this_month": registry.spent_this_month(ctx.db), "jobs_this_month": jobs}


@router.get("/ai/budget", response_model=BudgetOut, tags=["ai"])
def read_budget(ctx: Context):
    return _budget(ctx)


@router.put("/ai/budget", response_model=BudgetOut, tags=["ai"])
def write_budget(body: BudgetIn, ctx: Owner):
    chosen = body.default_provider
    if chosen != "local" and (chosen not in body.enabled_providers or chosen not in body.terms_verified):
        raise invalid("To use this provider for new requests, allow it and confirm its data-handling terms", default_provider="Not allowed yet")
    put_setting(ctx.db, "ai_budget", body.model_dump(mode="json"))
    ctx.audit("ai.budget", None, details={"enabled": body.enabled_providers, "monthly_cap": str(body.monthly_cap), "default": chosen})
    ctx.db.commit()
    return _budget(ctx)
