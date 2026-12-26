"""Advice, legal knowledge, documents, settlement, AI, operations."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    ForeignKey,
    Identity,
    Index,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, Editable, Row, choice, client_id, matter_id, now, owned_key, same_client, user_fk
from .core import JURISDICTIONS

AUTHORITY_TYPES = ("legislation", "statutory_code", "guidance", "case_law", "policy", "recommendation")
AI_MODES = (
    "hr_adviser", "investigator", "hearing_assistant", "drafter", "critical_reviewer", "settlement_assistant",
    "legal_researcher", "personal_assistant",
)  # fmt: skip
QUEUES = ("interactive", "gpu", "ingestion", "research", "export", "maintenance")


class Advice(Editable):
    __tablename__ = "advice"
    __table_args__ = (owned_key(), same_client("matter_id", "matters"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    question: Mapped[str] = mapped_column(Text)
    issue: Mapped[str | None] = mapped_column(Text)
    jurisdiction: Mapped[str] = choice("advice_jurisdiction", *JURISDICTIONS, default="england_wales")
    as_at: Mapped[date | None]
    research: Mapped[str | None] = mapped_column(Text)
    policy_references: Mapped[str | None] = mapped_column(Text)
    draft: Mapped[str] = mapped_column(Text, default="")
    approved_text: Mapped[str | None] = mapped_column(Text)
    citations: Mapped[list[Any]] = mapped_column(default=list)
    status: Mapped[str] = choice(
        "advice_status", "question", "research", "draft", "approved", "delivered", "follow_up", "closed", default="question", index=True
    )
    approved_at: Mapped[datetime | None]
    approved_by: Mapped[uuid.UUID | None] = user_fk()
    delivered_at: Mapped[datetime | None]
    follow_up_at: Mapped[datetime | None]
    precedent_status: Mapped[str] = choice("precedent_status", "none", "proposed", "approved", default="none")
    precedent_text: Mapped[str | None] = mapped_column(Text)
    needs_review: Mapped[bool] = mapped_column(default=False)


class ResearchSession(Editable):
    __tablename__ = "research_sessions"
    __table_args__ = (same_client("matter_id", "matters"),)
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    question: Mapped[str] = mapped_column(Text)
    jurisdiction: Mapped[str] = choice("research_jurisdiction", *JURISDICTIONS)
    as_at: Mapped[date]
    status: Mapped[str] = choice("research_status", "open", "searched", "reviewed", default="open")
    results: Mapped[dict[str, Any]] = mapped_column(default=dict)
    unresolved: Mapped[str | None] = mapped_column(Text)
    conclusion: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None]


class LegalSource(Editable):
    __tablename__ = "legal_sources"
    url: Mapped[str] = mapped_column(String(1000), unique=True)
    title: Mapped[str] = mapped_column(String(500))
    publisher: Mapped[str] = mapped_column(String(100))
    authority_type: Mapped[str] = choice("authority_type", *AUTHORITY_TYPES)
    jurisdictions: Mapped[list[str]] = mapped_column(default=list)
    status: Mapped[str] = choice("legal_status", "current", "superseded", "unavailable", "not_retrieved", default="not_retrieved")
    refresh_days: Mapped[int] = mapped_column(default=30)
    last_checked_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(String(500))


class LegalVersion(Row):
    __tablename__ = "legal_versions"
    __table_args__ = (UniqueConstraint("legal_source_id", "number"),)
    legal_source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("legal_sources.id"), index=True)
    number: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text)
    sections: Mapped[list[Any]] = mapped_column(default=list)
    effective_from: Mapped[date | None]
    effective_to: Mapped[date | None]
    commencement_note: Mapped[str | None] = mapped_column(Text)
    retrieved_at: Mapped[datetime] = mapped_column(default=now)
    retrieval: Mapped[str] = choice("legal_retrieval", "fetched", "manual", default="fetched")
    verified_at: Mapped[datetime | None]
    verified_by: Mapped[uuid.UUID | None] = user_fk()


class LegalChunk(Row):
    __tablename__ = "legal_chunks"
    __table_args__ = (Index("ix_legal_chunks_tsv", "tsv", postgresql_using="gin"),)
    legal_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("legal_versions.id"), index=True)
    ordinal: Mapped[int]
    section: Mapped[str | None] = mapped_column(String(300))
    text: Mapped[str] = mapped_column(Text)
    tsv: Mapped[Any] = mapped_column(TSVECTOR, Computed("to_tsvector('english', text)", persisted=True))
    embedding: Mapped[Any | None] = mapped_column(Vector(1024))
    embedding_model: Mapped[str | None] = mapped_column(String(100))


class LegalChange(Editable):
    __tablename__ = "legal_changes"
    legal_source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("legal_sources.id"), index=True)
    from_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("legal_versions.id"))
    to_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("legal_versions.id"))
    diff: Mapped[str] = mapped_column(Text)
    impact: Mapped[list[Any]] = mapped_column(default=list)
    status: Mapped[str] = choice("legal_change_status", "pending", "reviewed", "dismissed", default="pending", index=True)
    review_note: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None]


class StatutoryRate(Editable):
    """Rates are entered by a person with their source. None are seeded (V4)."""

    __tablename__ = "statutory_rates"
    __table_args__ = (UniqueConstraint("name", "jurisdiction", "effective_from"),)
    name: Mapped[str] = choice("rate_name", "weekly_pay_cap", "tax_free_termination_threshold")
    jurisdiction: Mapped[str] = choice("rate_jurisdiction", *JURISDICTIONS)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    effective_from: Mapped[date]
    effective_to: Mapped[date | None]
    source_url: Mapped[str] = mapped_column(String(1000))
    verified_at: Mapped[datetime | None]


class Template(Editable):
    __tablename__ = "templates"
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    name: Mapped[str] = mapped_column(String(300))
    doc_type: Mapped[str] = mapped_column(String(100))
    legal_source_ids: Mapped[list[str]] = mapped_column(default=list)
    needs_review: Mapped[bool] = mapped_column(default=False)


class TemplateVersion(Editable):
    __tablename__ = "template_versions"
    __table_args__ = (UniqueConstraint("template_id", "number"),)
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    template_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("templates.id"), index=True)
    number: Mapped[int]
    content: Mapped[dict[str, Any]] = mapped_column(default=dict)
    docx_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_versions.id"))
    variables: Mapped[list[Any]] = mapped_column(default=list)
    status: Mapped[str] = choice("template_status", "draft", "approved", "retired", default="draft")
    approved_at: Mapped[datetime | None]
    used_at: Mapped[datetime | None]


class Document(Editable):
    __tablename__ = "documents"
    __table_args__ = (owned_key(), same_client("matter_id", "matters"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    title: Mapped[str] = mapped_column(String(300))
    doc_type: Mapped[str] = mapped_column(String(100), default="general")
    status: Mapped[str] = choice("document_status", "draft", "reviewed", "approved", "exported", "published", default="draft", index=True)
    template_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("template_versions.id"))
    imported_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_versions.id"))
    current_number: Mapped[int] = mapped_column(default=0)
    approved_number: Mapped[int | None]
    approved_at: Mapped[datetime | None]
    approved_by: Mapped[uuid.UUID | None] = user_fk()


class DocumentVersion(Row):
    __tablename__ = "document_versions"
    __table_args__ = (UniqueConstraint("document_id", "number"), same_client("document_id", "documents"))
    client_id: Mapped[uuid.UUID] = client_id()
    document_id: Mapped[uuid.UUID] = mapped_column(index=True)
    number: Mapped[int]
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("document_versions.id"))
    content: Mapped[dict[str, Any]] = mapped_column(default=dict)
    variables: Mapped[dict[str, Any]] = mapped_column(default=dict)
    text: Mapped[str] = mapped_column(Text, default="")
    content_hash: Mapped[str] = mapped_column(String(64))
    author_id: Mapped[uuid.UUID | None] = user_fk()
    ai_generated: Mapped[bool] = mapped_column(default=False)
    note: Mapped[str | None] = mapped_column(String(300))


class DocumentExport(Row):
    __tablename__ = "document_exports"
    __table_args__ = (same_client("document_id", "documents"),)
    client_id: Mapped[uuid.UUID] = client_id()
    document_id: Mapped[uuid.UUID] = mapped_column(index=True)
    document_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document_versions.id"))
    format: Mapped[str] = choice("export_format", "docx", "pdf")
    watermark: Mapped[bool] = mapped_column(default=True)
    pointer: Mapped[str] = mapped_column(String(64))
    size: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    published_path: Mapped[str | None] = mapped_column(String(1000))


class Settlement(Editable):
    __tablename__ = "settlements"
    __table_args__ = (owned_key(), same_client("matter_id", "matters"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    employee_name: Mapped[str] = mapped_column(String(200))
    jurisdiction: Mapped[str] = choice("settlement_jurisdiction", *JURISDICTIONS, default="england_wales")
    status: Mapped[str] = choice("settlement_status", "draft", "calculated", "under_review", "approved", default="draft")
    inputs: Mapped[dict[str, Any]] = mapped_column(default=dict)
    confidentiality: Mapped[str | None] = mapped_column(Text)
    adviser_name: Mapped[str | None] = mapped_column(String(200))
    adviser_firm: Mapped[str | None] = mapped_column(String(200))
    adviser_insurance_confirmed: Mapped[bool] = mapped_column(default=False)
    tax_reviewed_at: Mapped[datetime | None]
    tax_reviewer: Mapped[str | None] = mapped_column(String(200))
    legal_reviewed_at: Mapped[datetime | None]
    legal_reviewer: Mapped[str | None] = mapped_column(String(200))
    approved_at: Mapped[datetime | None]
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))


class SettlementTerm(Editable):
    __tablename__ = "settlement_terms"
    __table_args__ = (same_client("settlement_id", "settlements"),)
    client_id: Mapped[uuid.UUID] = client_id()
    settlement_id: Mapped[uuid.UUID] = mapped_column(index=True)
    category: Mapped[str] = choice(
        "term_category", "notice", "holiday", "salary", "bonus", "redundancy", "compensation", "benefit", "legal_fees", "non_financial"
    )
    description: Mapped[str] = mapped_column(Text)
    basis: Mapped[str] = choice("term_basis", "contractual", "statutory", "discretionary")
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    tax_treatment: Mapped[str] = choice("tax_treatment", "taxable", "potentially_exempt", "review_required", default="review_required")
    status: Mapped[str] = choice("term_status", "proposed", "agreed", "rejected", default="proposed")


class SettlementCalculation(Row):
    __tablename__ = "settlement_calculations"
    __table_args__ = (same_client("settlement_id", "settlements"),)
    client_id: Mapped[uuid.UUID] = client_id()
    settlement_id: Mapped[uuid.UUID] = mapped_column(index=True)
    calculation_version: Mapped[str] = mapped_column(String(20))
    inputs: Mapped[dict[str, Any]] = mapped_column(default=dict)
    lines: Mapped[list[Any]] = mapped_column(default=list)
    assumptions: Mapped[list[str]] = mapped_column(default=list)
    flags: Mapped[list[str]] = mapped_column(default=list)
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    input_hash: Mapped[str] = mapped_column(String(64))


class NegotiationEntry(Row):
    __tablename__ = "negotiation_entries"
    __table_args__ = (same_client("settlement_id", "settlements"),)
    client_id: Mapped[uuid.UUID] = client_id()
    settlement_id: Mapped[uuid.UUID] = mapped_column(index=True)
    occurred_at: Mapped[datetime]
    party: Mapped[str] = choice("negotiation_party", "employer", "employee", "adviser")
    text: Mapped[str] = mapped_column(Text)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    without_prejudice: Mapped[bool] = mapped_column(default=True)


class AiModel(Editable):
    __tablename__ = "ai_models"
    __table_args__ = (UniqueConstraint("provider", "name"),)
    provider: Mapped[str] = choice("ai_provider", "ollama", "whisper", "anthropic", "openai")
    name: Mapped[str] = mapped_column(String(200))
    capabilities: Mapped[list[str]] = mapped_column(default=list)
    quantisation: Mapped[str | None] = mapped_column(String(40))
    context_tokens: Mapped[int] = mapped_column(default=4096)
    vram_mib: Mapped[int | None]
    licence: Mapped[str | None] = mapped_column(String(200))
    licence_accepted: Mapped[bool] = mapped_column(default=False)
    enabled: Mapped[bool] = mapped_column(default=False)
    preferred: Mapped[bool] = mapped_column(default=False)
    input_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    output_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))


class AiBenchmark(Row):
    __tablename__ = "ai_benchmarks"
    model: Mapped[str] = mapped_column(String(200), index=True)
    task: Mapped[str] = choice("benchmark_task", "classification", "extraction", "citation", "embedding", "transcription")
    hardware: Mapped[dict[str, Any]] = mapped_column(default=dict)
    metrics: Mapped[dict[str, Any]] = mapped_column(default=dict)
    passed: Mapped[bool] = mapped_column(default=False)


class AiJob(Editable):
    __tablename__ = "ai_jobs"
    __table_args__ = (owned_key(), same_client("matter_id", "matters"))
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    user_id: Mapped[uuid.UUID] = user_fk(False)
    task: Mapped[str] = mapped_column(String(60))
    mode: Mapped[str] = choice("ai_mode", *AI_MODES, default="hr_adviser")
    instruction: Mapped[str] = mapped_column(Text, default="")
    provider: Mapped[str] = choice("ai_job_provider", "local", "anthropic", "openai", "handoff", default="local")
    status: Mapped[str] = choice(
        "ai_job_status", "draft", "awaiting_approval", "queued", "running", "completed", "failed", "cancelled",
        "awaiting_import", default="draft", index=True,
    )  # fmt: skip
    comprehensive: Mapped[bool] = mapped_column(default=False)
    sensitivity: Mapped[str] = choice("ai_sensitivity", "general", "confidential", "special_category", default="confidential")
    estimated_tokens: Mapped[int] = mapped_column(default=0)
    estimated_cost: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal(0))
    cost_cap: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    redaction_map: Mapped[bytes | None] = mapped_column(LargeBinary)
    redacted_context: Mapped[str | None] = mapped_column(Text)
    redact: Mapped[bool] = mapped_column(default=True)
    context_hash: Mapped[str | None] = mapped_column(String(64))
    approval_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("approvals.id"))
    target: Mapped[dict[str, Any]] = mapped_column(default=dict)
    omitted: Mapped[list[Any]] = mapped_column(default=list)
    error: Mapped[str | None] = mapped_column(String(500))
    route_reason: Mapped[str | None] = mapped_column(String(500))


class AiRun(Row):
    __tablename__ = "ai_runs"
    ai_job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_jobs.id"), index=True)
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(200))
    prompt_version: Mapped[str] = mapped_column(String(60))
    prompt_hash: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cost: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal(0))
    latency_ms: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = choice("ai_run_status", "succeeded", "failed", default="succeeded")
    error: Mapped[str | None] = mapped_column(String(500))


class AiContextItem(Row):
    __tablename__ = "ai_context_items"
    ai_job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_jobs.id"), index=True)
    reference: Mapped[str] = mapped_column(String(10))
    source_chunk_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_chunks.id", ondelete="SET NULL"))
    source_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_versions.id"))
    legal_chunk_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("legal_chunks.id", ondelete="SET NULL"))
    label: Mapped[str] = mapped_column(String(600))
    locator: Mapped[dict[str, Any]] = mapped_column(default=dict)
    text: Mapped[str] = mapped_column(Text)


class AiOutput(Editable):
    __tablename__ = "ai_outputs"
    ai_job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_jobs.id"), unique=True)
    content: Mapped[dict[str, Any]] = mapped_column(default=dict)
    unsupported_count: Mapped[int] = mapped_column(default=0)
    warnings: Mapped[list[str]] = mapped_column(default=list)
    review: Mapped[str] = choice("ai_review", "pending", "accepted", "rejected", default="pending")
    reviewer_id: Mapped[uuid.UUID | None] = user_fk()
    reviewed_at: Mapped[datetime | None]


class Approval(Editable):
    __tablename__ = "approvals"
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    action: Mapped[str] = mapped_column(String(60))
    target_id: Mapped[str] = mapped_column(String(100), index=True)
    summary: Mapped[dict[str, Any]] = mapped_column(default=dict)
    payload_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = choice("approval_status", "pending", "approved", "rejected", "used", "expired", default="pending", index=True)
    requested_by: Mapped[uuid.UUID | None] = user_fk()
    approver_id: Mapped[uuid.UUID | None] = user_fk()
    decided_at: Mapped[datetime | None]
    expires_at: Mapped[datetime]


class Outbox(Row):
    __tablename__ = "outbox"
    topic: Mapped[str] = mapped_column(String(60))
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    state: Mapped[str] = choice("outbox_state", "pending", "delivered", "uncertain", "failed", default="pending", index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    delivered_at: Mapped[datetime | None]


class AuditEvent(Base):
    __tablename__ = "audit_events"
    seq: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now, index=True)
    actor_id: Mapped[uuid.UUID | None]
    client_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    event: Mapped[str] = mapped_column(String(80), index=True)
    target_type: Mapped[str | None] = mapped_column(String(60))
    target_id: Mapped[str | None] = mapped_column(String(100), index=True)
    request_id: Mapped[str | None] = mapped_column(String(40))
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)
    previous_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class Job(Editable):
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_claim", "queue", "status", "priority", "run_after"),)
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    kind: Mapped[str] = mapped_column(String(60), index=True)
    queue: Mapped[str] = choice("job_queue", *QUEUES)
    priority: Mapped[int] = mapped_column(default=50)
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    checkpoint: Mapped[dict[str, Any]] = mapped_column(default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = choice("job_status", "queued", "running", "succeeded", "failed", "dead", "cancelled", default="queued", index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int] = mapped_column(default=5)
    run_after: Mapped[datetime] = mapped_column(default=now)
    started_at: Mapped[datetime | None]
    heartbeat_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    error: Mapped[str | None] = mapped_column(String(500))
    idempotency_key: Mapped[str | None] = mapped_column(String(200), unique=True)


class IdempotencyKey(Base):
    """The stored reply to a request that carried an Idempotency-Key, so a repeat returns it instead of acting twice."""

    __tablename__ = "idempotency_keys"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[int | None]
    reply: Mapped[bytes | None] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(default=now, index=True)


class LiveEvent(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now, index=True)
    client_id: Mapped[uuid.UUID | None]
    matter_id: Mapped[uuid.UUID | None]
    topic: Mapped[str] = mapped_column(String(60))
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)


class GpuLease(Base):
    __tablename__ = "gpu_leases"
    name: Mapped[str] = mapped_column(String(20), primary_key=True)
    holder: Mapped[str | None] = mapped_column(String(100))
    workload: Mapped[str | None] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(200))
    token: Mapped[int] = mapped_column(BigInteger, default=0)
    acquired_at: Mapped[datetime | None]
    expires_at: Mapped[datetime | None]


class ScheduleRun(Row):
    __tablename__ = "schedule_runs"
    __table_args__ = (UniqueConstraint("schedule", "occurrence"),)
    schedule: Mapped[str] = mapped_column(String(60))
    occurrence: Mapped[str] = mapped_column(String(40))
    job_id: Mapped[uuid.UUID | None]


class CpdEntry(Editable):
    __tablename__ = "cpd_entries"
    user_id: Mapped[uuid.UUID] = user_fk(False, index=True)
    occurred_on: Mapped[date]
    title: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = choice("cpd_kind", "learning", "experience", "study_suggestion", default="learning")
    objective: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, default="")
    reflection: Mapped[str | None] = mapped_column(Text)
    minutes: Mapped[int] = mapped_column(default=0)
    anonymisation: Mapped[str] = choice("anonymisation", "not_reviewed", "flagged", "confirmed", default="not_reviewed")
    anonymisation_flags: Mapped[list[str]] = mapped_column(default=list)
    status: Mapped[str] = choice("cpd_status", "draft", "approved", default="draft")


class KnowledgeNote(Editable):
    __tablename__ = "knowledge_notes"
    __table_args__ = (same_client("matter_id", "matters"),)
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(default=list)


class Notification(Row):
    __tablename__ = "notifications"
    user_id: Mapped[uuid.UUID] = user_fk(False, index=True)
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    kind: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(300))
    link: Mapped[str | None] = mapped_column(String(500))
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)
    read_at: Mapped[datetime | None]


class Capture(Editable):
    """Quick capture by text or voice. Suggestions are applied only after approval."""

    __tablename__ = "captures"
    __table_args__ = (same_client("matter_id", "matters"),)
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    user_id: Mapped[uuid.UUID] = user_fk(False)
    text: Mapped[str] = mapped_column(Text, default="")
    audio_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_versions.id"))
    suggestions: Mapped[list[Any]] = mapped_column(default=list)
    status: Mapped[str] = choice("capture_status", "new", "transcribing", "suggested", "applied", "dismissed", default="new")


class Report(Row):
    __tablename__ = "reports"
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    user_id: Mapped[uuid.UUID | None] = user_fk()
    kind: Mapped[str] = choice("report_kind", "morning_digest", "weekly_review", "client_activity", "client_briefing", "tomorrow_packs")
    period_start: Mapped[date]
    period_end: Mapped[date]
    content: Mapped[dict[str, Any]] = mapped_column(default=dict)


class RetentionRule(Editable):
    __tablename__ = "retention_rules"
    category: Mapped[str] = choice("retention_category", "recording", "transcript", "email", "document", "closed_matter", "temp_export")
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    days: Mapped[int]
    basis: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(default=False)
    __table_args__ = (CheckConstraint("days > 0", name="positive"), UniqueConstraint("category", "client_id", postgresql_nulls_not_distinct=True))


class LegalHold(Editable):
    __tablename__ = "legal_holds"
    __table_args__ = (same_client("matter_id", "matters"),)
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    reason: Mapped[str] = mapped_column(Text)
    released_at: Mapped[datetime | None]
    release_reason: Mapped[str | None] = mapped_column(Text)


class PurgeRun(Row):
    __tablename__ = "purge_runs"
    approval_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("approvals.id"))
    manifest: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = choice("purge_status", "previewed", "completed", "failed", default="previewed")
    completed_at: Mapped[datetime | None]


class BackupRun(Row):
    __tablename__ = "backup_runs"
    kind: Mapped[str] = choice("backup_kind", "backup", "restore_drill")
    status: Mapped[str] = choice("backup_status", "running", "succeeded", "failed", default="running")
    filename: Mapped[str | None] = mapped_column(String(300))
    sha256: Mapped[str | None] = mapped_column(String(64))
    size: Mapped[int | None] = mapped_column(BigInteger)
    offhost: Mapped[bool] = mapped_column(default=False)
    verification: Mapped[dict[str, Any]] = mapped_column(default=dict)
    error: Mapped[str | None] = mapped_column(String(500))
    finished_at: Mapped[datetime | None]
