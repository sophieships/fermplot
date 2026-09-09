"""Fill missing sample elapsed hours from the owning run's established origin.

Revision ID: sample_hours_20260908_01
Revises: screening_imports_20260906_01
Create Date: 2026-09-08
"""

from alembic import op

revision = "sample_hours_20260908_01"
down_revision = "screening_imports_20260906_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Project timestamp-only samples and advance each changed run once."""
    op.execute("""
        WITH locked_runs AS MATERIALIZED (
            SELECT r.id, r.origin_ts_utc
            FROM runs r
            WHERE r.origin_ts_utc IS NOT NULL
              AND EXISTS (
                  SELECT 1 FROM samples s
                  WHERE s.run_id = r.id
                    AND s.sample_time_hours IS NULL
                    AND s.sample_ts_utc IS NOT NULL
              )
            ORDER BY r.id
            FOR UPDATE
        ), repaired AS (
            UPDATE samples s
            SET sample_time_hours =
                EXTRACT(EPOCH FROM (s.sample_ts_utc - r.origin_ts_utc)) / 3600.0
            FROM locked_runs r
            WHERE s.run_id = r.id
              AND s.sample_time_hours IS NULL
              AND s.sample_ts_utc IS NOT NULL
            RETURNING s.run_id
        )
        UPDATE runs
        SET data_revision = data_revision + 1
        WHERE id IN (SELECT run_id FROM repaired)
    """)


def downgrade() -> None:
    """Keep repaired coordinates and monotonic revisions when reverting code."""
