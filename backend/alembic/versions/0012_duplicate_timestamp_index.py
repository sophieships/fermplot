"""Make one metric per instant per generation a database guarantee.

Revision ID: dup_ts_index_20260904_01
Revises: run_origin_20260903_01
Create Date: 2026-09-04

The parser now rejects a timestamp-shaped source that reports one metric column
twice at one instant (docs/contracts/source-interpretation.md, "Duplicate
timestamp amendment (2026-09-04)"). A partial unique index on
``(ingestion_job_id, measurement_type_id, ts_utc)`` makes that guarantee hold for
every writer, not only for the CSV parser. Relative rows have no instant, keep
``ts_utc NULL``, and are outside the index by design: a repeated ``Time (h)``
value is flagged, not refused.

A row whose ``ingestion_job_id`` is NULL predates generation lineage. NULLs are
distinct in a unique index, so those rows can never collide and the refusal check
below ignores them for the same reason.

The upgrade refuses to run while any covered triple is already duplicated, and
names them. Nothing is deleted or collapsed: choosing which of two recorded
observations to discard is not a migration's decision.
"""

import sqlalchemy as sa
from alembic import op

revision = "dup_ts_index_20260904_01"
down_revision = "run_origin_20260903_01"
branch_labels = None
depends_on = None

_INDEX = "uq_measurements_generation_metric_instant"


def _refuse_duplicate_instants() -> None:
    duplicates = (
        op.get_bind()
        .execute(
            sa.text(
                """
                SELECT measurement.ingestion_job_id,
                       metric.code AS metric_code,
                       measurement.ts_utc,
                       count(*) AS row_count
                FROM measurements AS measurement
                JOIN measurement_types AS metric
                    ON metric.id = measurement.measurement_type_id
                WHERE measurement.ts_utc IS NOT NULL
                  AND measurement.ingestion_job_id IS NOT NULL
                GROUP BY measurement.ingestion_job_id, metric.code, measurement.ts_utc
                HAVING count(*) > 1
                ORDER BY measurement.ingestion_job_id, metric.code, measurement.ts_utc
                """
            )
        )
        .all()
    )
    if duplicates:
        triples = [
            f"(job {row.ingestion_job_id}, metric {row.metric_code}, "
            f"{row.ts_utc.isoformat()}: {row.row_count} rows)"
            for row in duplicates
        ]
        raise RuntimeError(
            "measurements already hold one metric at one instant more than once within "
            "an ingestion generation; correct or reprocess these before upgrading: "
            + ", ".join(triples)
        )


def upgrade() -> None:
    """Refuse existing duplicate instants, then enforce uniqueness for new ones."""
    _refuse_duplicate_instants()
    op.create_index(
        _INDEX,
        "measurements",
        ["ingestion_job_id", "measurement_type_id", "ts_utc"],
        unique=True,
        postgresql_where=sa.text("ts_utc IS NOT NULL"),
    )


def downgrade() -> None:
    """Drop the guarantee for disposable test databases."""
    op.drop_index(_INDEX, table_name="measurements")
