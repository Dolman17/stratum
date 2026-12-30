"""Dropbox folders of cases, the document register, hearing scripts and hearing records.

Only additions. No earlier table, value or row changes, so the previous version can still run against this database."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

AT = sa.DateTime(timezone=True)
KEPT = ("citations", "script_versions", "hearing_record_versions")


def _choice(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=40)


def upgrade() -> None:

    op.create_table(
        "folder_links",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=True),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("purpose", _choice("folder_purpose", "evidence", "policy", "template"), nullable=False),
        sa.Column("namespace", sa.String(length=100), nullable=True),
        sa.Column("folder_id", sa.String(length=300), nullable=False),
        sa.Column("path", sa.String(length=1000), nullable=False),
        sa.Column("recursive", sa.Boolean(), nullable=False),
        sa.Column("exclusions", JSONB(), nullable=False),
        sa.Column("interval_minutes", sa.Integer(), nullable=False),
        sa.Column("state", _choice("folder_state", "active", "paused", "unlinked"), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("cursor", sa.Text(), nullable=True),
        sa.Column("listing", sa.String(length=40), nullable=True),
        sa.Column("has_more", sa.Boolean(), nullable=False),
        sa.Column("running_until", AT, nullable=True),
        sa.Column("next_sync_at", AT, nullable=True),
        sa.Column("last_attempt_at", AT, nullable=True),
        sa.Column("last_success_at", AT, nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("confirmed_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", AT, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", AT, nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.CheckConstraint("(purpose = 'evidence') = (matter_id IS NOT NULL)", name=op.f("ck_folder_links_case_or_library")),
        sa.ForeignKeyConstraint(["account_id"], ["integration_accounts.id"], name=op.f("fk_folder_links_account_id")),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_folder_links_client_id")),
        sa.ForeignKeyConstraint(["confirmed_by"], ["users.id"], name=op.f("fk_folder_links_confirmed_by")),
        sa.ForeignKeyConstraint(["matter_id", "client_id"], ["matters.id", "matters.client_id"], name=op.f("fk_folder_links_matter_id_client_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_folder_links")),
        sa.UniqueConstraint("id", "client_id", name=op.f("uq_folder_links_id_client_id")),
    )
    op.create_index(op.f("ix_folder_links_account_id"), "folder_links", ["account_id"], unique=False)
    op.create_index(op.f("ix_folder_links_client_id"), "folder_links", ["client_id"], unique=False)
    op.create_index(op.f("ix_folder_links_matter_id"), "folder_links", ["matter_id"], unique=False)
    op.create_index(op.f("ix_folder_links_next_sync_at"), "folder_links", ["next_sync_at"], unique=False)
    op.create_index("uq_folder_links_in_use", "folder_links", ["account_id", "folder_id"], unique=True, postgresql_where=sa.text("state <> 'unlinked'"))
    op.create_table(
        "library_cases",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=False),
        sa.Column("link_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_library_cases_client_id")),
        sa.ForeignKeyConstraint(["link_id", "client_id"], ["folder_links.id", "folder_links.client_id"], name=op.f("fk_library_cases_link_id_client_id")),
        sa.ForeignKeyConstraint(["matter_id", "client_id"], ["matters.id", "matters.client_id"], name=op.f("fk_library_cases_matter_id_client_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_library_cases")),
        sa.UniqueConstraint("link_id", "matter_id", name=op.f("uq_library_cases_link_id_matter_id")),
    )
    op.create_index(op.f("ix_library_cases_client_id"), "library_cases", ["client_id"], unique=False)
    op.create_index(op.f("ix_library_cases_link_id"), "library_cases", ["link_id"], unique=False)
    op.create_index(op.f("ix_library_cases_matter_id"), "library_cases", ["matter_id"], unique=False)
    op.create_table(
        "chair_reviews",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=True),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("items", JSONB(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("updated_at", AT, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", AT, nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_chair_reviews_client_id")),
        sa.ForeignKeyConstraint(["meeting_id", "client_id"], ["meetings.id", "meetings.client_id"], name=op.f("fk_chair_reviews_meeting_id_client_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chair_reviews")),
        sa.UniqueConstraint("meeting_id", name=op.f("uq_chair_reviews_meeting_id")),
    )
    op.create_index(op.f("ix_chair_reviews_client_id"), "chair_reviews", ["client_id"], unique=False)
    op.create_index(op.f("ix_chair_reviews_matter_id"), "chair_reviews", ["matter_id"], unique=False)
    op.create_index(op.f("ix_chair_reviews_meeting_id"), "chair_reviews", ["meeting_id"], unique=False)
    op.create_table(
        "change_proposals",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=True),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("target", _choice("proposal_target", "script", "record"), nullable=False),
        sa.Column("kind", _choice("proposal_kind", "add", "remove", "revise"), nullable=False),
        sa.Column("section_id", sa.String(length=60), nullable=True),
        sa.Column("block_id", sa.String(length=60), nullable=True),
        sa.Column("before", JSONB(), nullable=False),
        sa.Column("after", JSONB(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("status", _choice("proposal_status", "proposed", "accepted", "edited", "dismissed", "outdated"), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", AT, nullable=True),
        sa.Column("updated_at", AT, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", AT, nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_change_proposals_client_id")),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], name=op.f("fk_change_proposals_decided_by")),
        sa.ForeignKeyConstraint(["meeting_id", "client_id"], ["meetings.id", "meetings.client_id"], name=op.f("fk_change_proposals_meeting_id_client_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_change_proposals")),
        sa.UniqueConstraint("meeting_id", "target", "fingerprint", name=op.f("uq_change_proposals_meeting_id_target_fingerprint")),
    )
    op.create_index(op.f("ix_change_proposals_client_id"), "change_proposals", ["client_id"], unique=False)
    op.create_index(op.f("ix_change_proposals_matter_id"), "change_proposals", ["matter_id"], unique=False)
    op.create_index(op.f("ix_change_proposals_meeting_id"), "change_proposals", ["meeting_id"], unique=False)
    op.create_table(
        "citations",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=False),
        sa.Column("source_version_id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(length=20), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("locator", JSONB(), nullable=False),
        sa.Column("precision", _choice("citation_precision", "exact", "page", "extract", "document"), nullable=False),
        sa.Column("limitation", sa.String(length=300), nullable=True),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_citations_client_id")),
        sa.ForeignKeyConstraint(["matter_id", "client_id"], ["matters.id", "matters.client_id"], name=op.f("fk_citations_matter_id_client_id")),
        sa.ForeignKeyConstraint(["source_version_id", "client_id"], ["source_versions.id", "source_versions.client_id"], name=op.f("fk_citations_source_version_id_client_id")),
        sa.ForeignKeyConstraint(["source_version_id"], ["source_versions.id"], name=op.f("fk_citations_source_version_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_citations")),
        sa.UniqueConstraint("matter_id", "source_version_id", "fingerprint", name=op.f("uq_citations_matter_id_source_version_id_fingerprint")),
    )
    op.create_index(op.f("ix_citations_client_id"), "citations", ["client_id"], unique=False)
    op.create_index(op.f("ix_citations_matter_id"), "citations", ["matter_id"], unique=False)
    op.create_index(op.f("ix_citations_source_version_id"), "citations", ["source_version_id"], unique=False)
    op.create_table(
        "document_analyses",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=False),
        sa.Column("source_version_id", sa.Uuid(), nullable=False),
        sa.Column("prompt_version", sa.String(length=40), nullable=False),
        sa.Column("status", _choice("analysis_status", "waiting", "running", "done", "partial", "failed"), nullable=False),
        sa.Column("parts", sa.Integer(), nullable=False),
        sa.Column("parts_done", sa.Integer(), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=True),
        sa.Column("error", sa.String(length=500), nullable=True),
        sa.Column("finished_at", AT, nullable=True),
        sa.Column("rejected", sa.Integer(), nullable=False),
        sa.Column("updated_at", AT, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", AT, nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_document_analyses_client_id")),
        sa.ForeignKeyConstraint(["matter_id", "client_id"], ["matters.id", "matters.client_id"], name=op.f("fk_document_analyses_matter_id_client_id")),
        sa.ForeignKeyConstraint(
            ["source_version_id", "client_id"], ["source_versions.id", "source_versions.client_id"], name=op.f("fk_document_analyses_source_version_id_client_id")
        ),
        sa.ForeignKeyConstraint(["source_version_id"], ["source_versions.id"], name=op.f("fk_document_analyses_source_version_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_analyses")),
        sa.UniqueConstraint("matter_id", "source_version_id", "prompt_version", name=op.f("uq_document_analyses_matter_id_source_version_id_prompt_version")),
    )
    op.create_index(op.f("ix_document_analyses_client_id"), "document_analyses", ["client_id"], unique=False)
    op.create_index(op.f("ix_document_analyses_matter_id"), "document_analyses", ["matter_id"], unique=False)
    op.create_index(op.f("ix_document_analyses_source_version_id"), "document_analyses", ["source_version_id"], unique=False)
    op.create_table(
        "folder_items",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=True),
        sa.Column("link_id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.String(length=300), nullable=False),
        sa.Column("path", sa.String(length=1000), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("revision", sa.String(length=300), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("modified_at", AT, nullable=True),
        sa.Column("state", _choice("folder_item_state", "waiting", "stored", "excluded", "blocked", "failed", "removed"), nullable=False),
        sa.Column("reason", sa.String(length=300), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("retry_at", AT, nullable=True),
        sa.Column("stored_revision", sa.String(length=300), nullable=True),
        sa.Column("listing", sa.String(length=40), nullable=True),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("version_id", sa.Uuid(), nullable=True),
        sa.Column("updated_at", AT, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", AT, nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_folder_items_client_id")),
        sa.ForeignKeyConstraint(["link_id", "client_id"], ["folder_links.id", "folder_links.client_id"], name=op.f("fk_folder_items_link_id_client_id")),
        sa.ForeignKeyConstraint(["matter_id", "client_id"], ["matters.id", "matters.client_id"], name=op.f("fk_folder_items_matter_id_client_id")),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], name=op.f("fk_folder_items_source_id")),
        sa.ForeignKeyConstraint(["version_id"], ["source_versions.id"], name=op.f("fk_folder_items_version_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_folder_items")),
        sa.UniqueConstraint("id", "client_id", name=op.f("uq_folder_items_id_client_id")),
        sa.UniqueConstraint("link_id", "external_id", name=op.f("uq_folder_items_link_id_external_id")),
    )
    op.create_index(op.f("ix_folder_items_client_id"), "folder_items", ["client_id"], unique=False)
    op.create_index(op.f("ix_folder_items_link_id"), "folder_items", ["link_id"], unique=False)
    op.create_index(op.f("ix_folder_items_matter_id"), "folder_items", ["matter_id"], unique=False)
    op.create_index(op.f("ix_folder_items_source_id"), "folder_items", ["source_id"], unique=False)
    op.create_table(
        "preparation_runs",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=True),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.Column("trigger", _choice("preparation_trigger", "scheduled", "late", "manual", "evidence"), nullable=False),
        sa.Column("starts_at", AT, nullable=False),
        sa.Column("status", _choice("preparation_status", "queued", "syncing", "reading", "writing", "ready", "incomplete", "failed", "cancelled"), nullable=False),
        sa.Column("deadline", AT, nullable=True),
        sa.Column("finished_at", AT, nullable=True),
        sa.Column("synced_at", AT, nullable=True),
        sa.Column("links", JSONB(), nullable=False),
        sa.Column("manifest", JSONB(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=True),
        sa.Column("coverage", JSONB(), nullable=False),
        sa.Column("unresolved", JSONB(), nullable=False),
        sa.Column("provenance", JSONB(), nullable=False),
        sa.Column("error", sa.String(length=500), nullable=True),
        sa.Column("updated_at", AT, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", AT, nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_preparation_runs_client_id")),
        sa.ForeignKeyConstraint(["meeting_id", "client_id"], ["meetings.id", "meetings.client_id"], name=op.f("fk_preparation_runs_meeting_id_client_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_preparation_runs")),
        sa.UniqueConstraint("key", name=op.f("uq_preparation_runs_key")),
    )
    op.create_index(op.f("ix_preparation_runs_client_id"), "preparation_runs", ["client_id"], unique=False)
    op.create_index(op.f("ix_preparation_runs_matter_id"), "preparation_runs", ["matter_id"], unique=False)
    op.create_index(op.f("ix_preparation_runs_meeting_id"), "preparation_runs", ["meeting_id"], unique=False)
    op.create_table(
        "source_layouts",
        sa.Column("client_id", sa.Uuid(), nullable=True),
        sa.Column("source_version_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("width", sa.Double(), nullable=True),
        sa.Column("height", sa.Double(), nullable=True),
        sa.Column("quality", sa.Double(), nullable=True),
        sa.Column("spans", JSONB(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_source_layouts_client_id")),
        sa.ForeignKeyConstraint(
            ["source_version_id", "client_id"], ["source_versions.id", "source_versions.client_id"], name=op.f("fk_source_layouts_source_version_id_client_id")
        ),
        sa.ForeignKeyConstraint(["source_version_id"], ["source_versions.id"], name=op.f("fk_source_layouts_source_version_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_layouts")),
        sa.UniqueConstraint("source_version_id", "ordinal", name=op.f("uq_source_layouts_source_version_id_ordinal")),
    )
    op.create_index(op.f("ix_source_layouts_client_id"), "source_layouts", ["client_id"], unique=False)
    op.create_index(op.f("ix_source_layouts_source_version_id"), "source_layouts", ["source_version_id"], unique=False)
    op.create_table(
        "case_documents",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("item_id", sa.Uuid(), nullable=True),
        sa.Column(
            "classification",
            _choice(
                "case_document_class",
                "unclassified",
                "statement",
                "correspondence",
                "policy",
                "template",
                "record",
                "report",
                "outcome",
                "appeal_grounds",
                "transcript",
                "media",
                "other",
            ),
            nullable=False,
        ),
        sa.Column("excluded", sa.Boolean(), nullable=False),
        sa.Column("exclusion_reason", sa.String(length=300), nullable=True),
        sa.Column("reviewed_version_id", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", AT, nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("applies_from", sa.String(length=10), nullable=True),
        sa.Column("policy_version", sa.String(length=100), nullable=True),
        sa.Column("applicability", _choice("policy_applicability", "not_checked", "applies", "does_not_apply", "uncertain"), nullable=False),
        sa.Column("applicability_note", sa.Text(), nullable=True),
        sa.Column("updated_at", AT, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", AT, nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.CheckConstraint("source_id IS NOT NULL OR item_id IS NOT NULL", name=op.f("ck_case_documents_has_document")),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_case_documents_client_id")),
        sa.ForeignKeyConstraint(["item_id"], ["folder_items.id"], name=op.f("fk_case_documents_item_id")),
        sa.ForeignKeyConstraint(["matter_id", "client_id"], ["matters.id", "matters.client_id"], name=op.f("fk_case_documents_matter_id_client_id")),
        sa.ForeignKeyConstraint(["reviewed_by"], ["users.id"], name=op.f("fk_case_documents_reviewed_by")),
        sa.ForeignKeyConstraint(["reviewed_version_id"], ["source_versions.id"], name=op.f("fk_case_documents_reviewed_version_id")),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], name=op.f("fk_case_documents_source_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_case_documents")),
        sa.UniqueConstraint("id", "client_id", name=op.f("uq_case_documents_id_client_id")),
        sa.UniqueConstraint("matter_id", "item_id", name=op.f("uq_case_documents_matter_id_item_id")),
        sa.UniqueConstraint("matter_id", "number", name=op.f("uq_case_documents_matter_id_number")),
        sa.UniqueConstraint("matter_id", "source_id", name=op.f("uq_case_documents_matter_id_source_id")),
    )
    op.create_index(op.f("ix_case_documents_client_id"), "case_documents", ["client_id"], unique=False)
    op.create_index(op.f("ix_case_documents_item_id"), "case_documents", ["item_id"], unique=False)
    op.create_index(op.f("ix_case_documents_matter_id"), "case_documents", ["matter_id"], unique=False)
    op.create_index(op.f("ix_case_documents_source_id"), "case_documents", ["source_id"], unique=False)
    op.create_table(
        "case_suggestions",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            _choice(
                "suggestion_kind",
                "chronology",
                "person",
                "allegation",
                "account",
                "supporting",
                "conflicting",
                "gap",
                "policy",
                "correspondence",
                "deadline",
                "action",
                "mitigation",
            ),
            nullable=False,
        ),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("who", sa.String(length=200), nullable=True),
        sa.Column("date", sa.String(length=30), nullable=True),
        sa.Column("about", sa.String(length=300), nullable=True),
        sa.Column("is_claim", sa.Boolean(), nullable=False),
        sa.Column("citation_id", sa.Uuid(), nullable=True),
        sa.Column("status", _choice("suggestion_status", "proposed", "accepted", "edited", "dismissed"), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("record_kind", sa.String(length=40), nullable=True),
        sa.Column("record_id", sa.Uuid(), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", AT, nullable=True),
        sa.Column("updated_at", AT, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", AT, nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["citation_id"], ["citations.id"], name=op.f("fk_case_suggestions_citation_id")),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_case_suggestions_client_id")),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], name=op.f("fk_case_suggestions_decided_by")),
        sa.ForeignKeyConstraint(["matter_id", "client_id"], ["matters.id", "matters.client_id"], name=op.f("fk_case_suggestions_matter_id_client_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_case_suggestions")),
        sa.UniqueConstraint("matter_id", "fingerprint", name=op.f("uq_case_suggestions_matter_id_fingerprint")),
    )
    op.create_index(op.f("ix_case_suggestions_citation_id"), "case_suggestions", ["citation_id"], unique=False)
    op.create_index(op.f("ix_case_suggestions_client_id"), "case_suggestions", ["client_id"], unique=False)
    op.create_index(op.f("ix_case_suggestions_matter_id"), "case_suggestions", ["matter_id"], unique=False)
    op.create_table(
        "script_versions",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=True),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("origin", _choice("script_origin", "generated", "outline", "edited", "suggestion", "amendment", "restored"), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("content", JSONB(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], name=op.f("fk_script_versions_author_id")),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_script_versions_client_id")),
        sa.ForeignKeyConstraint(["meeting_id", "client_id"], ["meetings.id", "meetings.client_id"], name=op.f("fk_script_versions_meeting_id_client_id")),
        sa.ForeignKeyConstraint(["parent_id"], ["script_versions.id"], name=op.f("fk_script_versions_parent_id")),
        sa.ForeignKeyConstraint(["run_id"], ["preparation_runs.id"], name=op.f("fk_script_versions_run_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_script_versions")),
        sa.UniqueConstraint("id", "client_id", name=op.f("uq_script_versions_id_client_id")),
        sa.UniqueConstraint("meeting_id", "number", name=op.f("uq_script_versions_meeting_id_number")),
    )
    op.create_index(op.f("ix_script_versions_client_id"), "script_versions", ["client_id"], unique=False)
    op.create_index(op.f("ix_script_versions_matter_id"), "script_versions", ["matter_id"], unique=False)
    op.create_index(op.f("ix_script_versions_meeting_id"), "script_versions", ["meeting_id"], unique=False)
    op.create_table(
        "hearing_plans",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=True),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column(
            "hearing_type",
            _choice("hearing_type", "disciplinary", "grievance", "appeal", "investigation", "witness", "capability", "sickness", "probation", "redundancy", "general"),
            nullable=False,
        ),
        sa.Column("chair", _choice("hearing_chair_choice", "undecided", "me", "someone_else"), nullable=False),
        sa.Column("chair_user_id", sa.Uuid(), nullable=True),
        sa.Column("chair_basis", sa.String(length=300), nullable=True),
        sa.Column("confirmed_at", AT, nullable=True),
        sa.Column("automation", _choice("hearing_automation", "default", "on", "off"), nullable=False),
        sa.Column("lead_minutes", sa.Integer(), nullable=True),
        sa.Column("prepare_at", AT, nullable=True),
        sa.Column("occurrence", sa.String(length=64), nullable=True),
        sa.Column("continues_id", sa.Uuid(), nullable=True),
        sa.Column(
            "state",
            _choice(
                "hearing_state",
                "needs_confirmation",
                "scheduled",
                "preparing",
                "ready",
                "incomplete",
                "failed",
                "off",
                "missed",
                "started",
                "adjourned",
                "finished",
                "cancelled",
                "duplicate",
            ),
            nullable=False,
        ),
        sa.Column("detail", sa.String(length=500), nullable=True),
        sa.Column("script_id", sa.Uuid(), nullable=True),
        sa.Column("frozen_script_id", sa.Uuid(), nullable=True),
        sa.Column("started_at", AT, nullable=True),
        sa.Column("finished_at", AT, nullable=True),
        sa.Column("progress", JSONB(), nullable=False),
        sa.Column("updated_at", AT, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", AT, nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["chair_user_id"], ["users.id"], name=op.f("fk_hearing_plans_chair_user_id")),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_hearing_plans_client_id")),
        sa.ForeignKeyConstraint(["continues_id"], ["meetings.id"], name=op.f("fk_hearing_plans_continues_id")),
        sa.ForeignKeyConstraint(["frozen_script_id"], ["script_versions.id"], name=op.f("fk_hearing_plans_frozen_script_id")),
        sa.ForeignKeyConstraint(["matter_id", "client_id"], ["matters.id", "matters.client_id"], name=op.f("fk_hearing_plans_matter_id_client_id")),
        sa.ForeignKeyConstraint(["meeting_id", "client_id"], ["meetings.id", "meetings.client_id"], name=op.f("fk_hearing_plans_meeting_id_client_id")),
        sa.ForeignKeyConstraint(["script_id"], ["script_versions.id"], name=op.f("fk_hearing_plans_script_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_hearing_plans")),
        sa.UniqueConstraint("id", "client_id", name=op.f("uq_hearing_plans_id_client_id")),
        sa.UniqueConstraint("meeting_id", name=op.f("uq_hearing_plans_meeting_id")),
    )
    op.create_index(op.f("ix_hearing_plans_client_id"), "hearing_plans", ["client_id"], unique=False)
    op.create_index(op.f("ix_hearing_plans_matter_id"), "hearing_plans", ["matter_id"], unique=False)
    op.create_index(op.f("ix_hearing_plans_meeting_id"), "hearing_plans", ["meeting_id"], unique=False)
    op.create_index(op.f("ix_hearing_plans_occurrence"), "hearing_plans", ["occurrence"], unique=False)
    op.create_index(op.f("ix_hearing_plans_prepare_at"), "hearing_plans", ["prepare_at"], unique=False)
    op.create_table(
        "hearing_record_versions",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=True),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("script_id", sa.Uuid(), nullable=True),
        sa.Column("transcript_ids", JSONB(), nullable=False),
        sa.Column("origin", _choice("record_origin", "generated", "edited", "suggestion"), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("content", JSONB(), nullable=False),
        sa.Column("provenance", JSONB(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], name=op.f("fk_hearing_record_versions_author_id")),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_hearing_record_versions_client_id")),
        sa.ForeignKeyConstraint(["meeting_id", "client_id"], ["meetings.id", "meetings.client_id"], name=op.f("fk_hearing_record_versions_meeting_id_client_id")),
        sa.ForeignKeyConstraint(["script_id"], ["script_versions.id"], name=op.f("fk_hearing_record_versions_script_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_hearing_record_versions")),
        sa.UniqueConstraint("meeting_id", "number", name=op.f("uq_hearing_record_versions_meeting_id_number")),
    )
    op.create_index(op.f("ix_hearing_record_versions_client_id"), "hearing_record_versions", ["client_id"], unique=False)
    op.create_index(op.f("ix_hearing_record_versions_matter_id"), "hearing_record_versions", ["matter_id"], unique=False)
    op.create_index(op.f("ix_hearing_record_versions_meeting_id"), "hearing_record_versions", ["meeting_id"], unique=False)
    op.create_table(
        "transcript_intakes",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=True),
        sa.Column("source_version_id", sa.Uuid(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("words_hash", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("state", _choice("intake_state", "needs_choice", "imported", "duplicate", "generated", "dismissed"), nullable=False),
        sa.Column("relation", _choice("intake_relation", "whole", "part", "corrected"), nullable=False),
        sa.Column("part", sa.Integer(), nullable=False),
        sa.Column("candidates", JSONB(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("transcript_id", sa.Uuid(), nullable=True),
        sa.Column("updated_at", AT, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", AT, nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_transcript_intakes_client_id")),
        sa.ForeignKeyConstraint(["matter_id", "client_id"], ["matters.id", "matters.client_id"], name=op.f("fk_transcript_intakes_matter_id_client_id")),
        sa.ForeignKeyConstraint(["meeting_id", "client_id"], ["meetings.id", "meetings.client_id"], name=op.f("fk_transcript_intakes_meeting_id_client_id")),
        sa.ForeignKeyConstraint(["source_version_id"], ["source_versions.id"], name=op.f("fk_transcript_intakes_source_version_id")),
        sa.ForeignKeyConstraint(["transcript_id"], ["transcript_versions.id"], name=op.f("fk_transcript_intakes_transcript_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transcript_intakes")),
        sa.UniqueConstraint("matter_id", "sha256", name=op.f("uq_transcript_intakes_matter_id_sha256")),
    )
    op.create_index(op.f("ix_transcript_intakes_client_id"), "transcript_intakes", ["client_id"], unique=False)
    op.create_index(op.f("ix_transcript_intakes_matter_id"), "transcript_intakes", ["matter_id"], unique=False)
    op.create_index(op.f("ix_transcript_intakes_meeting_id"), "transcript_intakes", ["meeting_id"], unique=False)
    op.create_index(op.f("ix_transcript_intakes_source_version_id"), "transcript_intakes", ["source_version_id"], unique=False)
    op.create_index(op.f("ix_transcript_intakes_transcript_id"), "transcript_intakes", ["transcript_id"], unique=False)
    op.create_index(op.f("ix_transcript_intakes_words_hash"), "transcript_intakes", ["words_hash"], unique=False)
    op.create_table(
        "hearing_records",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("matter_id", sa.Uuid(), nullable=True),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("state", _choice("record_state", "building", "draft", "approved", "failed"), nullable=False),
        sa.Column("detail", sa.String(length=500), nullable=True),
        sa.Column("current_id", sa.Uuid(), nullable=True),
        sa.Column("approved_id", sa.Uuid(), nullable=True),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("approved_at", AT, nullable=True),
        sa.Column("updated_at", AT, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", AT, nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["approved_by"], ["users.id"], name=op.f("fk_hearing_records_approved_by")),
        sa.ForeignKeyConstraint(["approved_id"], ["hearing_record_versions.id"], name=op.f("fk_hearing_records_approved_id")),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_hearing_records_client_id")),
        sa.ForeignKeyConstraint(["current_id"], ["hearing_record_versions.id"], name=op.f("fk_hearing_records_current_id")),
        sa.ForeignKeyConstraint(["meeting_id", "client_id"], ["meetings.id", "meetings.client_id"], name=op.f("fk_hearing_records_meeting_id_client_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_hearing_records")),
        sa.UniqueConstraint("id", "client_id", name=op.f("uq_hearing_records_id_client_id")),
        sa.UniqueConstraint("meeting_id", name=op.f("uq_hearing_records_meeting_id")),
    )
    op.create_index(op.f("ix_hearing_records_client_id"), "hearing_records", ["client_id"], unique=False)
    op.create_index(op.f("ix_hearing_records_matter_id"), "hearing_records", ["matter_id"], unique=False)
    op.create_index(op.f("ix_hearing_records_meeting_id"), "hearing_records", ["meeting_id"], unique=False)
    op.execute("""
    CREATE FUNCTION stratum_kept() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      -- An approved permanent removal deletes a row, or blanks what a script quoted from a removed document.
      IF current_setting('stratum.purge', true) = 'on' THEN
        IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
        RETURN NEW;
      END IF;
      RAISE EXCEPTION '% rows are append-only', TG_TABLE_NAME USING ERRCODE = 'restrict_violation';
    END $$""")
    # What was prepared, cited and recorded is never changed. A new version is a new row.
    for table in KEPT:
        op.execute(f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION stratum_kept()")


def downgrade() -> None:
    op.drop_index(op.f("ix_hearing_records_meeting_id"), table_name="hearing_records")
    op.drop_index(op.f("ix_hearing_records_matter_id"), table_name="hearing_records")
    op.drop_index(op.f("ix_hearing_records_client_id"), table_name="hearing_records")
    op.drop_table("hearing_records")
    op.drop_index(op.f("ix_transcript_intakes_words_hash"), table_name="transcript_intakes")
    op.drop_index(op.f("ix_transcript_intakes_transcript_id"), table_name="transcript_intakes")
    op.drop_index(op.f("ix_transcript_intakes_source_version_id"), table_name="transcript_intakes")
    op.drop_index(op.f("ix_transcript_intakes_meeting_id"), table_name="transcript_intakes")
    op.drop_index(op.f("ix_transcript_intakes_matter_id"), table_name="transcript_intakes")
    op.drop_index(op.f("ix_transcript_intakes_client_id"), table_name="transcript_intakes")
    op.drop_table("transcript_intakes")
    op.drop_index(op.f("ix_hearing_record_versions_meeting_id"), table_name="hearing_record_versions")
    op.drop_index(op.f("ix_hearing_record_versions_matter_id"), table_name="hearing_record_versions")
    op.drop_index(op.f("ix_hearing_record_versions_client_id"), table_name="hearing_record_versions")
    op.drop_table("hearing_record_versions")
    op.drop_index(op.f("ix_hearing_plans_prepare_at"), table_name="hearing_plans")
    op.drop_index(op.f("ix_hearing_plans_occurrence"), table_name="hearing_plans")
    op.drop_index(op.f("ix_hearing_plans_meeting_id"), table_name="hearing_plans")
    op.drop_index(op.f("ix_hearing_plans_matter_id"), table_name="hearing_plans")
    op.drop_index(op.f("ix_hearing_plans_client_id"), table_name="hearing_plans")
    op.drop_table("hearing_plans")
    op.drop_index(op.f("ix_script_versions_meeting_id"), table_name="script_versions")
    op.drop_index(op.f("ix_script_versions_matter_id"), table_name="script_versions")
    op.drop_index(op.f("ix_script_versions_client_id"), table_name="script_versions")
    op.drop_table("script_versions")
    op.drop_index(op.f("ix_case_suggestions_matter_id"), table_name="case_suggestions")
    op.drop_index(op.f("ix_case_suggestions_client_id"), table_name="case_suggestions")
    op.drop_index(op.f("ix_case_suggestions_citation_id"), table_name="case_suggestions")
    op.drop_table("case_suggestions")
    op.drop_index(op.f("ix_case_documents_source_id"), table_name="case_documents")
    op.drop_index(op.f("ix_case_documents_matter_id"), table_name="case_documents")
    op.drop_index(op.f("ix_case_documents_item_id"), table_name="case_documents")
    op.drop_index(op.f("ix_case_documents_client_id"), table_name="case_documents")
    op.drop_table("case_documents")
    op.drop_index(op.f("ix_source_layouts_source_version_id"), table_name="source_layouts")
    op.drop_index(op.f("ix_source_layouts_client_id"), table_name="source_layouts")
    op.drop_table("source_layouts")
    op.drop_index(op.f("ix_preparation_runs_meeting_id"), table_name="preparation_runs")
    op.drop_index(op.f("ix_preparation_runs_matter_id"), table_name="preparation_runs")
    op.drop_index(op.f("ix_preparation_runs_client_id"), table_name="preparation_runs")
    op.drop_table("preparation_runs")
    op.drop_index(op.f("ix_folder_items_source_id"), table_name="folder_items")
    op.drop_index(op.f("ix_folder_items_matter_id"), table_name="folder_items")
    op.drop_index(op.f("ix_folder_items_link_id"), table_name="folder_items")
    op.drop_index(op.f("ix_folder_items_client_id"), table_name="folder_items")
    op.drop_table("folder_items")
    op.drop_index(op.f("ix_document_analyses_source_version_id"), table_name="document_analyses")
    op.drop_index(op.f("ix_document_analyses_matter_id"), table_name="document_analyses")
    op.drop_index(op.f("ix_document_analyses_client_id"), table_name="document_analyses")
    op.drop_table("document_analyses")
    op.drop_index(op.f("ix_citations_source_version_id"), table_name="citations")
    op.drop_index(op.f("ix_citations_matter_id"), table_name="citations")
    op.drop_index(op.f("ix_citations_client_id"), table_name="citations")
    op.drop_table("citations")
    op.drop_index(op.f("ix_change_proposals_meeting_id"), table_name="change_proposals")
    op.drop_index(op.f("ix_change_proposals_matter_id"), table_name="change_proposals")
    op.drop_index(op.f("ix_change_proposals_client_id"), table_name="change_proposals")
    op.drop_table("change_proposals")
    op.drop_index(op.f("ix_chair_reviews_meeting_id"), table_name="chair_reviews")
    op.drop_index(op.f("ix_chair_reviews_matter_id"), table_name="chair_reviews")
    op.drop_index(op.f("ix_chair_reviews_client_id"), table_name="chair_reviews")
    op.drop_table("chair_reviews")
    op.drop_index(op.f("ix_library_cases_matter_id"), table_name="library_cases")
    op.drop_index(op.f("ix_library_cases_link_id"), table_name="library_cases")
    op.drop_index(op.f("ix_library_cases_client_id"), table_name="library_cases")
    op.drop_table("library_cases")
    op.drop_index("uq_folder_links_in_use", table_name="folder_links", postgresql_where=sa.text("state <> 'unlinked'"))
    op.drop_index(op.f("ix_folder_links_next_sync_at"), table_name="folder_links")
    op.drop_index(op.f("ix_folder_links_matter_id"), table_name="folder_links")
    op.drop_index(op.f("ix_folder_links_client_id"), table_name="folder_links")
    op.drop_index(op.f("ix_folder_links_account_id"), table_name="folder_links")
    op.drop_table("folder_links")
    op.execute("DROP FUNCTION stratum_kept()")
