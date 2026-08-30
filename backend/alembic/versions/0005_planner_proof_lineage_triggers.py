"""Make measurement lineage triggers planner-proof and column-scoped.

Revision ID: lineage_triggers_20260830_01
Revises: ingestion_lineage_20260829_01
Create Date: 2026-08-30

Two changes to the lineage constraint triggers on the three measurement tables,
neither of which alters what they enforce:

1. ``fermplot_check_curated_measurement_lineage`` looked up the normalized row and
   its data source with one JOIN. On a table that has never been analyzed —
   every freshly cloned test database, and any table right after its first bulk
   load — the planner treats ``measurements_normalized`` as tiny and picks a plan
   that rescans it for every curated row, so a 38k-row corpus insert became
   quadratic (measured 767 rows/s, versus 5,700 rows/s once statistics existed).
   Two primary-key lookups have only one sensible plan regardless of statistics.
2. The triggers fired on every UPDATE, so restamping ``ts_utc`` re-ran the
   lineage lookup for every measurement. Lineage can only change when a lineage
   column changes, so the triggers now fire on ``UPDATE OF`` those columns.

The downgrade restores the baseline definitions for disposable migration tests.
"""

from alembic import op

revision = "lineage_triggers_20260830_01"
down_revision = "ingestion_lineage_20260829_01"
branch_labels = None
depends_on = None

_CURATED_FUNCTION_PLANNER_PROOF = """
CREATE OR REPLACE FUNCTION public.fermplot_check_curated_measurement_lineage()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
        DECLARE
            source_id uuid;
            source_run_id uuid;
            source_workspace_id uuid;
        BEGIN
            IF NEW.normalized_measurement_id IS NOT NULL THEN
                -- Two primary-key lookups rather than one JOIN: a JOIN can be planned
                -- as a rescan of measurements_normalized when the table has no
                -- statistics yet, which makes bulk curated inserts quadratic.
                SELECT normalized.data_source_id
                INTO source_id
                FROM public.measurements_normalized normalized
                WHERE normalized.id = NEW.normalized_measurement_id
                FOR SHARE;

                IF source_id IS NOT NULL THEN
                    SELECT source.run_id, source.workspace_id
                    INTO source_run_id, source_workspace_id
                    FROM public.data_sources source
                    WHERE source.id = source_id
                    FOR SHARE;
                END IF;

                IF (
                    NEW.run_id IS NOT NULL
                    OR NEW.workspace_id IS NOT NULL
                ) AND (
                    NEW.run_id IS DISTINCT FROM source_run_id
                    OR NEW.workspace_id IS DISTINCT FROM source_workspace_id
                ) THEN
                    RAISE EXCEPTION
                        'curated measurement crosses normalized run or workspace'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $function$
"""

_CURATED_FUNCTION_BASELINE = """
CREATE OR REPLACE FUNCTION public.fermplot_check_curated_measurement_lineage()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
        DECLARE
            source_run_id uuid;
            source_workspace_id uuid;
        BEGIN
            IF NEW.normalized_measurement_id IS NOT NULL THEN
                SELECT source.run_id, source.workspace_id
                INTO source_run_id, source_workspace_id
                FROM public.measurements_normalized normalized
                JOIN public.data_sources source
                  ON source.id = normalized.data_source_id
                WHERE normalized.id = NEW.normalized_measurement_id
                FOR SHARE OF normalized, source;

                IF (
                    NEW.run_id IS NOT NULL
                    OR NEW.workspace_id IS NOT NULL
                ) AND (
                    NEW.run_id IS DISTINCT FROM source_run_id
                    OR NEW.workspace_id IS DISTINCT FROM source_workspace_id
                ) THEN
                    RAISE EXCEPTION
                        'curated measurement crosses normalized run or workspace'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $function$
"""

# (trigger, table, function, lineage columns the trigger must re-check on UPDATE)
_TRIGGERS = (
    (
        "trg_measurements_raw_lineage",
        "measurements_raw",
        "fermplot_check_raw_measurement_lineage",
        ("job_id", "data_source_id"),
    ),
    (
        "trg_measurements_normalized_lineage",
        "measurements_normalized",
        "fermplot_check_normalized_measurement_lineage",
        ("raw_measurement_id", "job_id", "data_source_id", "metric_mapping_id"),
    ),
    (
        "trg_measurements_curated_lineage",
        "measurements",
        "fermplot_check_curated_measurement_lineage",
        ("normalized_measurement_id", "run_id", "workspace_id"),
    ),
)


def _recreate_triggers(*, column_scoped: bool) -> None:
    for trigger, table, function, columns in _TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON public.{table}")
        update_clause = f"UPDATE OF {', '.join(columns)}" if column_scoped else "UPDATE"
        op.execute(
            f"""
            CREATE CONSTRAINT TRIGGER {trigger}
            AFTER INSERT OR {update_clause} ON public.{table}
            DEFERRABLE INITIALLY IMMEDIATE
            FOR EACH ROW EXECUTE FUNCTION public.{function}()
            """
        )


def upgrade() -> None:
    """Install the planner-proof function and column-scoped triggers."""
    op.execute(_CURATED_FUNCTION_PLANNER_PROOF)
    _recreate_triggers(column_scoped=True)


def downgrade() -> None:
    """Restore the baseline JOIN lookup and any-column UPDATE triggers."""
    op.execute(_CURATED_FUNCTION_BASELINE)
    _recreate_triggers(column_scoped=False)
