"""Restore readings held suspect only by advisory or obsolete range flags.

Alpha needs no corpus reload. Results that read changed readings go stale and are
recomputed under #412. Catalog edits advance metric versions and the catalog epoch.
Restore a backup to recover the original quality, flags, and metric definitions.

Revision ID: quality_rules_20261205_01
Revises: analysis_conventions_20261205_01
Create Date: 2026-12-05
"""

from alembic import op

revision = "quality_rules_20261205_01"
down_revision = "analysis_conventions_20261205_01"
branch_labels = None
depends_on = None

_REMOVING_FLAG = """'$[*] ? (
    @.rule == "duplicate_timestamp" ||
    ((@.rule == "below_range" || @.rule == "above_range" || @.rule == "impossible") &&
     (@.severity == "warn" || @.severity == "error"))
)'"""

_CATALOG = """
    CREATE TEMP TABLE quality_range_changes ON COMMIT DROP AS
        SELECT m.id, m.current_version, bounds.new_min AS min, bounds.new_max::numeric AS max,
               bounds.threshold_min, bounds.threshold_max,
               thresholds.rules AS thresholds,
               (to_jsonb(m) - ARRAY['id', 'current_version', 'created_at', 'updated_at'])
               || jsonb_build_object('sub_metrics', COALESCE((
                   SELECT jsonb_agg(jsonb_build_object('code', child.code, 'priority', link.priority)
                                    ORDER BY link.priority, child.code)
                   FROM metric_hierarchies link
                   JOIN measurement_types child ON child.id = link.child_metric_id
                   WHERE link.parent_metric_id = m.id
               ), '[]'::jsonb)) AS snapshot
        FROM measurement_types AS m
        JOIN (VALUES
            ('do', 0, 200, NULL, NULL, 0, 477,
                'Below the calibrated zero', 'Above pure oxygen at the calibration pressure'),
            ('ph', 0, 14, NULL, NULL, 0, 14, 'Outside the supported pH range', NULL),
            ('temperature', 10, 40, -273.15, NULL, -5, 150,
                'Outside the supported process temperature range', NULL),
            ('yield', 0, NULL, NULL, NULL, NULL, NULL, NULL, NULL),
            ('productivity', 0, NULL, NULL, NULL, NULL, NULL, NULL, NULL),
            ('vessel_our', 0, NULL, NULL, NULL, NULL, NULL, NULL, NULL),
            ('vessel_cer', 0, NULL, NULL, NULL, NULL, NULL, NULL, NULL)
        ) AS bounds(code, old_min, old_max, new_min, new_max,
                    threshold_min, threshold_max, threshold_message, upper_message)
          ON bounds.code = m.code
        CROSS JOIN LATERAL (
            SELECT jsonb_agg(jsonb_build_object(
                'rule', 'threshold', 'severity', 'warn',
                'params', jsonb_strip_nulls(jsonb_build_object('min', t.min, 'max', t.max,
                                                            'message', t.message))
            ) ORDER BY t.position) AS rules
            FROM (VALUES
                (1, bounds.threshold_min,
                    CASE WHEN bounds.upper_message IS NULL THEN bounds.threshold_max END,
                    bounds.threshold_message),
                (2, NULL, bounds.threshold_max, bounds.upper_message)
            ) AS t(position, min, max, message)
            WHERE t.message IS NOT NULL
        ) AS thresholds
        WHERE m.valid_range_min IS NOT DISTINCT FROM bounds.old_min
          AND m.valid_range_max IS NOT DISTINCT FROM bounds.old_max
        FOR UPDATE OF m;
"""

