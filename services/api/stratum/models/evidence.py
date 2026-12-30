"""Sources, intake, meetings, evidence and findings."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from .base import (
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

PROVIDERS = ("google", "dropbox", "microsoft")


class IntegrationAccount(Editable):
    __tablename__ = "integration_accounts"
    __table_args__ = (UniqueConstraint("provider", "external_account"),)
    provider: Mapped[str] = choice("integration_provider", *PROVIDERS)
    external_account: Mapped[str] = mapped_column(String(320))
    application: Mapped[str | None] = mapped_column(String(40))  # Empty: the provider's usual application.
    token: Mapped[bytes | None] = mapped_column(LargeBinary)
    token_expires_at: Mapped[datetime | None]
    scopes: Mapped[list[str]] = mapped_column(default=list)
    status: Mapped[str] = choice("integration_status", "connected", "expired", "error", "disconnected", default="connected")
    capabilities: Mapped[dict[str, Any]] = mapped_column(default=dict)
    last_success_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(String(500))
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)


class Calendar(Editable):
    """A calendar at a provider, as last listed. Its events may belong to several clients, so only the owner sees this list."""

    __tablename__ = "calendars"
    __table_args__ = (UniqueConstraint("account_id", "external_id"),)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("integration_accounts.id"))
    external_id: Mapped[str] = mapped_column(String(1000))
    name: Mapped[str] = mapped_column(String(500))
    colour: Mapped[str | None] = mapped_column(String(20))
    timezone: Mapped[str | None] = mapped_column(String(60))
    access: Mapped[str] = choice("calendar_access", "owner", "writer", "reader", "free_busy")
    is_primary: Mapped[bool] = mapped_column(default=False)
    is_read: Mapped[bool] = mapped_column(default=False)  # Chosen by the owner. The main Google calendar always was.
    is_test: Mapped[bool] = mapped_column(default=False)  # Holds only made-up events, so Stratum may write to it before sign-off.
    full_read_at: Mapped[datetime | None]
    reading_until: Mapped[datetime | None]  # Set while one job reads it, so that an older reading never overwrites a newer one.
    missing_since: Mapped[datetime | None]


class OAuthState(Row):
    __tablename__ = "oauth_states"
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    provider: Mapped[str] = mapped_column(String(40))
    verifier: Mapped[bytes] = mapped_column(LargeBinary)
    scopes: Mapped[list[str]] = mapped_column(default=list)
    user_id: Mapped[uuid.UUID] = user_fk(False)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]


class SyncCursor(Editable):
    __tablename__ = "sync_cursors"
    __table_args__ = (UniqueConstraint("account_id", "stream"),)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("integration_accounts.id"))
    stream: Mapped[str] = mapped_column(String(300))
    cursor: Mapped[str | None] = mapped_column(Text)


class SyncRun(Row):
    __tablename__ = "sync_runs"
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("integration_accounts.id"), index=True)
    stream: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = choice("sync_status", "running", "succeeded", "failed", default="running")
    finished_at: Mapped[datetime | None]
    stats: Mapped[dict[str, Any]] = mapped_column(default=dict)
    error: Mapped[str | None] = mapped_column(String(500))
    sync_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calendar_syncs.id"), index=True)
    is_trial: Mapped[bool] = mapped_column(default=False)
    proposals: Mapped[list[Any]] = mapped_column(default=list)  # IDs and actions. Never the content of an event.


class Source(Editable):
    __tablename__ = "sources"
    __table_args__ = (owned_key(), same_client("matter_id", "matters"), UniqueConstraint("provider", "external_id"))
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    provider: Mapped[str] = choice(
        "source_provider", "upload", "gmail", "dropbox", "microsoft", "recording", "manual", "generated", default="upload"
    )
    external_id: Mapped[str | None] = mapped_column(String(500))
    title: Mapped[str] = mapped_column(String(500))
    kind: Mapped[str] = choice(
        "source_kind", "document", "email", "attachment", "audio", "transcript", "policy", "note", "bundle", "template", default="document"
    )
    access_scope: Mapped[str] = choice("access_scope", "client", "matter", default="client")
    state: Mapped[str] = choice("source_state", "active", "missing", "deleted_at_origin", "purged", default="active")
    path: Mapped[str | None] = mapped_column(String(1000))


class SourceVersion(Row):
    """Immutable original. Only scan and extraction status may change (enforced by trigger)."""

    __tablename__ = "source_versions"
    __table_args__ = (
        owned_key(), same_client("source_id", "sources"), UniqueConstraint("source_id", "number"),
        UniqueConstraint("source_id", "sha256"),
    )  # fmt: skip
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id"), index=True)
    number: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    pointer: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(BigInteger)
    mime: Mapped[str] = mapped_column(String(200))
    filename: Mapped[str] = mapped_column(String(300))
    revision: Mapped[str | None] = mapped_column(String(300))
    retrieved_at: Mapped[datetime] = mapped_column(default=now)
    derived_from_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_versions.id"))
    scan_status: Mapped[str] = choice("scan_status", "pending", "clean", "infected", "not_scanned", default="pending")
    extraction_status: Mapped[str] = choice("extraction_status", "pending", "done", "failed", "not_applicable", default="pending")
    extraction_error: Mapped[str | None] = mapped_column(String(500))
    page_count: Mapped[int | None]


class SourceChunk(Row):
    __tablename__ = "source_chunks"
    __table_args__ = (
        same_client("source_version_id", "source_versions"), UniqueConstraint("source_version_id", "ordinal"),
        Index("ix_source_chunks_tsv", "tsv", postgresql_using="gin"),
    )  # fmt: skip
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    source_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_versions.id"), index=True)
    ordinal: Mapped[int]
    page: Mapped[int | None]
    char_start: Mapped[int]
    char_end: Mapped[int]
    start_ms: Mapped[int | None]
    end_ms: Mapped[int | None]
    text: Mapped[str] = mapped_column(Text)
    tsv: Mapped[Any] = mapped_column(TSVECTOR, Computed("to_tsvector('english', text)", persisted=True))
    embedding: Mapped[Any | None] = mapped_column(Vector(1024))
    embedding_model: Mapped[str | None] = mapped_column(String(100), index=True)


class MatterSource(Row):
    __tablename__ = "matter_sources"
    __table_args__ = (
        same_client("matter_id", "matters"), same_client("source_id", "sources"), UniqueConstraint("matter_id", "source_id"),
    )  # fmt: skip
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    source_id: Mapped[uuid.UUID] = mapped_column(index=True)


class Email(Editable):
    """An email thread, or a manually recorded call or message."""

    __tablename__ = "emails"
    __table_args__ = (
        owned_key(), same_client("matter_id", "matters"), UniqueConstraint("account_id", "external_thread_id"),
        CheckConstraint("matter_id IS NULL OR client_id IS NOT NULL", name="matter_has_client"),
    )  # fmt: skip
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("integration_accounts.id"))
    channel: Mapped[str] = choice("intake_channel", "gmail", "phone", "in_person", "other", default="gmail")
    external_thread_id: Mapped[str | None] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(1000), default="")
    participants: Mapped[list[str]] = mapped_column(default=list)
    last_message_at: Mapped[datetime] = mapped_column(default=now, index=True)
    status: Mapped[str] = choice(
        "intake_status", "new", "triaged", "linked", "draft", "reviewed", "sent", "closed", default="new", index=True
    )
    classification: Mapped[str | None] = mapped_column(String(60))
    classification_basis: Mapped[str | None] = mapped_column(Text)
    urgency: Mapped[str] = choice("intake_urgency", "unknown", "low", "normal", "high", default="unknown")
    match_status: Mapped[str] = choice("match_status", "unmatched", "suggested", "ambiguous", "confirmed", default="unmatched")
    match_candidates: Mapped[list[Any]] = mapped_column(default=list)
    duplicate_of_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("emails.id"))


class EmailMessage(Row):
    __tablename__ = "email_messages"
    __table_args__ = (UniqueConstraint("email_id", "external_id"),)
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    email_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("emails.id"), index=True)
    external_id: Mapped[str | None] = mapped_column(String(200))
    rfc_message_id: Mapped[str | None] = mapped_column(String(500), index=True)
    direction: Mapped[str] = choice("email_direction", "inbound", "outbound", default="inbound")
    sender: Mapped[str] = mapped_column(String(500), default="")
    recipients: Mapped[list[str]] = mapped_column(default=list)
    cc: Mapped[list[str]] = mapped_column(default=list)
    received_at: Mapped[datetime] = mapped_column(default=now)
    body_text: Mapped[str] = mapped_column(Text, default="")
    source_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_versions.id"))


class Attachment(Row):
    __tablename__ = "attachments"
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("email_messages.id"), index=True)
    filename: Mapped[str] = mapped_column(String(300))
    mime: Mapped[str] = mapped_column(String(200))
    size: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    source_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_versions.id"))


class MatterEmail(Row):
    __tablename__ = "matter_emails"
    __table_args__ = (
        same_client("matter_id", "matters"), same_client("email_id", "emails"), UniqueConstraint("matter_id", "email_id"),
    )  # fmt: skip
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    email_id: Mapped[uuid.UUID] = mapped_column(index=True)


class OutboundDraft(Editable):
    __tablename__ = "outbound_drafts"
    __table_args__ = (same_client("matter_id", "matters"), same_client("email_id", "emails"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    email_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    advice_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("advice.id"))
    recipients: Mapped[list[str]] = mapped_column(default=list)
    cc: Mapped[list[str]] = mapped_column(default=list)
    subject: Mapped[str] = mapped_column(String(1000), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    attachment_version_ids: Mapped[list[str]] = mapped_column(default=list)
    status: Mapped[str] = choice("draft_status", "draft", "reviewed", "approved", "sending", "sent", "uncertain", "failed", default="draft")
    ai_generated: Mapped[bool] = mapped_column(default=False)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("approvals.id"))
    message_id_header: Mapped[str | None] = mapped_column(String(300), unique=True)
    external_id: Mapped[str | None] = mapped_column(String(200))
    sent_at: Mapped[datetime | None]


class CalendarEvent(Editable):
    __tablename__ = "calendar_events"
    # Providers make an ID unique only within one calendar.
    __table_args__ = (UniqueConstraint("calendar_id", "external_id"), same_client("matter_id", "matters"))
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("integration_accounts.id"))
    calendar_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calendars.id"))
    external_id: Mapped[str] = mapped_column(String(500))
    recurring_event_id: Mapped[str | None] = mapped_column(String(500))
    title: Mapped[str] = mapped_column(String(500), default="")
    starts_at: Mapped[datetime] = mapped_column(index=True)
    ends_at: Mapped[datetime]
    timezone: Mapped[str] = mapped_column(String(60), default="Europe/London")
    all_day: Mapped[bool] = mapped_column(default=False)
    organiser: Mapped[str | None] = mapped_column(String(320))
    attendees: Mapped[list[str]] = mapped_column(default=list)
    join_url: Mapped[str | None] = mapped_column(String(2000))
    status: Mapped[str] = choice("calendar_status", "confirmed", "tentative", "cancelled", default="confirmed")
    ical_uid: Mapped[str | None] = mapped_column(String(1000), index=True)  # The same in every calendar that holds the meeting, and for every date of a series.
    original_start: Mapped[datetime | None]  # Tells the dates of a series apart, also after one has moved.
    change_version: Mapped[str | None] = mapped_column(String(500))
    start_date: Mapped[date | None]  # All-day events only. Dates cannot move when the clocks change.
    end_date: Mapped[date | None]  # The day after the last one, as both providers count.
    availability: Mapped[str] = choice("calendar_availability", "free", "tentative", "busy", "out_of_office", "working_elsewhere", default="busy")
    visibility: Mapped[str] = choice("calendar_visibility", "default", "public", "private", default="default")
    my_response: Mapped[str | None] = choice("calendar_response", "needs_action", "accepted", "tentative", "declined", nullable=True)
    location: Mapped[str | None] = mapped_column(String(1000))
    description: Mapped[str | None] = mapped_column(Text)
    is_organiser: Mapped[bool | None]
    label: Mapped[str | None] = mapped_column(String(100), index=True)  # Put there by Stratum, this one or another.


class CalendarLink(Editable):
    """An event and the copy of it that Stratum made in another calendar. Holds IDs and fingerprints, never the content."""

    __tablename__ = "calendar_links"
    __table_args__ = (UniqueConstraint("source_calendar_id", "source_external_id", "target_calendar_id", name="uq_calendar_links_source"), UniqueConstraint("target_calendar_id", "target_external_id", name="uq_calendar_links_target"))
    source_calendar_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("calendars.id"))
    source_external_id: Mapped[str] = mapped_column(String(500))
    target_calendar_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("calendars.id"))
    target_external_id: Mapped[str | None] = mapped_column(String(500))  # Empty until the provider has confirmed the copy.
    label: Mapped[str] = mapped_column(String(100), unique=True)
    source_version: Mapped[str | None] = mapped_column(String(500))
    target_version: Mapped[str | None] = mapped_column(String(500))
    fingerprint: Mapped[str | None] = mapped_column(String(64))  # Of what was last written to the copy.
    state: Mapped[str] = choice("calendar_link_state", "pending", "active", "removed", "held", "deleted", "kept", default="pending")  # Deleted and kept: by hand, and left so.
    sync_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calendar_syncs.id"), index=True)
    wanted: Mapped[str | None] = mapped_column(String(64))  # Of what the rules asked for, which a provider may store a little differently.
    failures: Mapped[int] = mapped_column(Integer, default=0)


class CalendarSync(Editable):
    """Two calendars that are kept in step. What is in force is the approved policy, never the rules written here."""

    __tablename__ = "calendar_syncs"
    first_calendar_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("calendars.id"))
    second_calendar_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("calendars.id"))
    rules: Mapped[dict[str, Any]] = mapped_column(default=dict)
    state: Mapped[str] = choice("calendar_sync_state", "draft", "active", "paused", "held", default="draft")
    held_reason: Mapped[str | None] = mapped_column(String(500))
    policy_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calendar_sync_policies.id", use_alter=True))
    awaiting: Mapped[list[str]] = mapped_column(default=list)  # Copies whose deletion waits for a decision.
    lock_number: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None]
    next_run_at: Mapped[datetime | None]
    last_success_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(String(500))
    failures: Mapped[int] = mapped_column(Integer, default=0)
    failing_since: Mapped[datetime | None]


class CalendarSyncPolicy(Row):
    """Rules that the owner approved. Never changed: other rules are another policy."""

    __tablename__ = "calendar_sync_policies"
    __table_args__ = (UniqueConstraint("sync_id", "number"),)
    sync_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("calendar_syncs.id"))
    number: Mapped[int] = mapped_column(Integer)
    rules: Mapped[dict[str, Any]] = mapped_column(default=dict)
    approval_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("approvals.id"), unique=True)
    expires_at: Mapped[datetime]


class CalendarConflict(Row):
    """Something about a copy that only a person can decide, and what was decided."""

    __tablename__ = "calendar_conflicts"
    sync_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("calendar_syncs.id"), index=True)
    link_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calendar_links.id"), index=True)
    calendar_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calendars.id"))
    external_id: Mapped[str | None] = mapped_column(String(500))
    kind: Mapped[str] = choice("calendar_conflict_kind", "copy_changed", "both_changed", "copy_deleted", "unknown_copy", "uncertain", "failed")
    open_key: Mapped[str | None] = mapped_column(String(64), unique=True)  # Only while it is open, so that each thing is asked once.
    choice: Mapped[str | None] = mapped_column(String(40))
    settled_at: Mapped[datetime | None]


class CalendarErasure(Row):
    """A fingerprint of an event that was permanently removed, so that reading the calendar again does not bring it back."""

    __tablename__ = "calendar_erasures"
    key: Mapped[str] = mapped_column(String(64), unique=True)


class Meeting(Editable):
    __tablename__ = "meetings"
    __table_args__ = (owned_key(), same_client("matter_id", "matters"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    calendar_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calendar_events.id"), unique=True)
    title: Mapped[str] = mapped_column(String(500))
    starts_at: Mapped[datetime] = mapped_column(index=True)
    ends_at: Mapped[datetime | None]
    timezone: Mapped[str] = mapped_column(String(60), default="Europe/London")
    organiser: Mapped[str | None] = mapped_column(String(320))
    join_url: Mapped[str | None] = mapped_column(String(2000))
    meeting_type: Mapped[str] = choice(
        "meeting_type", "general", "investigation_interview", "hearing", "appeal", "client_review", "mediation", default="general"
    )
    status: Mapped[str] = choice("meeting_status", "planned", "prepared", "in_progress", "completed", "cancelled", default="planned")
    capture_mode: Mapped[str] = choice("capture_mode", "none", "recording_only", "live_transcript", "suggestions", default="none")
    capture_permission: Mapped[str] = choice("capture_permission", "not_requested", "granted", "denied", default="not_requested")
    permission_note: Mapped[str | None] = mapped_column(Text)
    transcript_state: Mapped[str] = choice(
        "transcript_state", "none", "awaiting_provider", "provider_denied", "provider_missing", "available", default="none"
    )
    checklist: Mapped[list[Any]] = mapped_column(default=list)
    notes: Mapped[str | None] = mapped_column(Text)
    minutes: Mapped[str | None] = mapped_column(Text)


class PrepPack(Row):
    __tablename__ = "prep_packs"
    __table_args__ = (same_client("meeting_id", "meetings"),)
    client_id: Mapped[uuid.UUID] = client_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(index=True)
    content: Mapped[dict[str, Any]] = mapped_column(default=dict)


class MeetingQuestion(Editable):
    """Investigation or meeting question. Without a meeting it belongs to the investigation plan."""

    __tablename__ = "meeting_questions"
    __table_args__ = (
        same_client("matter_id", "matters"), same_client("meeting_id", "meetings"), same_matter("allegation_id", "allegations"),
        same_matter("participant_id", "participants"),
    )  # fmt: skip
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    meeting_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    allegation_id: Mapped[uuid.UUID | None]
    participant_id: Mapped[uuid.UUID | None]
    position: Mapped[int] = mapped_column(default=0)
    text: Mapped[str] = mapped_column(Text)
    suggested: Mapped[bool] = mapped_column(default=False)
    covered_at_ms: Mapped[int | None]
    covered: Mapped[bool] = mapped_column(default=False)
    response: Mapped[str | None] = mapped_column(Text)


class Recording(Editable):
    __tablename__ = "recordings"
    __table_args__ = (owned_key(), same_client("meeting_id", "meetings"))
    client_id: Mapped[uuid.UUID] = client_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(index=True)
    upload_key: Mapped[str] = mapped_column(String(100), unique=True)
    track: Mapped[str] = choice("recording_track", "microphone", "loopback", "mixed", "import", default="import")
    filename: Mapped[str] = mapped_column(String(300))
    mime: Mapped[str] = mapped_column(String(100))
    sample_rate: Mapped[int | None]
    channels: Mapped[int | None]
    started_at: Mapped[datetime | None]
    status: Mapped[str] = choice("recording_status", "uploading", "verified", "failed", default="uploading")
    expected_sha256: Mapped[str | None] = mapped_column(String(64))
    duration_ms: Mapped[int | None]
    source_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_versions.id"))
    normalised_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_versions.id"))


class RecordingChunk(Row):
    __tablename__ = "recording_chunks"
    __table_args__ = (UniqueConstraint("recording_id", "sequence"),)
    recording_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("recordings.id"))
    sequence: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int]
    pointer: Mapped[str] = mapped_column(String(64))


class Speaker(Editable):
    __tablename__ = "speakers"
    __table_args__ = (same_client("meeting_id", "meetings"), same_client("participant_id", "participants"), UniqueConstraint("meeting_id", "label"))
    client_id: Mapped[uuid.UUID] = client_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(index=True)
    label: Mapped[str] = mapped_column(String(100))
    display_name: Mapped[str | None] = mapped_column(String(200))
    participant_id: Mapped[uuid.UUID | None]
    confirmed: Mapped[bool] = mapped_column(default=False)


class TranscriptVersion(Row):
    __tablename__ = "transcript_versions"
    __table_args__ = (owned_key(), same_client("meeting_id", "meetings"), UniqueConstraint("meeting_id", "number"))
    client_id: Mapped[uuid.UUID] = client_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(index=True)
    number: Mapped[int]
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("transcript_versions.id"))
    recording_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("recordings.id"))
    source_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_versions.id"))
    origin: Mapped[str] = choice("transcript_origin", "model", "live", "import", "microsoft", "correction", default="import")
    is_verbatim: Mapped[bool] = mapped_column(default=True)
    model: Mapped[str | None] = mapped_column(String(100))
    language: Mapped[str | None] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    author_id: Mapped[uuid.UUID | None] = user_fk()


class TranscriptSegment(Row):
    __tablename__ = "transcript_segments"
    __table_args__ = (UniqueConstraint("transcript_id", "ordinal"),)
    client_id: Mapped[uuid.UUID] = client_id()
    transcript_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transcript_versions.id"), index=True)
    ordinal: Mapped[int]
    start_ms: Mapped[int]
    end_ms: Mapped[int]
    speaker_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("speakers.id"))
    text: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float | None]
    flag: Mapped[str | None] = choice("segment_flag", "inaudible", "uncertain", "overlap", nullable=True)


class MeetingBookmark(Row):
    __tablename__ = "meeting_bookmarks"
    __table_args__ = (same_client("meeting_id", "meetings"),)
    client_id: Mapped[uuid.UUID] = client_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(index=True)
    at_ms: Mapped[int]
    label: Mapped[str] = mapped_column(String(300), default="Bookmark")
    note: Mapped[str | None] = mapped_column(Text)


class EvidenceLink(Editable):
    __tablename__ = "evidence_links"
    __table_args__ = (
        same_client("matter_id", "matters"), same_matter("allegation_id", "allegations"),
        same_client("source_version_id", "source_versions"), same_matter("participant_id", "participants"), matter_key(),
    )  # fmt: skip
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    allegation_id: Mapped[uuid.UUID] = mapped_column(index=True)
    source_version_id: Mapped[uuid.UUID] = mapped_column(index=True)
    participant_id: Mapped[uuid.UUID | None]
    relation: Mapped[str] = choice("evidence_relation", "supports", "contradicts", "context", default="context")
    locator: Mapped[dict[str, Any]] = mapped_column(default=dict)
    quote: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str | None] = mapped_column(Text)
    verification: Mapped[str] = choice("evidence_verification", "unverified", "verified", "disputed", default="unverified")


class EvidenceEdge(Editable):
    __tablename__ = "evidence_edges"
    __table_args__ = (same_client("matter_id", "matters"), UniqueConstraint("matter_id", "from_id", "to_id", "relation"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    from_kind: Mapped[str] = choice("edge_from_kind", "allegation", "source", "participant", "chronology", "finding")
    from_id: Mapped[uuid.UUID]
    to_kind: Mapped[str] = choice("edge_to_kind", "allegation", "source", "participant", "chronology", "finding")
    to_id: Mapped[uuid.UUID]
    relation: Mapped[str] = choice("edge_relation", "supports", "contradicts", "mentions", "authored", "precedes", "relates_to")
    note: Mapped[str | None] = mapped_column(Text)


class EvidenceGap(Editable):
    """Explicit cell state in the matrix: missing, conflicting or not applicable."""

    __tablename__ = "evidence_gaps"
    __table_args__ = (
        same_client("matter_id", "matters"), same_matter("allegation_id", "allegations"), same_matter("participant_id", "participants"),
    )  # fmt: skip
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    allegation_id: Mapped[uuid.UUID] = mapped_column(index=True)
    participant_id: Mapped[uuid.UUID | None]
    kind: Mapped[str] = choice("gap_kind", "missing", "conflicting", "not_applicable")
    description: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = choice("gap_state", "open", "resolved", default="open")


class Finding(Editable):
    __tablename__ = "findings"
    __table_args__ = (
        same_client("matter_id", "matters"), same_matter("allegation_id", "allegations"), matter_key(),
        UniqueConstraint("supersedes_id"),
    )  # fmt: skip
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    allegation_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    finding_type: Mapped[str] = choice("finding_type", "finding", "hearing_decision", "appeal_decision", default="finding")
    outcome: Mapped[str] = mapped_column(String(300))
    rationale: Mapped[str] = mapped_column(Text)
    limitations: Mapped[str] = mapped_column(Text, default="")
    contrary_evidence: Mapped[str] = mapped_column(Text, default="")
    mitigation: Mapped[str | None] = mapped_column(Text)
    appeal_information: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = choice("finding_status", "draft", "final", "superseded", default="draft")
    reviewer_id: Mapped[uuid.UUID | None] = user_fk()
    decided_at: Mapped[datetime | None]
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("findings.id"))


class FindingEvidence(Row):
    __tablename__ = "finding_evidence"
    __table_args__ = (
        same_matter("finding_id", "findings"), same_matter("evidence_link_id", "evidence_links"),
        UniqueConstraint("finding_id", "evidence_link_id"),
    )  # fmt: skip
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    finding_id: Mapped[uuid.UUID] = mapped_column(index=True)
    evidence_link_id: Mapped[uuid.UUID]


class Bundle(Editable):
    __tablename__ = "bundles"
    __table_args__ = (same_client("matter_id", "matters"),)
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    title: Mapped[str] = mapped_column(String(300))
    items: Mapped[list[Any]] = mapped_column(default=list)
    status: Mapped[str] = choice("bundle_status", "draft", "building", "ready", "failed", default="draft")
    manifest: Mapped[dict[str, Any]] = mapped_column(default=dict)
    error: Mapped[str | None] = mapped_column(String(500))
    output_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_versions.id"))


class ClientPolicy(Editable):
    __tablename__ = "client_policies"
    __table_args__ = (owned_key(),)
    client_id: Mapped[uuid.UUID] = client_id()
    title: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(100), default="policy")


class ClientPolicyVersion(Editable):
    __tablename__ = "client_policy_versions"
    __table_args__ = (
        same_client("policy_id", "client_policies"), same_client("source_version_id", "source_versions"),
        UniqueConstraint("policy_id", "number"),
    )  # fmt: skip
    client_id: Mapped[uuid.UUID] = client_id()
    policy_id: Mapped[uuid.UUID] = mapped_column(index=True)
    number: Mapped[int]
    source_version_id: Mapped[uuid.UUID]
    effective_from: Mapped[date]
    effective_to: Mapped[date | None]
    approved_at: Mapped[datetime | None]
    approved_by: Mapped[uuid.UUID | None] = user_fk()
