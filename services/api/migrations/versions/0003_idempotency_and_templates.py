"""Idempotency keys for repeated requests, and a source kind for Word templates."""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

KINDS = ("document", "email", "attachment", "audio", "transcript", "policy", "note", "bundle")
CHECK = "ck_sources_source_kind"


def _kinds(values: tuple[str, ...]) -> None:
    op.execute(f"ALTER TABLE sources DROP CONSTRAINT {CHECK}")
    listed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE sources ADD CONSTRAINT {CHECK} CHECK (kind IN ({listed}))")


def upgrade() -> None:
    op.create_table(
        "idempotency_keys",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(100), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.Integer(), nullable=True),
        sa.Column("reply", sa.LargeBinary(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_idempotency_keys_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "key", name=op.f("pk_idempotency_keys")),
    )
    op.create_index(op.f("ix_idempotency_keys_created_at"), "idempotency_keys", ["created_at"])
    _kinds((*KINDS, "template"))


def downgrade() -> None:
    op.execute("UPDATE sources SET kind = 'document' WHERE kind = 'template'")
    _kinds(KINDS)
    op.drop_table("idempotency_keys")
