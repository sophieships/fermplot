"""Store one duration per run, read by the run list, its sort, comparison and run detail.

The backfill computes what ``refresh_run_temporal_boundaries`` writes. A run with an
origin lasts from the origin to its latest timestamped measurement of any quality, and
is NULL without one. A run without an origin lasts until its largest finite good or
suspect ``time_hours``. A negative value is stored as NULL. The backfill is one UPDATE
of ``runs`` that reads ``measurements`` through its run indexes and computes the same
value when run again.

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
            WHEN origin_ts_utc IS NOT NULL THEN (
                SELECT EXTRACT(EPOCH FROM max(m.ts_utc) - runs.origin_ts_utc) / 3600.0
                FROM measurements m
                WHERE m.run_id = runs.id
                HAVING max(m.ts_utc) >= runs.origin_ts_utc
            )
            ELSE (
                SELECT max(m.time_hours)
                FROM measurements m
                WHERE m.run_id = runs.id
                    AND m.quality IN ('good', 'suspect')
                    AND m.time_hours <> 'NaN'::double precision
                HAVING max(m.time_hours) >= 0
            )
        END
        """
    )


def downgrade() -> None:
    """Drop the column; every value is derived from rows that stay."""
    op.drop_column("runs", "duration_hours")
