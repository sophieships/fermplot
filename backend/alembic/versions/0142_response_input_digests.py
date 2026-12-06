"""Store catalogue and approval digests with published scalar results.

Alpha needs no corpus reload. The first system sweep recomputes every result once.
"""

import sqlalchemy as sa
from alembic import op

revision = "response_input_digests_20261206"
down_revision = "system_recompute_20261206_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add nullable result digests and start a fresh sweep on deployment."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("analysis_results", sa.Column("catalogue_digest", sa.String(64)))
    op.add_column("analysis_results", sa.Column("plan_approval_digest", sa.String(64)))
    op.execute("""
        UPDATE system_recompute_state
        SET swept_generation = NULL, sweeping_generation = NULL, status = 'sweeping',
            blocked_reason = NULL, progress = '{}'::jsonb, checked_at = NULL, settled_at = NULL,
            started_at = CURRENT_TIMESTAMP
        WHERE id = 1
    """)


def downgrade() -> None:
    """Drop the derived digests, preserving the retained result and evidence."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column("analysis_results", "plan_approval_digest")
    op.drop_column("analysis_results", "catalogue_digest")