_RECORD_CATALOG = """
    DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM quality_range_changes) THEN RETURN; END IF;

    WITH changed AS (
        UPDATE measurement_types AS m
        SET valid_range_min = p.min, valid_range_max = p.max,
            quality_rules = CASE WHEN p.thresholds IS NULL THEN m.quality_rules ELSE
                COALESCE(NULLIF(m.quality_rules, '[]'::jsonb),
                         '[{"rule":"range","params":{},"severity":"warn"}]'::jsonb) || p.thresholds
            END,
            current_version = m.current_version + 1, updated_at = CURRENT_TIMESTAMP
        FROM quality_range_changes AS p WHERE m.id = p.id
        RETURNING m.id, m.valid_range_min, m.valid_range_max, m.quality_rules
    ), history AS (
        INSERT INTO metric_revisions (measurement_type_id, version, changed_by, snapshot, change_note)
        SELECT p.id, p.current_version, 'alembic quality_rules_20261205_01',
               p.snapshot, 'Set physical validation bounds and advisory thresholds'
        FROM quality_range_changes AS p JOIN changed AS m ON m.id = p.id
    )
    INSERT INTO audit_logs (actor, action, target_type, target_id, before_json, after_json)
    SELECT 'alembic quality_rules_20261205_01', 'update', 'metric', m.id::text, p.snapshot,
           p.snapshot || jsonb_build_object(
               'valid_range_min', m.valid_range_min, 'valid_range_max', m.valid_range_max,
               'quality_rules', m.quality_rules
           )
    FROM changed AS m JOIN quality_range_changes AS p ON p.id = m.id;
    END $$;
"""


def _crossed_threshold(value: str) -> str:
    return f"""
        CASE WHEN {value} < bounds.threshold_min AND {value} > '-Infinity'::double precision
             THEN 'min'
             WHEN {value} > bounds.threshold_max AND {value} < 'Infinity'::double precision
             THEN 'max'
        END
    """


def _refreshed_flags(flags: str, value: str) -> str:
    return f"""
        CASE WHEN bounds.id IS NULL THEN {flags} ELSE (
            SELECT jsonb_agg(
                CASE flag ->> 'rule'
                    WHEN 'below_range' THEN jsonb_set(flag, '{{params,min}}', to_jsonb(bounds.min))
                    WHEN 'above_range' THEN jsonb_set(flag, '{{params,max}}', to_jsonb(bounds.max))
                    ELSE flag
                END ORDER BY (flag ->> 'rule' = 'duplicate_timestamp'), position
            )
            FROM jsonb_array_elements(
                COALESCE({flags}, '[]'::jsonb) || COALESCE((
                    SELECT jsonb_build_array(jsonb_build_object(
                        'rule', CASE crossed.bound WHEN 'min' THEN 'below_threshold'
                                                   ELSE 'above_threshold' END,
                        'severity', rule ->> 'severity',
                        'message', rule #>> '{{params,message}}',
                        'params', jsonb_build_object(
                            'value', {value}, crossed.bound, rule -> 'params' -> crossed.bound
                        )
                    ))
                    FROM jsonb_array_elements(bounds.thresholds) AS rule
                    WHERE rule -> 'params' ? crossed.bound
                ), '[]'::jsonb)
            ) WITH ORDINALITY AS f(flag, position)
            WHERE CASE flag ->> 'rule'
                WHEN 'below_range' THEN (flag #>> '{{params,value}}')::double precision < bounds.min
                WHEN 'above_range' THEN (flag #>> '{{params,value}}')::double precision > bounds.max
                ELSE true
            END
        ) END
    """


