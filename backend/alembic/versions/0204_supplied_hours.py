"""Retain entered hours separately from the current run clock.

Alpha needs no corpus reload. Once a clock is in place a projected hour
cannot reliably be distinguished from an entered hour in older rows.
"""

import sqlalchemy as sa
from alembic import op

revision = "supplied_hours_20270101"
down_revision = "process_units_20261231"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("samples", sa.Column("manual_time_hours", sa.Float()))
    op.add_column("process_phases", sa.Column("supplied_start_hours", sa.Float()))
    op.add_column("process_phases", sa.Column("supplied_end_hours", sa.Float()))
    op.execute("""
        UPDATE samples s SET manual_time_hours = CASE
            WHEN jsonb_path_exists(s.correction_history, '$[*].after.sample_time_hours')
            THEN (jsonb_path_query_array(s.correction_history, '$[*].after.sample_time_hours')->>-1)::float
            ELSE s.sample_time_hours END
        FROM runs r WHERE r.id = s.run_id AND s.sample_time_hours IS NOT NULL
          AND (jsonb_path_exists(s.correction_history, '$[*].after.sample_time_hours')
               OR ((r.origin_ts_utc IS NULL OR s.sample_ts_utc IS NULL)
                   AND s.source_type IS DISTINCT FROM 'csv_upload' AND NOT EXISTS (
                   SELECT FROM sample_imports i WHERE i.sample_id = s.id
                     AND NOT coalesce(i.reported->'manual' ? 'sample_time_hours', false)
               )))
    """)
    op.execute("""
        UPDATE removed_source_rows SET payload = payload || jsonb_build_object(
            'manual_time_hours',
            jsonb_path_query_array(payload, '$.correction_history[*].after.sample_time_hours')->-1
        )
        WHERE kind = 'samples'
    """)
    op.execute("""
        UPDATE process_phases p SET
            supplied_start_hours = CASE WHEN r.origin_ts_utc IS NULL OR p.start_ts_utc IS NULL
                                        THEN p.start_time_hours END,
            supplied_end_hours = CASE WHEN r.origin_ts_utc IS NULL OR p.end_ts_utc IS NULL
                                      THEN p.end_time_hours END
        FROM runs r WHERE r.id = p.run_id
    """)


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("""
        SELECT EXISTS (SELECT FROM samples WHERE manual_time_hours IS NOT NULL)
            OR EXISTS (SELECT FROM process_phases WHERE supplied_start_hours IS NOT NULL
                                                     OR supplied_end_hours IS NOT NULL)
            OR EXISTS (SELECT FROM removed_source_rows WHERE kind = 'samples'
                       AND payload->>'manual_time_hours' IS NOT NULL)
    """)
    ):
        raise RuntimeError("Downgrade would discard supplied hours")
    op.execute(
        "UPDATE removed_source_rows SET payload = payload - 'manual_time_hours' WHERE kind = 'samples'"
    )
    op.drop_column("process_phases", "supplied_end_hours")
    op.drop_column("process_phases", "supplied_start_hours")
    op.drop_column("samples", "manual_time_hours")
