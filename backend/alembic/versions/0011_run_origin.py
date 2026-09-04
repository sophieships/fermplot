"""Persist one absolute origin for every timestamp-shaped run.

Revision ID: run_origin_20260903_01
Revises: curation_ident_20260903_01
Create Date: 2026-09-03

The run-origin amendment in ``docs/contracts/source-interpretation.md`` requires
timestamp-shaped rows in all three measurement layers, plus the process phases
and samples drawn on the same axis, to use one run coordinate system. Existing
repaired runs already carry that origin in ``run_start_ts_utc``; every row that
already reads elapsed hours from it is therefore left alone, and every row that
does not is restated from its own timestamp by one set-based UPDATE per table.
Coherence is measured per row because a run whose sources were each parsed
against their own file base agrees with the origin at its earliest row and
disagrees everywhere else. A run whose only absolute times are on curated rows
is a corpus run placed on the calendar by its manifest, so its origin is
``declared``. Runs with no absolute timestamp at all are relative frames, so
upload-clock boundaries are cleared instead of being preserved as scientific
time.
"""

import logging
import time

import sqlalchemy as sa
from alembic import op

revision = "run_origin_20260903_01"
down_revision = "curation_ident_20260903_01"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    """Add run origins, rebase inconsistent rows, and clear upload anchors."""
    started_at = time.perf_counter()
    op.add_column(
        "runs",
        sa.Column("origin_ts_utc", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column(
        "runs",
        sa.Column("origin_kind", sa.String(length=20), nullable=True),
    )
    op.create_check_constraint(
        "chk_runs_origin_coherent",
        "runs",
        "(origin_ts_utc IS NULL AND origin_kind IS NULL) OR "
        "(origin_ts_utc IS NOT NULL AND origin_kind IN ('declared', 'derived'))",
    )
    op.add_column(
        "data_sources",
        sa.Column("origin_provenance", sa.String(length=32), nullable=True),
    )
    op.create_check_constraint(
        "chk_data_sources_origin_provenance",
        "data_sources",
        "origin_provenance IS NULL OR origin_provenance = 'relative_frame'",
    )

    connection = op.get_bind()
    connection.exec_driver_sql(
        """
        CREATE TEMP TABLE run_origin_backfill ON COMMIT DROP AS
        WITH timestamp_points AS (
            SELECT source.run_id, raw.ts_utc, raw.time_hours, false AS curated_only
            FROM measurements_raw AS raw
            JOIN data_sources AS source ON source.id = raw.data_source_id
            WHERE raw.ts_utc IS NOT NULL
            UNION ALL
            SELECT source.run_id, normalized.ts_utc, normalized.time_hours, false
            FROM measurements_normalized AS normalized
            JOIN data_sources AS source ON source.id = normalized.data_source_id
            WHERE normalized.ts_utc IS NOT NULL
            UNION ALL
            SELECT curated.run_id, curated.ts_utc, curated.time_hours, true
            FROM measurements AS curated
            WHERE curated.run_id IS NOT NULL AND curated.ts_utc IS NOT NULL
        ), per_run AS (
            SELECT run_id,
                   min(ts_utc) AS min_ts_utc,
                   COALESCE(min(time_hours), 0.0) AS min_time_hours,
                   bool_and(curated_only) AS curated_only
            FROM timestamp_points
            GROUP BY run_id
        )
        SELECT run_row.id AS run_id,
               COALESCE(
                   run_row.run_start_ts_utc,
                   per_run.min_ts_utc - per_run.min_time_hours * INTERVAL '1 hour'
               ) AS origin_ts_utc,
               CASE WHEN per_run.curated_only THEN 'declared' ELSE 'derived' END
                   AS origin_kind
        FROM runs AS run_row
        JOIN per_run ON per_run.run_id = run_row.id
        """
    )
    connection.exec_driver_sql(
        """
        CREATE TEMP TABLE run_origin_cleared ON COMMIT DROP AS
        SELECT run_row.id AS run_id
        FROM runs AS run_row
        WHERE (run_row.run_start_ts_utc IS NOT NULL OR run_row.run_end_ts_utc IS NOT NULL)
          AND NOT EXISTS (
              SELECT 1 FROM run_origin_backfill AS backfill
              WHERE backfill.run_id = run_row.id
          )
        """
    )
    # Coherence is judged per row, not from one aggregate point: a run whose two
    # timestamp files were each parsed against their own file base is coherent at
    # its earliest row and wrong everywhere else, which is the defect #633 exists
    # to remove.
    connection.exec_driver_sql(
        """
        CREATE TEMP TABLE run_origin_deviation ON COMMIT DROP AS
        WITH timestamp_points AS (
            SELECT source.run_id, raw.ts_utc, raw.time_hours
            FROM measurements_raw AS raw
            JOIN data_sources AS source ON source.id = raw.data_source_id
            WHERE raw.ts_utc IS NOT NULL
            UNION ALL
            SELECT source.run_id, normalized.ts_utc, normalized.time_hours
            FROM measurements_normalized AS normalized
            JOIN data_sources AS source ON source.id = normalized.data_source_id
            WHERE normalized.ts_utc IS NOT NULL
            UNION ALL
            SELECT curated.run_id, curated.ts_utc, curated.time_hours
            FROM measurements AS curated
            WHERE curated.run_id IS NOT NULL AND curated.ts_utc IS NOT NULL
        )
        SELECT backfill.run_id,
               max(abs(
                   COALESCE(point.time_hours, 0.0)
                   - EXTRACT(EPOCH FROM (point.ts_utc - backfill.origin_ts_utc)) / 3600.0
               )) AS max_deviation_hours
        FROM run_origin_backfill AS backfill
        JOIN timestamp_points AS point ON point.run_id = backfill.run_id
        GROUP BY backfill.run_id
        """
    )
    counts = connection.exec_driver_sql(
        """
        SELECT
            (SELECT count(*) FROM run_origin_deviation
              WHERE max_deviation_hours <= 1e-9) AS passed,
            (SELECT count(*) FROM run_origin_deviation
              WHERE max_deviation_hours > 1e-9) AS shifted,
            (SELECT count(*) FROM run_origin_cleared) AS cleared
        """
    ).one()

    connection.exec_driver_sql(
        """
        UPDATE runs AS run_row
        SET origin_ts_utc = backfill.origin_ts_utc,
            origin_kind = backfill.origin_kind
        FROM run_origin_backfill AS backfill
        WHERE run_row.id = backfill.run_id
        """
    )
    rebased = {
        table: connection.exec_driver_sql(statement).rowcount
        for table, statement in (
            (
                "measurements_raw",
                """
                UPDATE measurements_raw AS measurement
                SET time_hours =
                        EXTRACT(EPOCH FROM (measurement.ts_utc - backfill.origin_ts_utc))
                        / 3600.0
                FROM data_sources AS source, run_origin_backfill AS backfill
                WHERE measurement.data_source_id = source.id
                  AND source.run_id = backfill.run_id
                  AND measurement.ts_utc IS NOT NULL
                  AND (
                      measurement.time_hours IS NULL
                      OR abs(
                          measurement.time_hours
                          - EXTRACT(
                              EPOCH FROM (measurement.ts_utc - backfill.origin_ts_utc)
                            ) / 3600.0
                      ) > 1e-9
                  )
                """,
            ),
            (
                "measurements_normalized",
                """
                UPDATE measurements_normalized AS measurement
                SET time_hours =
                        EXTRACT(EPOCH FROM (measurement.ts_utc - backfill.origin_ts_utc))
                        / 3600.0
                FROM data_sources AS source, run_origin_backfill AS backfill
                WHERE measurement.data_source_id = source.id
                  AND source.run_id = backfill.run_id
                  AND measurement.ts_utc IS NOT NULL
                  AND abs(
                      measurement.time_hours
                      - EXTRACT(
                          EPOCH FROM (measurement.ts_utc - backfill.origin_ts_utc)
                        ) / 3600.0
                  ) > 1e-9
                """,
            ),
            (
                "measurements",
                """
                UPDATE measurements AS measurement
                SET time_hours =
                        EXTRACT(EPOCH FROM (measurement.ts_utc - backfill.origin_ts_utc))
                        / 3600.0
                FROM run_origin_backfill AS backfill
                WHERE measurement.run_id = backfill.run_id
                  AND measurement.ts_utc IS NOT NULL
                  AND abs(
                      measurement.time_hours
                      - EXTRACT(
                          EPOCH FROM (measurement.ts_utc - backfill.origin_ts_utc)
                        ) / 3600.0
                  ) > 1e-9
                """,
            ),
        )
    }
    # Phases and samples carry both an absolute time and the elapsed hours the
    # frontend prefers, and nothing kept the two in one frame before this
    # revision, so they are restated for every run that gains an origin rather
    # than only for the runs whose measurements moved. A phase bound with no
    # timestamp of its own moves by the distance its partner moved, because
    # chk_process_phases_time_order compares the two relative bounds.
    rebased["process_phases"] = connection.exec_driver_sql(
        """
        UPDATE process_phases AS phase
        SET start_time_hours = CASE
                WHEN phase.start_ts_utc IS NOT NULL
                    THEN EXTRACT(EPOCH FROM (phase.start_ts_utc - backfill.origin_ts_utc))
                         / 3600.0
                WHEN phase.end_ts_utc IS NOT NULL
                    AND phase.end_time_hours IS NOT NULL
                    AND phase.start_time_hours IS NOT NULL
                    THEN phase.start_time_hours
                         + (EXTRACT(EPOCH FROM (phase.end_ts_utc - backfill.origin_ts_utc))
                            / 3600.0 - phase.end_time_hours)
                ELSE phase.start_time_hours
            END,
            end_time_hours = CASE
                WHEN phase.end_ts_utc IS NOT NULL
                    THEN EXTRACT(EPOCH FROM (phase.end_ts_utc - backfill.origin_ts_utc))
                         / 3600.0
                WHEN phase.start_ts_utc IS NOT NULL
                    AND phase.start_time_hours IS NOT NULL
                    AND phase.end_time_hours IS NOT NULL
                    THEN phase.end_time_hours
                         + (EXTRACT(EPOCH FROM (phase.start_ts_utc - backfill.origin_ts_utc))
                            / 3600.0 - phase.start_time_hours)
                ELSE phase.end_time_hours
            END
        FROM run_origin_backfill AS backfill
        WHERE phase.run_id = backfill.run_id
          AND (phase.start_ts_utc IS NOT NULL OR phase.end_ts_utc IS NOT NULL)
        """
    ).rowcount
    rebased["samples"] = connection.exec_driver_sql(
        """
        UPDATE samples AS sample
        SET sample_time_hours =
                EXTRACT(EPOCH FROM (sample.sample_ts_utc - backfill.origin_ts_utc)) / 3600.0
        FROM run_origin_backfill AS backfill
        WHERE sample.run_id = backfill.run_id
          AND sample.sample_ts_utc IS NOT NULL
        """
    ).rowcount
    connection.exec_driver_sql(
        """
        UPDATE data_sources AS source
        SET origin_provenance = 'relative_frame'
        WHERE source.source_kind = 'timeseries'
          AND EXISTS (
              SELECT 1 FROM measurements_raw AS measurement
              WHERE measurement.data_source_id = source.id
          )
          AND NOT EXISTS (
              SELECT 1 FROM measurements_raw AS measurement
              WHERE measurement.data_source_id = source.id
                AND measurement.ts_utc IS NOT NULL
          )
        """
    )
    # A declared origin is a physical anchor, so the relative-frame rows under it
    # get the instants the contract says they have, marked `projected` because
    # the instant is derived from the origin rather than read from the file. The
    # curated rows of such a run already carry the timestamps a previous repair
    # wrote, so only their provenance needs restating.
    projected = {
        table: connection.exec_driver_sql(statement).rowcount
        for table, statement in (
            (
                "measurements_raw",
                """
                UPDATE measurements_raw AS measurement
                SET ts_utc = backfill.origin_ts_utc
                             + measurement.time_hours * INTERVAL '1 hour'
                FROM data_sources AS source, run_origin_backfill AS backfill
                WHERE measurement.data_source_id = source.id
                  AND source.run_id = backfill.run_id
                  AND backfill.origin_kind = 'declared'
                  AND source.origin_provenance = 'relative_frame'
                  AND measurement.time_hours IS NOT NULL
                  AND measurement.ts_utc IS DISTINCT FROM
                      backfill.origin_ts_utc + measurement.time_hours * INTERVAL '1 hour'
                """,
            ),
            (
                "measurements_normalized",
                """
                UPDATE measurements_normalized AS measurement
                SET ts_utc = backfill.origin_ts_utc
                             + measurement.time_hours * INTERVAL '1 hour',
                    time_source = 'projected'
                FROM data_sources AS source, run_origin_backfill AS backfill
                WHERE measurement.data_source_id = source.id
                  AND source.run_id = backfill.run_id
                  AND backfill.origin_kind = 'declared'
                  AND source.origin_provenance = 'relative_frame'
                  AND (
                      measurement.ts_utc IS DISTINCT FROM
                          backfill.origin_ts_utc
                          + measurement.time_hours * INTERVAL '1 hour'
                      OR measurement.time_source IS DISTINCT FROM 'projected'
                  )
                """,
            ),
            (
                "measurements",
                """
                UPDATE measurements AS measurement
                SET time_source = 'projected'
                FROM measurements_normalized AS normalized,
                     data_sources AS source,
                     run_origin_backfill AS backfill
                WHERE measurement.normalized_measurement_id = normalized.id
                  AND normalized.data_source_id = source.id
                  AND source.run_id = backfill.run_id
                  AND measurement.run_id = backfill.run_id
                  AND backfill.origin_kind = 'declared'
                  AND source.origin_provenance = 'relative_frame'
                  AND measurement.time_source IS DISTINCT FROM 'projected'
                """,
            ),
        )
    }
    # The boundaries now mean exactly what refresh_run_temporal_boundaries means
    # by them: the origin, and the latest absolute curated measurement.
    connection.exec_driver_sql(
        """
        UPDATE runs AS run_row
        SET run_start_ts_utc = backfill.origin_ts_utc,
            run_end_ts_utc = COALESCE(
                (
                    SELECT max(curated.ts_utc)
                    FROM measurements AS curated
                    WHERE curated.run_id = run_row.id AND curated.ts_utc IS NOT NULL
                ),
                backfill.origin_ts_utc
            )
        FROM run_origin_backfill AS backfill
        WHERE run_row.id = backfill.run_id
        """
    )
    connection.exec_driver_sql(
        """
        UPDATE runs AS run_row
        SET origin_ts_utc = NULL,
            origin_kind = NULL,
            run_start_ts_utc = NULL,
            run_end_ts_utc = NULL
        FROM run_origin_cleared AS cleared
        WHERE run_row.id = cleared.run_id
        """
    )
    # Every run this revision touched is a new scientific state, so readers
    # holding a `?rev=N` URL must see it as stale.
    connection.exec_driver_sql(
        """
        UPDATE runs AS run_row
        SET data_revision = run_row.data_revision + 1
        WHERE run_row.id IN (SELECT run_id FROM run_origin_backfill)
           OR run_row.id IN (SELECT run_id FROM run_origin_cleared)
        """
    )
    logger.warning(
        "Run origin consistency: %s passed / %s shifted / %s cleared; "
        "rows restated %s; rows projected %s in %.3fs",
        counts.passed,
        counts.shifted,
        counts.cleared,
        " ".join(f"{table}={count}" for table, count in rebased.items()),
        " ".join(f"{table}={count}" for table, count in projected.items()),
        time.perf_counter() - started_at,
    )


def downgrade() -> None:
    """Drop the run-origin schema only, in a disposable migration-test database.

    The upgrade rewrites elapsed hours, run boundaries, and data revisions in
    place, and the pre-upgrade values are not recorded anywhere; this downgrade
    removes the columns and constraints and restores none of them.
    """
    op.drop_constraint(
        "chk_data_sources_origin_provenance",
        "data_sources",
        type_="check",
    )
    op.drop_column("data_sources", "origin_provenance")
    op.drop_constraint("chk_runs_origin_coherent", "runs", type_="check")
    op.drop_column("runs", "origin_kind")
    op.drop_column("runs", "origin_ts_utc")
