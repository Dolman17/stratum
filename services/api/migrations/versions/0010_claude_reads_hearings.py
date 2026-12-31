"""Claude may read the documents of a hearing: whose name never goes out, and which passages were read already.

Two columns that may be empty. The previous version can still run against this database."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("hearing_plans", sa.Column("claude_names", postgresql.JSONB(), nullable=True))
    op.add_column("document_analyses", sa.Column("read_passages", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("document_analyses", "read_passages")
    op.drop_column("hearing_plans", "claude_names")
