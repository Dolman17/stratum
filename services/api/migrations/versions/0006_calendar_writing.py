"""What writing to calendars needs: test calendars, Stratum's label on an event, and links between an event and its copy.

Only additions. Nothing is switched on. Every event is read once more, to fill the new columns."""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("calendars", sa.Column("is_test", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("calendar_events", sa.Column("is_organiser", sa.Boolean(), nullable=True))
    op.add_column("calendar_events", sa.Column("label", sa.String(100), nullable=True))
    op.create_index(op.f("ix_calendar_events_label"), "calendar_events", ["label"])
    op.create_table(
        "calendar_links",
        sa.Column("source_calendar_id", sa.Uuid(), nullable=False),
        sa.Column("source_external_id", sa.String(500), nullable=False),
        sa.Column("target_calendar_id", sa.Uuid(), nullable=False),
        sa.Column("target_external_id", sa.String(500), nullable=True),
        sa.Column("label", sa.String(100), nullable=False),
        sa.Column("source_version", sa.String(500), nullable=True),
        sa.Column("target_version", sa.String(500), nullable=True),
        sa.Column("fingerprint", sa.String(64), nullable=True),
        sa.Column("state", sa.Enum("pending", "active", "removed", "held", name="calendar_link_state", native_enum=False, create_constraint=True, length=40), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["source_calendar_id"], ["calendars.id"], name=op.f("fk_calendar_links_source_calendar_id")),
        sa.ForeignKeyConstraint(["target_calendar_id"], ["calendars.id"], name=op.f("fk_calendar_links_target_calendar_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calendar_links")),
        sa.UniqueConstraint("source_calendar_id", "source_external_id", "target_calendar_id", name=op.f("uq_calendar_links_source")),
        sa.UniqueConstraint("target_calendar_id", "target_external_id", name=op.f("uq_calendar_links_target")),
        sa.UniqueConstraint("label", name=op.f("uq_calendar_links_label")),
    )
    op.execute("UPDATE calendar_events SET change_version = NULL")
    op.execute("UPDATE calendars SET full_read_at = NULL")


def downgrade() -> None:
    """Forgets which events are copies. Safe only while writing has never been switched on."""
    op.drop_table("calendar_links")
    op.drop_index(op.f("ix_calendar_events_label"), "calendar_events")
    op.drop_column("calendar_events", "label")
    op.drop_column("calendar_events", "is_organiser")
    op.drop_column("calendars", "is_test")
