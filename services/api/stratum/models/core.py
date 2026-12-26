"""Identity, clients, matters, work management."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import (
    Base,
    Editable,
    Row,
    choice,
    client_id,
    matter_id,
    matter_key,
    now,
    owned_key,
    same_client,
    same_matter,
    user_fk,
)

JURISDICTIONS = ("england_wales", "scotland", "northern_ireland")
MATTER_TYPES = ("advisory", "er_case", "assignment", "retained")
SUBTYPES = (
    "general", "disciplinary", "grievance", "absence", "capability", "probation", "flexible_working", "redundancy",
    "tupe", "settlement", "mediation", "tribunal_support", "investigation", "hearing", "appeal", "retained",
)  # fmt: skip


class User(Editable):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(320), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = choice("user_role", "owner", "member", "readonly", default="member")
    is_active: Mapped[bool] = mapped_column(default=True)
    mfa_secret: Mapped[bytes | None] = mapped_column(LargeBinary)
    mfa_enabled: Mapped[bool] = mapped_column(default=False)
    mfa_last_step: Mapped[int | None]
    recovery_codes: Mapped[list[str]] = mapped_column(default=list)
    failed_logins: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None]
    preferences: Mapped[dict[str, Any]] = mapped_column(default=dict)


class ClientAccess(Row):
    """Grants a non-owner access to a whole client, or to one matter when ``matter_id`` is set."""

    __tablename__ = "client_access"
    __table_args__ = (UniqueConstraint("user_id", "client_id", "matter_id"), same_client("matter_id", "matters"))
    user_id: Mapped[uuid.UUID] = user_fk(False, index=True)
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()


class UserSession(Row):
    __tablename__ = "sessions"
    user_id: Mapped[uuid.UUID] = user_fk(False, index=True)
    kind: Mapped[str] = choice("session_kind", "web", "desktop", default="web")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    refresh_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    csrf_token: Mapped[str | None] = mapped_column(String(64))
    mfa_verified_at: Mapped[datetime | None]
    last_seen_at: Mapped[datetime] = mapped_column(default=now)
    expires_at: Mapped[datetime]
    refresh_expires_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    device_name: Mapped[str | None] = mapped_column(String(200))
    user_agent: Mapped[str | None] = mapped_column(String(400))


class DeviceLogin(Row):
    __tablename__ = "device_logins"
    device_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_code: Mapped[str] = mapped_column(String(12), unique=True)
    device_name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = choice("device_login_status", "pending", "approved", "denied", "used", default="pending")
    user_id: Mapped[uuid.UUID | None] = user_fk()
    expires_at: Mapped[datetime]


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(default=dict)
    updated_at: Mapped[datetime] = mapped_column(default=now, onupdate=now)


class Client(Editable):
    __tablename__ = "clients"
    name: Mapped[str] = mapped_column(String(200), unique=True)
    status: Mapped[str] = choice("client_status", "prospect", "active", "historical", default="active", index=True)
    sector: Mapped[str | None] = mapped_column(String(200))
    structure: Mapped[str | None] = mapped_column(Text)
    commercial_scope: Mapped[str | None] = mapped_column(Text)
    communication_preferences: Mapped[str | None] = mapped_column(Text)
    recurring_meetings: Mapped[str | None] = mapped_column(Text)
    jurisdiction: Mapped[str] = choice("client_jurisdiction", *JURISDICTIONS, default="england_wales")
    email_domains: Mapped[list[str]] = mapped_column(default=list)
    notes: Mapped[str | None] = mapped_column(Text)
    synthetic: Mapped[bool] = mapped_column(default=True)


class ClientFolderRoot(Editable):
    __tablename__ = "client_folder_roots"
    __table_args__ = (UniqueConstraint("provider", "path"),)
    client_id: Mapped[uuid.UUID] = client_id()
    provider: Mapped[str] = choice("root_provider", "dropbox", default="dropbox")
    path: Mapped[str] = mapped_column(String(1000))
    external_id: Mapped[str | None] = mapped_column(String(300))
    writeback_allowed: Mapped[bool] = mapped_column(default=False)


class Contact(Editable):
    __tablename__ = "contacts"
    __table_args__ = (owned_key(),)
    client_id: Mapped[uuid.UUID] = client_id()
    name: Mapped[str] = mapped_column(String(200))
    role_title: Mapped[str | None] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320), index=True)
    phone: Mapped[str | None] = mapped_column(String(50))
    is_primary: Mapped[bool] = mapped_column(default=False)
    notes: Mapped[str | None] = mapped_column(Text)


class ClientRelationship(Editable):
    __tablename__ = "client_relationships"
    __table_args__ = (
        same_client("contact_id", "contacts"),
        same_client("related_contact_id", "contacts"),
        CheckConstraint("contact_id <> related_contact_id", name="not_self"),
    )
    client_id: Mapped[uuid.UUID] = client_id()
    contact_id: Mapped[uuid.UUID]
    related_contact_id: Mapped[uuid.UUID]
    kind: Mapped[str] = choice("relationship_kind", "reports_to", "deputises_for", "advises", "other", default="reports_to")
    notes: Mapped[str | None] = mapped_column(Text)


class WorkflowDefinition(Editable):
    """Configurable stages. ``subtype`` '*' applies to every subtype without its own definition."""

    __tablename__ = "workflow_definitions"
    __table_args__ = (UniqueConstraint("matter_type", "subtype"),)
    matter_type: Mapped[str] = choice("workflow_matter_type", *MATTER_TYPES)
    subtype: Mapped[str] = mapped_column(String(40), default="*")
    stages: Mapped[list[Any]] = mapped_column(default=list)


class Matter(Editable):
    __tablename__ = "matters"
    __table_args__ = (owned_key(),)
    client_id: Mapped[uuid.UUID] = client_id()
    reference: Mapped[str] = mapped_column(String(30), unique=True)
    type: Mapped[str] = choice("matter_type", *MATTER_TYPES, index=True)
    subtype: Mapped[str] = choice("matter_subtype", *SUBTYPES, default="general")
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = choice("matter_status", "open", "on_hold", "closed", default="open", index=True)
    stage: Mapped[str] = mapped_column(String(60))
    role: Mapped[str | None] = mapped_column(String(100))
    jurisdiction: Mapped[str] = choice("matter_jurisdiction", *JURISDICTIONS, default="england_wales")
    opened_at: Mapped[datetime] = mapped_column(default=now)
    closed_at: Mapped[datetime | None]
    owner_id: Mapped[uuid.UUID | None] = user_fk()
    next_action: Mapped[str | None] = mapped_column(String(500))
    next_action_due: Mapped[datetime | None]
    handover_notes: Mapped[str | None] = mapped_column(Text)
    converted_from: Mapped[str | None] = mapped_column(String(40))


class MatterStageHistory(Row):
    __tablename__ = "matter_stage_history"
    __table_args__ = (same_client("matter_id", "matters"),)
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    change: Mapped[str] = choice("stage_change", "stage", "status", "convert", "handover", default="stage")
    from_value: Mapped[str | None] = mapped_column(String(100))
    to_value: Mapped[str | None] = mapped_column(String(100))
    reason: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[uuid.UUID | None] = user_fk()


class Participant(Editable):
    __tablename__ = "participants"
    __table_args__ = (same_client("matter_id", "matters"), same_client("contact_id", "contacts"), matter_key(), owned_key())
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    contact_id: Mapped[uuid.UUID | None]
    name: Mapped[str] = mapped_column(String(200))
    pseudonym: Mapped[str | None] = mapped_column(String(100))
    role: Mapped[str] = choice(
        "participant_role", "subject", "complainant", "witness", "manager", "investigator", "hearing_chair",
        "appeal_chair", "companion", "note_taker", "adviser", "other", default="other",
    )  # fmt: skip
    adjustments: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)


class Assignment(Editable):
    """Independent appointment. An investigator role can never record a sanction (V8)."""

    __tablename__ = "assignments"
    __table_args__ = (same_client("matter_id", "matters"), UniqueConstraint("matter_id"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    role: Mapped[str] = choice("assignment_role", "investigator", "hearing_chair", "appeal_chair", "mediator", default="investigator")
    appointed_by: Mapped[str | None] = mapped_column(String(200))
    terms_of_reference: Mapped[str | None] = mapped_column(Text)
    in_scope: Mapped[str | None] = mapped_column(Text)
    out_of_scope: Mapped[str | None] = mapped_column(Text)
    conflict_status: Mapped[str] = choice("conflict_status", "not_checked", "clear", "declared", "resolved", default="not_checked")
    conflict_details: Mapped[str | None] = mapped_column(Text)
    conflict_checked_at: Mapped[datetime | None]
    terms_approved_at: Mapped[datetime | None]
    plan: Mapped[str | None] = mapped_column(Text)
    script: Mapped[str | None] = mapped_column(Text)
    deliverables: Mapped[str | None] = mapped_column(Text)
    handover: Mapped[str | None] = mapped_column(Text)
    handover_approved_at: Mapped[datetime | None]
    due_at: Mapped[datetime | None]


class Allegation(Editable):
    __tablename__ = "allegations"
    __table_args__ = (same_client("matter_id", "matters"), matter_key(), owned_key(), UniqueConstraint("matter_id", "number"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    number: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    policy_reference: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = choice("allegation_status", "open", "under_review", "found", "withdrawn", default="open")


class Task(Editable):
    __tablename__ = "tasks"
    __table_args__ = (
        same_client("matter_id", "matters"),
        CheckConstraint("matter_id IS NULL OR client_id IS NOT NULL", name="matter_has_client"),
    )
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    title: Mapped[str] = mapped_column(String(300))
    details: Mapped[str | None] = mapped_column(Text)
    owner_id: Mapped[uuid.UUID | None] = user_fk(index=True)
    due_at: Mapped[datetime | None] = mapped_column(index=True)
    reminder_at: Mapped[datetime | None] = mapped_column(index=True)
    priority: Mapped[str] = choice("task_priority", "low", "normal", "high", "urgent", default="normal")
    state: Mapped[str] = choice("task_state", "open", "waiting", "done", "cancelled", default="open", index=True)
    waiting_for: Mapped[str | None] = mapped_column(String(300))
    depends_on_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"), index=True)
    basis: Mapped[str | None] = mapped_column(String(300))
    completed_at: Mapped[datetime | None]


class Deadline(Editable):
    __tablename__ = "deadlines"
    __table_args__ = (same_client("matter_id", "matters"),)
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    title: Mapped[str] = mapped_column(String(300))
    due_at: Mapped[datetime] = mapped_column(index=True)
    reminder_at: Mapped[datetime | None] = mapped_column(index=True)
    basis: Mapped[str] = choice("deadline_basis", "statutory", "policy", "agreed", default="agreed")
    jurisdiction: Mapped[str | None] = choice("deadline_jurisdiction", *JURISDICTIONS, nullable=True)
    source: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(String(1000))
    verified_at: Mapped[datetime | None]
    verified_by: Mapped[uuid.UUID | None] = user_fk()
    override_reason: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = choice("deadline_state", "open", "met", "missed", "cancelled", default="open", index=True)
    completed_at: Mapped[datetime | None]


class Commitment(Editable):
    __tablename__ = "commitments"
    __table_args__ = (same_client("matter_id", "matters"),)
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    direction: Mapped[str] = choice("commitment_direction", "ours", "theirs", default="ours")
    text: Mapped[str] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(500))
    due_at: Mapped[datetime | None] = mapped_column(index=True)
    state: Mapped[str] = choice("commitment_state", "open", "done", "cancelled", default="open", index=True)
    completed_at: Mapped[datetime | None]


class ChronologyEvent(Row):
    """Append-only. A correction is a new row whose ``supersedes_id`` points at the old one."""

    __tablename__ = "chronology_events"
    __table_args__ = (
        same_client("matter_id", "matters"), same_client("source_version_id", "source_versions"),
        matter_key(), same_matter("supersedes_id", "chronology_events"), UniqueConstraint("supersedes_id"),
        Index("ix_chronology_matter_time", "matter_id", "occurred_at"),
    )  # fmt: skip
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    occurred_at: Mapped[datetime]
    precision: Mapped[str] = choice("event_precision", "exact", "day", "approximate", default="exact")
    recorded_at: Mapped[datetime] = mapped_column(default=now)
    event_type: Mapped[str] = choice(
        "chronology_type", "event", "email", "meeting", "document", "call", "decision", "allegation", "note", default="event"
    )
    text: Mapped[str] = mapped_column(Text)
    source_version_id: Mapped[uuid.UUID | None]
    locator: Mapped[dict[str, Any]] = mapped_column(default=dict)
    verification: Mapped[str] = choice("chronology_verification", "unverified", "verified", "disputed", default="unverified")
    supersedes_id: Mapped[uuid.UUID | None]
    correction_reason: Mapped[str | None] = mapped_column(Text)
    author_id: Mapped[uuid.UUID | None] = user_fk()


class TimeEntry(Editable):
    __tablename__ = "time_entries"
    __table_args__ = (
        same_client("matter_id", "matters"),
        CheckConstraint("seconds > 0", name="positive"),
        CheckConstraint("ends_at > starts_at", name="ordered"),
    )
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    user_id: Mapped[uuid.UUID] = user_fk(False, index=True)
    starts_at: Mapped[datetime] = mapped_column(index=True)
    ends_at: Mapped[datetime]
    seconds: Mapped[int]
    chargeable: Mapped[bool] = mapped_column(default=True)
    category: Mapped[str] = choice(
        "time_category", "advice", "research", "meeting", "preparation", "drafting", "email", "travel", "admin", default="advice"
    )
    description: Mapped[str] = mapped_column(Text, default="")
    origin: Mapped[str] = choice("time_origin", "manual", "timer", "suggested", default="manual")
    origin_ref: Mapped[str | None] = mapped_column(String(200), unique=True)
    status: Mapped[str] = choice("time_status", "suggested", "approved", "rejected", default="approved", index=True)
    overlap_reason: Mapped[str | None] = mapped_column(Text)


class Timer(Row):
    __tablename__ = "timers"
    __table_args__ = (
        same_client("matter_id", "matters"),
        Index("uq_timers_running", "user_id", unique=True, postgresql_where="stopped_at IS NULL"),
    )
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    user_id: Mapped[uuid.UUID] = user_fk(False)
    started_at: Mapped[datetime] = mapped_column(default=now)
    stopped_at: Mapped[datetime | None]
    category: Mapped[str] = mapped_column(String(40), default="advice")
    chargeable: Mapped[bool] = mapped_column(default=True)
    description: Mapped[str] = mapped_column(Text, default="")
    time_entry_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("time_entries.id"))
