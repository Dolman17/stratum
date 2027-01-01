"""Case folders at Dropbox, the document register, hearing scripts and hearing records.

Everything here is additional: no earlier table changes its meaning. What was prepared, what was said and what was approved
are three separate records, and a version that was written is never changed."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Editable, Row, choice, client_id, matter_id, owned_key, same_client, user_fk

HEARING_TYPES = ("disciplinary", "grievance", "appeal", "investigation", "witness", "capability", "sickness", "probation", "redundancy", "general")


# --- Folders ------------------------------------------------------------------------------------------------------
class FolderLink(Editable):
    """One Dropbox folder that a person chose for one case, or as a client's library of policies or templates.

    Separate from ClientFolderRoot, which files everything in it under the whole client."""

    __tablename__ = "folder_links"
    __table_args__ = (
        owned_key(), same_client("matter_id", "matters"), CheckConstraint("(purpose = 'evidence') = (matter_id IS NOT NULL)", name="case_or_library"),
        Index("uq_folder_links_in_use", "account_id", "folder_id", unique=True, postgresql_where=text("state <> 'unlinked'")),
    )  # fmt: skip
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("integration_accounts.id"), index=True)
    purpose: Mapped[str] = choice("folder_purpose", "evidence", "policy", "template", default="evidence")
    namespace: Mapped[str | None] = mapped_column(String(100))  # The team space, when it is not the person's own.
    folder_id: Mapped[str] = mapped_column(String(300))  # Stays the same when the folder is renamed or moved.
    path: Mapped[str] = mapped_column(String(1000))
    recursive: Mapped[bool] = mapped_column(default=True)
    exclusions: Mapped[list[str]] = mapped_column(default=list)  # Below the folder, in lower case. A subfolder ends with /.
    interval_minutes: Mapped[int] = mapped_column(Integer, default=5)
    state: Mapped[str] = choice("folder_state", "active", "paused", "unlinked", default="active")
    generation: Mapped[int] = mapped_column(Integer, default=1)  # Rises with every change of scope, so that older work stops.
    cursor: Mapped[str | None] = mapped_column(Text)
    listing: Mapped[str | None] = mapped_column(String(40))  # Set while a full listing is under way.
    has_more: Mapped[bool] = mapped_column(default=False)
    running_until: Mapped[datetime | None]
    next_sync_at: Mapped[datetime | None] = mapped_column(index=True)
    last_attempt_at: Mapped[datetime | None]
    last_success_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(String(500))
    failures: Mapped[int] = mapped_column(Integer, default=0)
    confirmed_by: Mapped[uuid.UUID | None] = user_fk()


class LibraryCase(Row):
    """A case that may use a client's policy or template folder. No row means no use."""

    __tablename__ = "library_cases"
    __table_args__ = (same_client("matter_id", "matters"), same_client("link_id", "folder_links"), UniqueConstraint("link_id", "matter_id"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    link_id: Mapped[uuid.UUID] = mapped_column(index=True)


class FolderItem(Editable):
    """One file as last seen in a linked folder, also when nothing could be read from it."""

    __tablename__ = "folder_items"
    __table_args__ = (owned_key(), same_client("matter_id", "matters"), same_client("link_id", "folder_links"), UniqueConstraint("link_id", "external_id"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    link_id: Mapped[uuid.UUID] = mapped_column(index=True)
    external_id: Mapped[str] = mapped_column(String(300))
    path: Mapped[str] = mapped_column(String(1000))
    name: Mapped[str] = mapped_column(String(300))
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    revision: Mapped[str] = mapped_column(String(300), default="")
    content_hash: Mapped[str | None] = mapped_column(String(64))
    modified_at: Mapped[datetime | None]
    state: Mapped[str] = choice("folder_item_state", "waiting", "stored", "excluded", "blocked", "failed", "removed", default="waiting")
    reason: Mapped[str | None] = mapped_column(String(300))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    retry_at: Mapped[datetime | None]
    stored_revision: Mapped[str | None] = mapped_column(String(300))
    listing: Mapped[str | None] = mapped_column(String(40))
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sources.id"), index=True)
    version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_versions.id"))  # What the file holds now, also after an earlier content came back.


# --- The register -------------------------------------------------------------------------------------------------
class CaseDocument(Editable):
    """A document's place in one case: its lasting number, what it is, and whether this case uses it."""

    __tablename__ = "case_documents"
    __table_args__ = (
        owned_key(), same_client("matter_id", "matters"), UniqueConstraint("matter_id", "number"), UniqueConstraint("matter_id", "source_id"), UniqueConstraint("matter_id", "item_id"),
        CheckConstraint("source_id IS NOT NULL OR item_id IS NOT NULL", name="has_document"),
    )  # fmt: skip
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    number: Mapped[int] = mapped_column(Integer)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sources.id"), index=True)
    item_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("folder_items.id"), index=True)
    classification: Mapped[str] = choice(
        "case_document_class", "unclassified", "statement", "correspondence", "policy", "template", "record", "report", "outcome", "appeal_grounds", "transcript", "media", "other", default="unclassified"
    )
    excluded: Mapped[bool] = mapped_column(default=False)
    exclusion_reason: Mapped[str | None] = mapped_column(String(300))
    reviewed_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_versions.id"))
    reviewed_at: Mapped[datetime | None]
    reviewed_by: Mapped[uuid.UUID | None] = user_fk()
    applies_from: Mapped[str | None] = mapped_column(String(10))  # A policy's effective date, when it states one.
    policy_version: Mapped[str | None] = mapped_column(String(100))
    applicability: Mapped[str] = choice("policy_applicability", "not_checked", "applies", "does_not_apply", "uncertain", default="not_checked")
    applicability_note: Mapped[str | None] = mapped_column(Text)
    policy_check: Mapped[dict[str, Any] | None]  # What Stratum worked out from dates. Never mixed with what a person said above.


class SourceLayout(Row):
    """Where the words of one page are: areas, paragraphs, cells. Holds places and never text."""

    __tablename__ = "source_layouts"
    __table_args__ = (same_client("source_version_id", "source_versions"), UniqueConstraint("source_version_id", "ordinal"))
    client_id: Mapped[uuid.UUID | None] = client_id(True)
    source_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_versions.id"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    page: Mapped[int | None]
    char_start: Mapped[int] = mapped_column(Integer, default=0)  # Where this page begins in the text of the whole version.
    kind: Mapped[str] = mapped_column(String(20))
    width: Mapped[float | None]
    height: Mapped[float | None]
    quality: Mapped[float | None]  # How sure text recognition was, from 0 to 100. Empty when the file held its own text.
    spans: Mapped[list[Any]] = mapped_column(default=list)


class DocumentAnalysis(Editable):
    """What was really read of one version, for one case. A second run of the same thing is refused by the key."""

    __tablename__ = "document_analyses"
    __table_args__ = (same_client("matter_id", "matters"), same_client("source_version_id", "source_versions"), UniqueConstraint("matter_id", "source_version_id", "prompt_version"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    source_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_versions.id"), index=True)
    prompt_version: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = choice("analysis_status", "waiting", "running", "done", "partial", "failed", default="waiting")
    parts: Mapped[int] = mapped_column(Integer, default=0)
    parts_done: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str | None] = mapped_column(String(100))
    error: Mapped[str | None] = mapped_column(String(500))
    finished_at: Mapped[datetime | None]
    rejected: Mapped[int] = mapped_column(Integer, default=0)  # Statements whose quotation was not in the document.
    read_passages: Mapped[list[Any] | None]  # Which passages were read, so that another model can go on with the rest.


class CaseSuggestion(Editable):
    """Something that analysis found. It becomes part of the case only when a person accepts it."""

    __tablename__ = "case_suggestions"
    __table_args__ = (same_client("matter_id", "matters"), UniqueConstraint("matter_id", "fingerprint"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    kind: Mapped[str] = choice("suggestion_kind", "chronology", "person", "allegation", "account", "supporting", "conflicting", "gap", "policy", "correspondence", "deadline", "action", "mitigation")
    text: Mapped[str] = mapped_column(Text)
    who: Mapped[str | None] = mapped_column(String(200))
    date: Mapped[str | None] = mapped_column(String(30))
    about: Mapped[str | None] = mapped_column(String(300))
    is_claim: Mapped[bool] = mapped_column(default=True)  # Somebody's account, as opposed to what a record shows.
    citation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("citations.id"), index=True)
    status: Mapped[str] = choice("suggestion_status", "proposed", "accepted", "edited", "dismissed", default="proposed")
    fingerprint: Mapped[str] = mapped_column(String(64))
    record_kind: Mapped[str | None] = mapped_column(String(40))
    record_id: Mapped[uuid.UUID | None]
    decided_by: Mapped[uuid.UUID | None] = user_fk()
    decided_at: Mapped[datetime | None]


class Citation(Row):
    """A reference that the server issued, to one exact version. Never changed and never pointed at a newer version."""

    __tablename__ = "citations"
    __table_args__ = (same_client("matter_id", "matters"), same_client("source_version_id", "source_versions"), UniqueConstraint("matter_id", "source_version_id", "fingerprint"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    source_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_versions.id"), index=True)
    reference: Mapped[str] = mapped_column(String(20))
    quote: Mapped[str] = mapped_column(Text, default="")
    locator: Mapped[dict[str, Any]] = mapped_column(default=dict)
    precision: Mapped[str] = choice("citation_precision", "exact", "page", "extract", "document", default="document")
    limitation: Mapped[str | None] = mapped_column(String(300))
    fingerprint: Mapped[str] = mapped_column(String(64))


# --- Hearings -----------------------------------------------------------------------------------------------------
class HearingPlan(Editable):
    """How one meeting is prepared and chaired. A meeting without this row behaves as it always did."""

    __tablename__ = "hearing_plans"
    __table_args__ = (same_client("meeting_id", "meetings"), same_client("matter_id", "matters"), UniqueConstraint("meeting_id"), owned_key())
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(index=True)
    hearing_type: Mapped[str] = choice("hearing_type", *HEARING_TYPES, default="general")
    chair: Mapped[str] = choice("hearing_chair_choice", "undecided", "me", "someone_else", default="undecided")
    chair_user_id: Mapped[uuid.UUID | None] = user_fk()
    chair_basis: Mapped[str | None] = mapped_column(String(300))
    confirmed_at: Mapped[datetime | None]  # A person confirmed both the case and the chair.
    automation: Mapped[str] = choice("hearing_automation", "default", "on", "off", default="default")
    lead_minutes: Mapped[int | None] = mapped_column(Integer)
    prepare_at: Mapped[datetime | None] = mapped_column(index=True)
    occurrence: Mapped[str | None] = mapped_column(String(64), index=True)
    continues_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("meetings.id"))
    state: Mapped[str] = choice(
        "hearing_state", "needs_confirmation", "scheduled", "preparing", "ready", "incomplete", "failed", "off", "missed", "started", "adjourned", "finished", "cancelled", "duplicate", default="needs_confirmation"
    )
    detail: Mapped[str | None] = mapped_column(String(500))
    script_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("script_versions.id"))
    frozen_script_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("script_versions.id"))
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    progress: Mapped[dict[str, Any]] = mapped_column(default=dict)
    claude_approval_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("approvals.id"))  # The owner's standing approval for this one hearing.
    claude_names: Mapped[list[Any] | None]  # What the person is called, besides the name in the case. Never sent.


class PreparationRun(Editable):
    """One preparation. The key stops a second scheduler, a retry or a restart from doing it twice."""

    __tablename__ = "preparation_runs"
    __table_args__ = (same_client("meeting_id", "meetings"), UniqueConstraint("key"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(index=True)
    key: Mapped[str] = mapped_column(String(200))
    trigger: Mapped[str] = choice("preparation_trigger", "scheduled", "late", "manual", "evidence", default="scheduled")
    starts_at: Mapped[datetime]
    status: Mapped[str] = choice("preparation_status", "queued", "syncing", "reading", "writing", "ready", "incomplete", "failed", "cancelled", default="queued")
    deadline: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    synced_at: Mapped[datetime | None]
    links: Mapped[dict[str, Any]] = mapped_column(default=dict)
    manifest: Mapped[list[Any]] = mapped_column(default=list)  # The exact versions that were used.
    fingerprint: Mapped[str | None] = mapped_column(String(64))
    coverage: Mapped[dict[str, Any]] = mapped_column(default=dict)
    unresolved: Mapped[list[Any]] = mapped_column(default=list)
    provenance: Mapped[dict[str, Any]] = mapped_column(default=dict)
    error: Mapped[str | None] = mapped_column(String(500))


class ScriptVersion(Row):
    __tablename__ = "script_versions"
    __table_args__ = (same_client("meeting_id", "meetings"), UniqueConstraint("meeting_id", "number"), owned_key())
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(index=True)
    number: Mapped[int] = mapped_column(Integer)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("script_versions.id"))
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("preparation_runs.id"))
    origin: Mapped[str] = choice("script_origin", "generated", "outline", "edited", "suggestion", "amendment", "restored", default="generated")
    note: Mapped[str | None] = mapped_column(String(500))
    content: Mapped[dict[str, Any]] = mapped_column(default=dict)
    author_id: Mapped[uuid.UUID | None] = user_fk()


class ChangeProposal(Editable):
    """A suggested change to a script or to a hearing record. Dismissed ones stay, so that they are not suggested again."""

    __tablename__ = "change_proposals"
    __table_args__ = (same_client("meeting_id", "meetings"), UniqueConstraint("meeting_id", "target", "fingerprint"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(index=True)
    target: Mapped[str] = choice("proposal_target", "script", "record", default="script")
    kind: Mapped[str] = choice("proposal_kind", "add", "remove", "revise")
    section_id: Mapped[str | None] = mapped_column(String(60))
    block_id: Mapped[str | None] = mapped_column(String(60))
    before: Mapped[dict[str, Any]] = mapped_column(default=dict)
    after: Mapped[dict[str, Any]] = mapped_column(default=dict)
    reason: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = choice("proposal_status", "proposed", "accepted", "edited", "dismissed", "outdated", default="proposed")
    fingerprint: Mapped[str] = mapped_column(String(64))
    decided_by: Mapped[uuid.UUID | None] = user_fk()
    decided_at: Mapped[datetime | None]


# --- After the hearing --------------------------------------------------------------------------------------------
class TranscriptIntake(Editable):
    """A file that looks like a transcript, however it arrived, and the hearing it was matched to."""

    __tablename__ = "transcript_intakes"
    __table_args__ = (same_client("matter_id", "matters"), same_client("meeting_id", "meetings"), UniqueConstraint("matter_id", "sha256"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID] = matter_id(False)
    meeting_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    source_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_versions.id"), index=True)
    sha256: Mapped[str] = mapped_column(String(64))
    words_hash: Mapped[str] = mapped_column(String(64), index=True)  # Of the words alone, so that the same talk in another format is recognised.
    title: Mapped[str] = mapped_column(String(300))
    state: Mapped[str] = choice("intake_state", "needs_choice", "imported", "duplicate", "generated", "dismissed", default="needs_choice")
    relation: Mapped[str] = choice("intake_relation", "whole", "part", "corrected", default="whole")
    part: Mapped[int] = mapped_column(Integer, default=1)
    candidates: Mapped[list[Any]] = mapped_column(default=list)
    reason: Mapped[str | None] = mapped_column(String(500))
    transcript_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("transcript_versions.id"), index=True)


class HearingRecord(Editable):
    __tablename__ = "hearing_records"
    __table_args__ = (same_client("meeting_id", "meetings"), UniqueConstraint("meeting_id"), owned_key())
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(index=True)
    state: Mapped[str] = choice("record_state", "building", "draft", "approved", "failed", default="building")
    detail: Mapped[str | None] = mapped_column(String(500))
    current_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("hearing_record_versions.id"))
    approved_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("hearing_record_versions.id"))
    approved_by: Mapped[uuid.UUID | None] = user_fk()
    approved_at: Mapped[datetime | None]


class HearingRecordVersion(Row):
    __tablename__ = "hearing_record_versions"
    __table_args__ = (same_client("meeting_id", "meetings"), UniqueConstraint("meeting_id", "number"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(index=True)
    number: Mapped[int] = mapped_column(Integer)
    script_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("script_versions.id"))
    transcript_ids: Mapped[list[str]] = mapped_column(default=list)
    origin: Mapped[str] = choice("record_origin", "generated", "edited", "suggestion", default="generated")
    note: Mapped[str | None] = mapped_column(String(500))
    content: Mapped[dict[str, Any]] = mapped_column(default=dict)
    provenance: Mapped[dict[str, Any]] = mapped_column(default=dict)
    author_id: Mapped[uuid.UUID | None] = user_fk()


class ChairReview(Editable):
    """The chair's own thinking. Never part of minutes, exports or correspondence."""

    __tablename__ = "chair_reviews"
    __table_args__ = (same_client("meeting_id", "meetings"), UniqueConstraint("meeting_id"))
    client_id: Mapped[uuid.UUID] = client_id()
    matter_id: Mapped[uuid.UUID | None] = matter_id()
    meeting_id: Mapped[uuid.UUID] = mapped_column(index=True)
    items: Mapped[list[Any]] = mapped_column(default=list)
    notes: Mapped[str | None] = mapped_column(Text)
