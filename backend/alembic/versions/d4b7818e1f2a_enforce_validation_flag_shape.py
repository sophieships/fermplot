"""Enforce normalized validation flag structure.

Revision ID: d4b7818e1f2a
Revises: a96d4ca3a8f1
Create Date: 2026-03-24 10:00:00.000000
"""

from alembic import op


revision = "d4b7818e1f2a"
down_revision = "f3a8c7e2d1b4"
branch_labels = None
depends_on = None


VALIDATION_FLAGS_FUNCTION = """
CREATE OR REPLACE FUNCTION fermplot_validation_flags_are_valid(flags jsonb)
RETURNS boolean
LANGUAGE sql
IMMUTABLE
AS $$
    SELECT CASE
        WHEN flags IS NULL THEN TRUE
        WHEN jsonb_typeof(flags) <> 'array' THEN FALSE
        ELSE NOT EXISTS (
            SELECT 1
            FROM jsonb_array_elements(flags) AS flag
            WHERE jsonb_typeof(flag) <> 'object'
                OR NOT (
                    flag ? 'rule'
                    AND flag ? 'severity'
                    AND flag ? 'message'
                    AND flag ? 'params'
                )
                OR jsonb_typeof(flag -> 'rule') <> 'string'
                OR jsonb_typeof(flag -> 'severity') <> 'string'
                OR (flag ->> 'severity') NOT IN ('info', 'warn', 'error')
                OR jsonb_typeof(flag -> 'message') <> 'string'
                OR jsonb_typeof(flag -> 'params') <> 'object'
        )
    END
$$;
"""


def upgrade() -> None:
    """Backfill legacy flag payloads and enforce the shared flag contract."""
    op.execute(VALIDATION_FLAGS_FUNCTION)

    op.execute(
        """
        UPDATE measurements_normalized
        SET validation_flags = COALESCE(
            (
                SELECT jsonb_agg(
                    jsonb_build_object(
                        'rule', flag.key,
                        'severity', CASE
                            WHEN flag.key IN ('below_range', 'above_range') THEN 'warn'
                            ELSE 'info'
                        END,
                        'message', CASE flag.key
                            WHEN 'below_range' THEN 'Value fell below the configured minimum'
                            WHEN 'above_range' THEN 'Value exceeds the configured maximum'
                            ELSE 'Validation rule triggered'
                        END,
                        'params', CASE
                            WHEN jsonb_typeof(flag.value) = 'object' THEN flag.value
                            ELSE jsonb_build_object('value', flag.value)
                        END
                    )
                    ORDER BY flag.key
                )
                FROM jsonb_each(validation_flags) AS flag(key, value)
            ),
            '[]'::jsonb
        )
        WHERE validation_flags IS NOT NULL
            AND jsonb_typeof(validation_flags) = 'object'
        """
    )

    # Pre-flight: detect rows that weren't backfilled (non-object, non-null, non-array)
    op.execute(
        """
        DO $$
        DECLARE
            bad_count integer;
        BEGIN
            SELECT count(*) INTO bad_count
            FROM measurements_normalized
            WHERE validation_flags IS NOT NULL
                AND NOT fermplot_validation_flags_are_valid(validation_flags);
            IF bad_count > 0 THEN
                RAISE EXCEPTION
                    '% rows have non-conforming validation_flags — inspect with: '
                    'SELECT id, jsonb_typeof(validation_flags) FROM measurements_normalized '
                    'WHERE NOT fermplot_validation_flags_are_valid(validation_flags)',
                    bad_count;
            END IF;
        END $$;
        """
    )

    op.execute(
        """
        ALTER TABLE measurements_normalized
        DROP CONSTRAINT IF EXISTS chk_measurements_normalized_validation_flags
        """
    )
    op.execute(
        """
        ALTER TABLE measurements_normalized
        ADD CONSTRAINT chk_measurements_normalized_validation_flags
        CHECK (fermplot_validation_flags_are_valid(validation_flags))
        """
    )


def downgrade() -> None:
    """Remove the validation flag contract constraint and restore legacy payload shape."""
    op.execute(
        """
        ALTER TABLE measurements_normalized
        DROP CONSTRAINT IF EXISTS chk_measurements_normalized_validation_flags
        """
    )

    op.execute(
        """
        UPDATE measurements_normalized
        SET validation_flags = COALESCE(
            (
                SELECT jsonb_object_agg(
                    flag ->> 'rule',
                    COALESCE(flag -> 'params', '{}'::jsonb)
                )
                FROM jsonb_array_elements(validation_flags) AS flag
            ),
            '{}'::jsonb
        )
        WHERE validation_flags IS NOT NULL
            AND jsonb_typeof(validation_flags) = 'array'
        """
    )

    op.execute("DROP FUNCTION IF EXISTS fermplot_validation_flags_are_valid(jsonb)")
