"""Synchronisation between two calendars: the pairs, the approved policies, and what waits for a decision.

Only additions, and one list of allowed values that becomes longer. Nothing is switched on."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

STATE = "ck_calendar_links_calendar_link_state"
AT = sa.DateTime(timezone=True)


def _choice(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=40)


def _states(*values: str) -> None:
    op.drop_constraint(op.f(STATE), "calendar_links", type_="check")
    op.create_check_constraint(op.f(STATE), "calendar_links", f"state IN ({', '.join(repr(v) for v in values)})")


def upgrade() -> None:
    op.add_column("calendars", sa.Column("reading_until", AT, nullable=True))
    op.create_table(
        "calendar_syncs",
        sa.Column("first_calendar_id", sa.Uuid(), nullable=False),
        sa.Column("second_calendar_id", sa.Uuid(), nullable=False),
        sa.Column("rules", JSONB(), nullable=False),
        sa.Column("state", _choice("calendar_sync_state", "draft", "active", "paused", "held"), nullable=False),
        sa.Column("held_reason", sa.String(500), nullable=True),
        sa.Column("policy_id", sa.Uuid(), nullable=True),
        sa.Column("awaiting", JSONB(), nullable=False),
        sa.Column("lock_number", sa.Integer(), nullable=False),
        sa.Column("locked_until", AT, nullable=True),
        sa.Column("next_run_at", AT, nullable=True),
        sa.Column("last_success_at", AT, nullable=True),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("failing_since", AT, nullable=True),
        sa.Column("updated_at", AT, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", AT, nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["first_calendar_id"], ["calendars.id"], name=op.f("fk_calendar_syncs_first_calendar_id")),
        sa.ForeignKeyConstraint(["second_calendar_id"], ["calendars.id"], name=op.f("fk_calendar_syncs_second_calendar_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calendar_syncs")),
    )
    op.create_table(
        "calendar_sync_policies",
        sa.Column("sync_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("rules", JSONB(), nullable=False),
        sa.Column("approval_id", sa.Uuid(), nullable=False),
        sa.Column("expires_at", AT, nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["sync_id"], ["calendar_syncs.id"], name=op.f("fk_calendar_sync_policies_sync_id")),
        sa.ForeignKeyConstraint(["approval_id"], ["approvals.id"], name=op.f("fk_calendar_sync_policies_approval_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calendar_sync_policies")),
        sa.UniqueConstraint("sync_id", "number", name=op.f("uq_calendar_sync_policies_sync_id_number")),
        sa.UniqueConstraint("approval_id", name=op.f("uq_calendar_sync_policies_approval_id")),
    )
    op.create_foreign_key(op.f("fk_calendar_syncs_policy_id"), "calendar_syncs", "calendar_sync_policies", ["policy_id"], ["id"])
    op.create_table(
        "calendar_conflicts",
        sa.Column("sync_id", sa.Uuid(), nullable=False),
        sa.Column("link_id", sa.Uuid(), nullable=True),
        sa.Column("calendar_id", sa.Uuid(), nullable=True),
        sa.Column("external_id", sa.String(500), nullable=True),
        sa.Column("kind", _choice("calendar_conflict_kind", "copy_changed", "both_changed", "copy_deleted", "unknown_copy", "uncertain", "failed"), nullable=False),
        sa.Column("open_key", sa.String(64), nullable=True),
        sa.Column("choice", sa.String(40), nullable=True),
        sa.Column("settled_at", AT, nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.ForeignKeyConstraint(["sync_id"], ["calendar_syncs.id"], name=op.f("fk_calendar_conflicts_sync_id")),
        sa.ForeignKeyConstraint(["link_id"], ["calendar_links.id"], name=op.f("fk_calendar_conflicts_link_id")),
        sa.ForeignKeyConstraint(["calendar_id"], ["calendars.id"], name=op.f("fk_calendar_conflicts_calendar_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calendar_conflicts")),
        sa.UniqueConstraint("open_key", name=op.f("uq_calendar_conflicts_open_key")),
    )
    op.create_index(op.f("ix_calendar_conflicts_sync_id"), "calendar_conflicts", ["sync_id"])
    op.create_index(op.f("ix_calendar_conflicts_link_id"), "calendar_conflicts", ["link_id"])
    op.add_column("calendar_links", sa.Column("sync_id", sa.Uuid(), nullable=True))
    op.add_column("calendar_links", sa.Column("wanted", sa.String(64), nullable=True))
    op.add_column("calendar_links", sa.Column("failures", sa.Integer(), nullable=False, server_default="0"))
    op.create_foreign_key(op.f("fk_calendar_links_sync_id"), "calendar_links", "calendar_syncs", ["sync_id"], ["id"])
    op.create_index(op.f("ix_calendar_links_sync_id"), "calendar_links", ["sync_id"])
    _states("pending", "active", "removed", "held", "deleted", "kept")
    op.add_column("sync_runs", sa.Column("sync_id", sa.Uuid(), nullable=True))
    op.add_column("sync_runs", sa.Column("is_trial", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("sync_runs", sa.Column("proposals", JSONB(), nullable=False, server_default="[]"))
    op.create_foreign_key(op.f("fk_sync_runs_sync_id"), "sync_runs", "calendar_syncs", ["sync_id"], ["id"])
    op.create_index(op.f("ix_sync_runs_sync_id"), "sync_runs", ["sync_id"])


def downgrade() -> None:
    """Forgets the pairs, the policies and what was decided. The copies stay in the calendars, and are still recognised."""
    op.drop_index(op.f("ix_sync_runs_sync_id"), "sync_runs")
    op.drop_constraint(op.f("fk_sync_runs_sync_id"), "sync_runs", type_="foreignkey")
    for column in ("proposals", "is_trial", "sync_id"):
        op.drop_column("sync_runs", column)
    op.execute("UPDATE calendar_links SET state = 'held' WHERE state IN ('deleted', 'kept')")
    _states("pending", "active", "removed", "held")
    op.drop_index(op.f("ix_calendar_links_sync_id"), "calendar_links")
    op.drop_constraint(op.f("fk_calendar_links_sync_id"), "calendar_links", type_="foreignkey")
    for column in ("failures", "wanted", "sync_id"):
        op.drop_column("calendar_links", column)
    op.drop_table("calendar_conflicts")
    op.drop_constraint(op.f("fk_calendar_syncs_policy_id"), "calendar_syncs", type_="foreignkey")
    op.drop_table("calendar_sync_policies")
    op.drop_table("calendar_syncs")
    op.drop_column("calendars", "reading_until")