def upgrade() -> None:
    """Record catalog edits and refresh flags and automatic time-series quality."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(_CATALOG)
    op.execute(_RECORD_CATALOG)
    op.execute(f"""
        WITH reviewed AS MATERIALIZED (
            SELECT n.id, refreshed.flags,
                   n.validation_flags <> '[]'::jsonb
                   AND n.norm_metadata ->> 'unit_normalized' IS DISTINCT FROM 'false'
                   AND jsonb_path_exists(refreshed.flags, {_REMOVING_FLAG}) IS NOT TRUE AS restore
            FROM measurements_normalized AS n
            LEFT JOIN quality_range_changes AS bounds ON bounds.id = n.measurement_type_id
            CROSS JOIN LATERAL (SELECT {_crossed_threshold("n.value_numeric")} AS bound) AS crossed
            CROSS JOIN LATERAL (
                SELECT {_refreshed_flags("n.validation_flags", "n.value_numeric")} AS flags
            ) AS refreshed
            WHERE (n.validation_flags <> '[]'::jsonb
                   AND (n.quality = 'suspect' OR bounds.id IS NOT NULL))
               OR crossed.bound IS NOT NULL
        ), normalized AS (
            UPDATE measurements_normalized AS n
            SET validation_flags = r.flags, quality =
                CASE WHEN n.quality = 'suspect' AND r.restore THEN 'good' ELSE n.quality END
            FROM reviewed AS r WHERE r.id = n.id
              AND (n.validation_flags IS DISTINCT FROM r.flags OR (n.quality = 'suspect' AND r.restore))
        )
        UPDATE measurements AS m SET quality = 'good'
        FROM reviewed AS r WHERE m.normalized_measurement_id = r.id
          AND m.quality = 'suspect' AND r.restore
    """)
    op.execute(f"""
        WITH reviewed AS (
            SELECT c.id, points.flags,
                   CASE WHEN points.quality <@ ARRAY[0]::smallint[] THEN NULL
                        ELSE points.quality END AS quality
            FROM measurement_channels AS c
            LEFT JOIN quality_range_changes AS bounds ON bounds.id = c.measurement_type_id
            CROSS JOIN LATERAL (
                SELECT array_agg(
                    CASE WHEN c.quality[p.position] = 1 AND n.id IS NOT NULL
                              AND n.norm_metadata ->> 'unit_normalized' IS DISTINCT FROM 'false'
                              AND recorded.flags <> '[]'::jsonb
                              AND jsonb_path_exists(refreshed.flags, {_REMOVING_FLAG}) IS NOT TRUE
                         THEN 0::smallint ELSE COALESCE(c.quality[p.position], 0::smallint)
                    END ORDER BY p.position
                ) AS quality, jsonb_object_agg(p.source_row::text, refreshed.flags ORDER BY p.position)
                              FILTER (WHERE refreshed.flags IS NOT NULL) AS flags
                FROM unnest(c.row_index) WITH ORDINALITY AS p(source_row, position)
                CROSS JOIN LATERAL (SELECT c.flag_detail -> p.source_row::text AS flags) AS recorded
                LEFT JOIN measurements_raw AS raw
                  ON recorded.flags IS NOT NULL AND raw.job_id = c.ingestion_job_id
                 AND raw.data_source_id = c.data_source_id AND raw.column_name = c.column_name
                 AND raw.row_index = p.source_row
                LEFT JOIN measurements_normalized AS n
                  ON n.job_id = c.ingestion_job_id AND n.raw_measurement_id = raw.id
                 AND n.measurement_type_id = c.measurement_type_id
                CROSS JOIN LATERAL (
                    SELECT {_crossed_threshold("c.value[p.position]")} AS bound
                ) AS crossed
                CROSS JOIN LATERAL (
                    SELECT {_refreshed_flags("recorded.flags", "c.value[p.position]")} AS flags
                ) AS refreshed
            ) AS points
            WHERE (c.flag_detail IS NOT NULL
                   AND (bounds.id IS NOT NULL OR c.quality @> ARRAY[1]::smallint[]))
               OR c.min_value < bounds.threshold_min
               OR c.max_value > bounds.threshold_max
        )
        UPDATE measurement_channels AS c SET quality = r.quality, flag_detail = r.flags
        FROM reviewed AS r WHERE c.id = r.id
          AND (c.quality IS DISTINCT FROM r.quality OR c.flag_detail IS DISTINCT FROM r.flags)
    """)


def downgrade() -> None:
    """Keep the reclassified readings and recorded catalog edits."""
