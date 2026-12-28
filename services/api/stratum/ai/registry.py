"""Model candidates. Nothing is downloaded or enabled until a person accepts its licence."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from .. import models as m
from ..config import get_settings
from ..errors import ApiError, conflict
from ..jobs import Permanent
from . import ollama, providers

# VRAM is left empty: it is measured on the host by the benchmark, not assumed.
CANDIDATES: list[dict[str, Any]] = [
    {"provider": "ollama", "name": "qwen2.5:7b", "capabilities": ["chat"], "context_tokens": 8192, "licence": "Apache-2.0", "quantisation": "Q4_K_M"},
    {"provider": "ollama", "name": "qwen3:8b", "capabilities": ["chat"], "context_tokens": 8192, "licence": "Apache-2.0", "quantisation": "Q4_K_M"},
    {"provider": "ollama", "name": "llama3.1:8b", "capabilities": ["chat"], "context_tokens": 8192, "licence": "Llama 3.1 Community Licence", "quantisation": "Q4_K_M"},
    {"provider": "ollama", "name": "gemma3:4b", "capabilities": ["chat"], "context_tokens": 8192, "licence": "Gemma Terms of Use", "quantisation": "Q4_K_M"},
    {"provider": "ollama", "name": "qwen2.5:3b", "capabilities": ["chat"], "context_tokens": 8192, "licence": "Qwen Research Licence (non-commercial: check before use)", "quantisation": "Q4_K_M"},
    {"provider": "ollama", "name": "qwen2.5-coder:7b", "capabilities": ["chat"], "context_tokens": 8192, "licence": "Apache-2.0", "quantisation": "Q4_K_M"},
    {"provider": "ollama", "name": "qwen2.5-coder:3b", "capabilities": ["chat"], "context_tokens": 8192, "licence": "Qwen Research Licence (non-commercial: check before use)", "quantisation": "Q4_K_M"},
    {"provider": "ollama", "name": "qwen2.5:14b", "capabilities": ["chat", "overnight"], "context_tokens": 8192, "licence": "Apache-2.0", "quantisation": "Q4_K_M"},
    {"provider": "ollama", "name": "bge-m3", "capabilities": ["embedding"], "context_tokens": 8192, "licence": "MIT", "quantisation": "F16"},
    {"provider": "whisper", "name": "small", "capabilities": ["transcription", "live"], "context_tokens": 0, "licence": "MIT", "quantisation": "int8"},
    {"provider": "whisper", "name": "medium", "capabilities": ["transcription"], "context_tokens": 0, "licence": "MIT", "quantisation": "int8"},
]  # fmt: skip


def seed(db: Session) -> None:
    have = {(r.provider, r.name) for r in db.scalars(select(m.AiModel))}
    db.add_all(m.AiModel(**c) for c in CANDIDATES if (c["provider"], c["name"]) not in have)


def choose_local(db: Session, needed_tokens: int) -> tuple[m.AiModel, str]:
    if not ollama.available():
        raise ApiError(503, "local_ai_unavailable", "The local AI service is not reachable. Check Ollama in Settings")
    rows = [
        r for r in db.scalars(select(m.AiModel).where(m.AiModel.provider == "ollama", m.AiModel.enabled, m.AiModel.licence_accepted, m.AiModel.archived_at.is_(None)))
        if "chat" in r.capabilities and ollama.has_model(r.name)
    ]  # fmt: skip
    if not rows:
        raise ApiError(409, "no_local_model", "No local model is ready. Accept a licence, install the model and enable it in Settings")
    passed = {
        b.model: b.metrics.get("latency_ms", 10**9)
        for b in db.scalars(select(m.AiBenchmark).where(m.AiBenchmark.task == "citation", m.AiBenchmark.passed).order_by(m.AiBenchmark.created_at))
    }
    best = min(rows, key=lambda r: (r.context_tokens < needed_tokens, not r.preferred, r.name not in passed, passed.get(r.name, 10**9), r.name))
    why = "preferred in Settings" if best.preferred else "fastest model that passed the citation benchmark" if best.name in passed else "enabled, not yet benchmarked on this machine"
    return best, f"{best.name}: {why}"


def speech_model(db: Session) -> str:
    """The speech model marked “Use first” in Settings, or the server's own choice."""
    row = db.scalar(select(m.AiModel).where(m.AiModel.provider == "whisper", m.AiModel.enabled, m.AiModel.preferred, m.AiModel.licence_accepted, m.AiModel.archived_at.is_(None)).order_by(m.AiModel.updated_at.desc()).limit(1))
    return row.name if row else get_settings().whisper_model


def budget(db: Session) -> dict[str, Any]:
    row = db.get(m.Setting, "ai_budget")
    base = {"monthly_cap": "0.00", "per_task_cap": "0.00", "enabled_providers": [], "terms_verified": [], "default_provider": "local"}
    return {**base, **(row.value if row else {})}


def default_provider(db: Session, owner: bool) -> str:
    """Where the AI buttons send their work. Only the owner may use an outside provider, so other people keep the local model."""
    return budget(db)["default_provider"] if owner else "local"


def spent_this_month(db: Session) -> Decimal:
    start = m.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return db.scalar(select(func.coalesce(func.sum(m.AiRun.cost), 0)).where(m.AiRun.created_at >= start)) or Decimal(0)


def external_model(db: Session, provider: str) -> m.AiModel:
    if provider not in budget(db)["enabled_providers"]:
        raise conflict("provider_disabled", "This provider is switched off in Settings")
    if provider not in budget(db)["terms_verified"]:
        raise conflict("terms_not_verified", "Confirm this provider's data-handling terms in Settings first")
    if not providers.configured(provider):
        raise conflict("provider_not_configured", "No API key is configured for this provider")
    row = db.scalar(select(m.AiModel).where(m.AiModel.provider == provider, m.AiModel.enabled, m.AiModel.archived_at.is_(None)).order_by(m.AiModel.preferred.desc(), m.AiModel.name).limit(1))
    if row is None:
        raise conflict("no_model", "Add and enable a model for this provider in Settings")
    return row


def _task_cap(caps: dict[str, Any], job: m.AiJob) -> Decimal:
    return min([Decimal(caps["per_task_cap"])] + ([job.cost_cap] if job.cost_cap is not None else []))


def room_for(db: Session, job: m.AiJob) -> Decimal:
    """What a request may set aside for a long answer. Several are often prepared together, so none may hold much of the month."""
    caps = budget(db)
    return min(_task_cap(caps, job), (Decimal(caps["monthly_cap"]) - spent_this_month(db)) / 10)


def check_budget(db: Session, job: m.AiJob, estimate: Decimal) -> None:
    """Hard caps, using the worst-case cost. Queued jobs count as already spent."""
    db.execute(text("SELECT pg_advisory_xact_lock(7204)"))
    caps = budget(db)
    per_task = _task_cap(caps, job)
    if estimate > per_task:
        raise conflict("over_task_cap", f"This could cost up to £{estimate:.4f}. The cap for one task is £{per_task:.2f}")
    reserved = db.scalar(
        select(func.coalesce(func.sum(m.AiJob.estimated_cost), 0)).where(m.AiJob.provider.in_(("anthropic", "openai")), m.AiJob.status.in_(("queued", "running")), m.AiJob.id != job.id)
    ) or Decimal(0)
    if spent_this_month(db) + reserved + estimate > Decimal(caps["monthly_cap"]):
        raise conflict("over_monthly_cap", f"This would exceed the monthly cap of £{Decimal(caps['monthly_cap']):.2f}")


def permanent(exc: ApiError) -> Permanent:
    return Permanent(exc.message)
