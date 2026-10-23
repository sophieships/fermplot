"""Store one duration per run, read by the run list, its sort, comparison and run detail.

A run with an origin keeps the span of its stored boundaries. A run without one has
no boundaries, so its duration is the largest good or suspect ``time_hours``, which is
measured from 0 h like the boundary span. A negative value is stored as NULL, as the
list showed it. The backfill is one UPDATE of ``runs``; it only reads ``measurements``
through ``idx_measurements_run_time`` and computes the same value when run again.

Revision ID: run_duration_20261022_01
Revises: interp_options_20261015_01
Create Date: 2026-10-22
"""

import sqlalchemy as sa
from alembic import op

revision = "run_duration_20261022_01"
down_revision = "interp_options_20261015_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the nullable column and backfill it in one set-based statement."""
    op.add_column("runs", sa.Column("duration_hours", sa.Float(), nullable=True))
    op.execute(
        """
        UPDATE runs SET duration_hours = CASE
            WHEN origin_ts_utc IS NOT NULL THEN
                CASE WHEN run_end_ts_utc >= run_start_ts_utc
                    THEN EXTRACT(EPOCH FROM run_end_ts_utc - run_start_ts_utc) / 3600.0
                END
            ELSE (
                SELECT max(m.time_hours)
                FROM measurements m
                WHERE m.run_id = runs.id AND m.quality IN ('good', 'suspect')
                HAVING max(m.time_hours) >= 0
            )
        END
        """
    )


def downgrade() -> None:
    """Drop the column; every value is derived from rows that stay."""
    op.drop_column("runs", "duration_hours")
