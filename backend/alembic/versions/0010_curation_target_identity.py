"""Give curated corrections stable identities that survive reprocessing.

Revision ID: curation_ident_20260903_01
Revises: unit_ratios_20260903_01
Create Date: 2026-09-03

Curated measurement UUIDs belong to one ingestion generation, so the existing
``affected_measurement_ids`` ledger cannot find replacement rows after a source
is reprocessed. ``target_identity`` stores the raw source coordinates and a
metric/time fallback required by docs/contracts/measurement-rw.md, "Correction
identity and replay-on-reprocess amendment (2026-09-02)".

The set-based backfill preserves affected-id order. A row that still exists but
has no raw lineage receives a secondary identity; a row that is already gone
receives an explicit unresolved marker instead of a silent null.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "curation_ident_20260903_01"
down_revision = "unit_ratios_20260903_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add and backfill stable target identities for existing curation actions."""
    op.add_column(
        "curation_actions",
        sa.Column("target_identity", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.execute(
        """
        WITH action_targets AS (
            SELECT
                action.id AS action_id,
                target.ordinality,
                CASE
                    WHEN raw.id IS NOT NULL THEN
                        jsonb_build_object(
                            'kind', 'measurement',
                            'primary', jsonb_build_object(
                                'data_source_id', raw.data_source_id::text,
                                'row_index', raw.row_index,
                                'column_name', raw.column_name
                            ),
                            'secondary', CASE
                                WHEN measurement.ts_utc IS NOT NULL THEN
                                    jsonb_build_object(
                                        'measurement_type_id',
                                        measurement.measurement_type_id::text,
                                        'ts_utc', measurement.ts_utc
                                    )
                                ELSE
                                    jsonb_build_object(
                                        'measurement_type_id',
                                        measurement.measurement_type_id::text,
                                        'time_hours', measurement.time_hours
                                    )
                            END
                        )
                    WHEN measurement.id IS NOT NULL THEN
                        jsonb_build_object(
                            'kind', 'measurement',
                            'secondary', CASE
                                WHEN measurement.ts_utc IS NOT NULL THEN
                                    jsonb_build_object(
                                        'measurement_type_id',
                                        measurement.measurement_type_id::text,
                                        'ts_utc', measurement.ts_utc
                                    )
                                ELSE
                                    jsonb_build_object(
                                        'measurement_type_id',
                                        measurement.measurement_type_id::text,
                                        'time_hours', measurement.time_hours
                                    )
                            END
                        )
                    ELSE jsonb_build_object('kind', 'unresolved')
                END AS identity
            FROM curation_actions AS action
            CROSS JOIN LATERAL jsonb_array_elements_text(
                action.affected_measurement_ids
            ) WITH ORDINALITY AS target(measurement_id, ordinality)
            LEFT JOIN measurements AS measurement
                ON measurement.id::text = target.measurement_id
            LEFT JOIN measurements_normalized AS normalized
                ON normalized.id = measurement.normalized_measurement_id
            LEFT JOIN measurements_raw AS raw
                ON raw.id = normalized.raw_measurement_id
            WHERE jsonb_typeof(action.affected_measurement_ids) = 'array'
              AND jsonb_array_length(action.affected_measurement_ids) > 0
        ),
        identities AS (
            SELECT
                action_id,
                jsonb_agg(identity ORDER BY ordinality) AS target_identity
            FROM action_targets
            GROUP BY action_id
        )
        UPDATE curation_actions AS action
        SET target_identity = identities.target_identity
        FROM identities
        WHERE action.id = identities.action_id
        """
    )
    op.execute(
        """
        UPDATE curation_actions
        SET target_identity = jsonb_build_array(
            jsonb_build_object(
                'kind', 'column',
                'data_source_id', audit_target_metadata->>'data_source_id',
                'column_name', audit_target_metadata->>'column_name'
            )
        )
        WHERE action_type = 'remap_metric'
          AND target_identity IS NULL
          AND jsonb_typeof(audit_target_metadata) = 'object'
          AND NULLIF(audit_target_metadata->>'data_source_id', '') IS NOT NULL
          AND NULLIF(audit_target_metadata->>'column_name', '') IS NOT NULL
        """
    )


def downgrade() -> None:
    """Remove stable target identities from disposable test databases."""
    op.drop_column("curation_actions", "target_identity")
