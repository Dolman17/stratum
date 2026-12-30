"""The owner's standing approval for Claude to review the evidence of one hearing.

One column that may be empty. The previous version can still run against this database."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("hearing_plans", sa.Column("claude_approval_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f("fk_hearing_plans_claude_approval_id"), "hearing_plans", "approvals", ["claude_approval_id"], ["id"])


def downgrade() -> None:
    op.drop_constraint(op.f("fk_hearing_plans_claude_approval_id"), "hearing_plans", type_="foreignkey")
    op.drop_column("hearing_plans", "claude_approval_id")
