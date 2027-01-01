"""Which version of a policy applied, as Stratum worked it out from dates. What a person says is kept apart and always counts first.

One column that may be empty. The previous version can still run against this database."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("case_documents", sa.Column("policy_check", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("case_documents", "policy_check")
