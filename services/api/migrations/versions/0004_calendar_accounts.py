"""Calendars at each provider, and which application an account signed in through."""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("integration_accounts", sa.Column("application", sa.String(40), nullable=True))
    op.create_table(
        "calendars",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.String(1000), nullable=False),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("colour", sa.String(20), nullable=True),
        sa.Column("timezone", sa.String(60), nullable=True),
        sa.Column("access", sa.Enum("owner", "writer", "reader", "free_busy", name="calendar_access", native_enum=False, create_constraint=True, length=40), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False),
        sa.Column("missing_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["account_id"], ["integration_accounts.id"], name=op.f("fk_calendars_account_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calendars")),
        sa.UniqueConstraint("account_id", "external_id", name=op.f("uq_calendars_account_id_external_id")),
    )


def downgrade() -> None:
    """Forgets the lists of calendars. Personal Microsoft accounts lose their sign-in, because the older version would renew it through the Teams application."""
    op.drop_table("calendars")
    op.execute("UPDATE integration_accounts SET token = NULL, token_expires_at = NULL, status = 'disconnected', capabilities = '{}' WHERE application IS NOT NULL")
    op.drop_column("integration_accounts", "application")
