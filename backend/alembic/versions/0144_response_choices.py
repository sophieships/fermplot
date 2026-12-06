"""Add choice records to immutable response specification versions.

Resolver version 11 makes existing results stale for resolver_changed. The
system recompute republishes them with choices after deployment. Alpha needs
no corpus reload.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "response_choices_20261206"
down_revision = "withdrawal_kinds_20261206_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Store authored choices alongside new specifications."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("experiment_response_spec_versions", sa.Column("choices", JSONB()))


def downgrade() -> None:
    """Drop specification choice stamps while preserving retained results."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column("experiment_response_spec_versions", "choices")
