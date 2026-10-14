"""Check analysis and derived-metric input ids in one set-based statement (#1126).

Revision ID: set_based_inputs_20261014_01
Revises: admin_audit_targets_20261011_01
Create Date: 2026-10-14

``fermplot_check_analysis_inputs`` and ``fermplot_check_derived_metric_inputs`` looped
over ``input_measurement_ids`` and ran one lookup per id, each taking ``FOR SHARE`` on the
measurement. A run with a dense role metric holds hundreds of thousands of ids, so one
recompute ran that many lookups for the analysis run and again for every derived metric,
and blocked curation edits to those measurements until the transaction ended.

Both functions now join the whole id list to ``measurements`` in one statement and fail if
any id is missing or crosses workspace, run or file. The error messages and SQLSTATE
``23514`` are unchanged.

The join takes ``FOR KEY SHARE`` instead of ``FOR SHARE``, so a curation ``UPDATE`` of a
non-key column (quality, value) no longer waits; a ``DELETE`` still does. That is safe for
each column the check reads:

- ``workspace_id`` is a key column (``uq_measurements_id_workspace`` is a plain unique
  constraint on ``(id, workspace_id)``), so changing it would conflict with the lock, and
  ``trg_measurements_immutable_lineage`` refuses the change with ``23514`` anyway.
- ``run_id`` may only go from NULL to a value (the same trigger, argument ``+run_id``). The
  check accepts a measurement for a run-scoped analysis only when its ``run_id`` already
  equals the analysis run's, and after that it cannot change.
- ``file_id`` has no immutability trigger and is not a key column. No application code
  updates it (only ``tests/test_workspace_invariants.py`` sets it to NULL before deleting
  a file). Under ``FOR SHARE`` a concurrent change waited for the analysis transaction and
  then committed; nothing re-checks ``analysis_runs`` when a measurement changes, so the
  committed result was the same as it is under ``FOR KEY SHARE`` now.

``fermplot_check_derived_metric_inputs`` no longer re-checks the ids when the derived
metric names an analysis run of the same run: it already requires the list to equal that
analysis run's list, which ``fermplot_check_analysis_inputs`` checked against that run
when the analysis run was written, and it keeps ``FOR SHARE`` on the analysis run row so
neither the list nor the run can change before this transaction ends. A derived metric
without an analysis run, or whose analysis run has another or no ``run_id`` (a file-scoped
analysis run is checked only against its workspace and file), still gets the full
set-based check.

The id list itself is unchanged: ``analysis_runs.input_measurement_ids`` and its copy in
each ``derived_metrics`` row stay as they are. Only the two functions are replaced; the
triggers that call them, tables and rows are untouched.
"""

from alembic import op

revision = "set_based_inputs_20261014_01"
down_revision = "admin_audit_targets_20261011_01"
branch_labels = None
depends_on = None


_SET_BASED_ANALYSIS_INPUTS = """
CREATE OR REPLACE FUNCTION public.fermplot_check_analysis_inputs() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        DECLARE
            input_id uuid;
            input_ids uuid[];
            has_null_input boolean;
            found_count bigint;
            crossing_count bigint;
        BEGIN
            IF NEW.input_query IS NOT NULL
               AND jsonb_typeof(NEW.input_query) <> 'object' THEN
                RAISE EXCEPTION 'analysis input_query must be a JSON object'
                    USING ERRCODE = '23514';
            END IF;

            IF NEW.input_query ? 'run_id' THEN
                BEGIN
                    input_id := (NEW.input_query ->> 'run_id')::uuid;
                EXCEPTION WHEN invalid_text_representation THEN
                    RAISE EXCEPTION 'analysis input_query run_id is not a UUID'
                        USING ERRCODE = '23514';
                END;
                IF NEW.run_id IS NULL OR input_id IS DISTINCT FROM NEW.run_id THEN
                    RAISE EXCEPTION 'analysis input_query run_id disagrees'
                        USING ERRCODE = '23514';
                END IF;
            END IF;

            IF NEW.input_query ? 'file_id' THEN
                BEGIN
                    input_id := (NEW.input_query ->> 'file_id')::uuid;
                EXCEPTION WHEN invalid_text_representation THEN
                    RAISE EXCEPTION 'analysis input_query file_id is not a UUID'
                        USING ERRCODE = '23514';
                END;
                IF NEW.uploaded_file_id IS NULL
                   OR input_id IS DISTINCT FROM NEW.uploaded_file_id THEN
                    RAISE EXCEPTION 'analysis input_query file_id disagrees'
                        USING ERRCODE = '23514';
                END IF;
            END IF;

            IF NEW.input_measurement_ids IS NULL THEN
                RETURN NEW;
            END IF;
            IF jsonb_typeof(NEW.input_measurement_ids) <> 'array' THEN
                RAISE EXCEPTION 'analysis input_measurement_ids must be an array'
                    USING ERRCODE = '23514';
            END IF;

            BEGIN
                SELECT
                    coalesce(
                        array_agg(DISTINCT element.value::uuid)
                            FILTER (WHERE element.value IS NOT NULL),
                        '{}'
                    ),
                    coalesce(bool_or(element.value IS NULL), false)
                INTO input_ids, has_null_input
                FROM jsonb_array_elements_text(NEW.input_measurement_ids) AS element;
            EXCEPTION WHEN invalid_text_representation THEN
                RAISE EXCEPTION 'analysis input measurement is not a UUID'
                    USING ERRCODE = '23514';
            END;

            SELECT
                count(*),
                count(*) FILTER (
                    WHERE linked.workspace_id IS DISTINCT FROM NEW.workspace_id
                       OR (
                            NEW.run_id IS NOT NULL
                            AND linked.run_id IS DISTINCT FROM NEW.run_id
                       )
                       OR (
                            NEW.uploaded_file_id IS NOT NULL
                            AND linked.file_id IS DISTINCT FROM NEW.uploaded_file_id
                       )
                )
            INTO found_count, crossing_count
            FROM (
                SELECT measurement.workspace_id, measurement.run_id, measurement.file_id
                FROM public.measurements AS measurement
                JOIN unnest(input_ids) AS input(id) ON input.id = measurement.id
                FOR KEY SHARE OF measurement
            ) AS linked;

            IF has_null_input
               OR found_count <> cardinality(input_ids)
               OR crossing_count > 0 THEN
                RAISE EXCEPTION
                    'analysis input measurement crosses input or workspace'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$;
"""


_SET_BASED_DERIVED_METRIC_INPUTS = """
CREATE OR REPLACE FUNCTION public.fermplot_check_derived_metric_inputs() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        DECLARE
            expected_workspace uuid;
            analysis_inputs jsonb;
            analysis_run uuid;
            input_ids uuid[];
            has_null_input boolean;
            found_count bigint;
            crossing_count bigint;
        BEGIN
            SELECT workspace_id
            INTO expected_workspace
            FROM public.runs
            WHERE id = NEW.run_id
            FOR SHARE;

            IF NEW.analysis_run_id IS NOT NULL THEN
                SELECT run_id, input_measurement_ids
                INTO analysis_run, analysis_inputs
                FROM public.analysis_runs
                WHERE id = NEW.analysis_run_id
                FOR SHARE;
                IF NEW.input_measurement_ids IS DISTINCT FROM analysis_inputs THEN
                    RAISE EXCEPTION
                        'derived metric inputs disagree with analysis run'
                        USING ERRCODE = '23514';
                END IF;
                -- fermplot_check_analysis_inputs checked this same list against this
                -- run, and the FOR SHARE above holds both until this transaction ends.
                IF analysis_run = NEW.run_id THEN
                    RETURN NEW;
                END IF;
            END IF;

            IF NEW.input_measurement_ids IS NULL THEN
                RETURN NEW;
            END IF;
            IF jsonb_typeof(NEW.input_measurement_ids) <> 'array' THEN
                RAISE EXCEPTION 'derived metric input ids must be an array'
                    USING ERRCODE = '23514';
            END IF;

            BEGIN
                SELECT
                    coalesce(
                        array_agg(DISTINCT element.value::uuid)
                            FILTER (WHERE element.value IS NOT NULL),
                        '{}'
                    ),
                    coalesce(bool_or(element.value IS NULL), false)
                INTO input_ids, has_null_input
                FROM jsonb_array_elements_text(NEW.input_measurement_ids) AS element;
            EXCEPTION WHEN invalid_text_representation THEN
                RAISE EXCEPTION 'derived metric input is not a UUID'
                    USING ERRCODE = '23514';
            END;

            SELECT
                count(*),
                count(*) FILTER (
                    WHERE linked.workspace_id IS DISTINCT FROM expected_workspace
                       OR linked.run_id IS DISTINCT FROM NEW.run_id
                )
            INTO found_count, crossing_count
            FROM (
                SELECT measurement.workspace_id, measurement.run_id
                FROM public.measurements AS measurement
                JOIN unnest(input_ids) AS input(id) ON input.id = measurement.id
                FOR KEY SHARE OF measurement
            ) AS linked;

            IF has_null_input
               OR found_count <> cardinality(input_ids)
               OR crossing_count > 0 THEN
                RAISE EXCEPTION
                    'derived metric input crosses run or workspace'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$;
"""


_LOOPING_ANALYSIS_INPUTS = """
CREATE OR REPLACE FUNCTION public.fermplot_check_analysis_inputs() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        DECLARE
            input_value text;
            input_id uuid;
            linked_workspace uuid;
            linked_run_id uuid;
            linked_file_id uuid;
        BEGIN
            IF NEW.input_query IS NOT NULL
               AND jsonb_typeof(NEW.input_query) <> 'object' THEN
                RAISE EXCEPTION 'analysis input_query must be a JSON object'
                    USING ERRCODE = '23514';
            END IF;

            IF NEW.input_query ? 'run_id' THEN
                BEGIN
                    input_id := (NEW.input_query ->> 'run_id')::uuid;
                EXCEPTION WHEN invalid_text_representation THEN
                    RAISE EXCEPTION 'analysis input_query run_id is not a UUID'
                        USING ERRCODE = '23514';
                END;
                IF NEW.run_id IS NULL OR input_id IS DISTINCT FROM NEW.run_id THEN
                    RAISE EXCEPTION 'analysis input_query run_id disagrees'
                        USING ERRCODE = '23514';
                END IF;
            END IF;

            IF NEW.input_query ? 'file_id' THEN
                BEGIN
                    input_id := (NEW.input_query ->> 'file_id')::uuid;
                EXCEPTION WHEN invalid_text_representation THEN
                    RAISE EXCEPTION 'analysis input_query file_id is not a UUID'
                        USING ERRCODE = '23514';
                END;
                IF NEW.uploaded_file_id IS NULL
                   OR input_id IS DISTINCT FROM NEW.uploaded_file_id THEN
                    RAISE EXCEPTION 'analysis input_query file_id disagrees'
                        USING ERRCODE = '23514';
                END IF;
            END IF;

            IF NEW.input_measurement_ids IS NULL THEN
                RETURN NEW;
            END IF;
            IF jsonb_typeof(NEW.input_measurement_ids) <> 'array' THEN
                RAISE EXCEPTION 'analysis input_measurement_ids must be an array'
                    USING ERRCODE = '23514';
            END IF;

            FOR input_value IN
                SELECT value
                FROM jsonb_array_elements_text(NEW.input_measurement_ids)
            LOOP
                BEGIN
                    input_id := input_value::uuid;
                EXCEPTION WHEN invalid_text_representation THEN
                    RAISE EXCEPTION 'analysis input measurement is not a UUID'
                        USING ERRCODE = '23514';
                END;
                SELECT workspace_id, run_id, file_id
                INTO linked_workspace, linked_run_id, linked_file_id
                FROM public.measurements
                WHERE id = input_id
                FOR SHARE;
                IF NOT FOUND
                   OR linked_workspace IS DISTINCT FROM NEW.workspace_id
                   OR (
                        NEW.run_id IS NOT NULL
                        AND linked_run_id IS DISTINCT FROM NEW.run_id
                   )
                   OR (
                        NEW.uploaded_file_id IS NOT NULL
                        AND linked_file_id IS DISTINCT FROM NEW.uploaded_file_id
                   ) THEN
                    RAISE EXCEPTION
                        'analysis input measurement crosses input or workspace'
                        USING ERRCODE = '23514';
                END IF;
            END LOOP;
            RETURN NEW;
        END;
        $$;
"""


_LOOPING_DERIVED_METRIC_INPUTS = """
CREATE OR REPLACE FUNCTION public.fermplot_check_derived_metric_inputs() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        DECLARE
            expected_workspace uuid;
            analysis_inputs jsonb;
            input_value text;
            input_id uuid;
            linked_workspace uuid;
            linked_run_id uuid;
        BEGIN
            SELECT workspace_id
            INTO expected_workspace
            FROM public.runs
            WHERE id = NEW.run_id
            FOR SHARE;

            IF NEW.analysis_run_id IS NOT NULL THEN
                SELECT input_measurement_ids
                INTO analysis_inputs
                FROM public.analysis_runs
                WHERE id = NEW.analysis_run_id
                FOR SHARE;
                IF NEW.input_measurement_ids IS DISTINCT FROM analysis_inputs THEN
                    RAISE EXCEPTION
                        'derived metric inputs disagree with analysis run'
                        USING ERRCODE = '23514';
                END IF;
            END IF;

            IF NEW.input_measurement_ids IS NULL THEN
                RETURN NEW;
            END IF;
            IF jsonb_typeof(NEW.input_measurement_ids) <> 'array' THEN
                RAISE EXCEPTION 'derived metric input ids must be an array'
                    USING ERRCODE = '23514';
            END IF;

            FOR input_value IN
                SELECT value
                FROM jsonb_array_elements_text(NEW.input_measurement_ids)
            LOOP
                BEGIN
                    input_id := input_value::uuid;
                EXCEPTION WHEN invalid_text_representation THEN
                    RAISE EXCEPTION 'derived metric input is not a UUID'
                        USING ERRCODE = '23514';
                END;
                SELECT workspace_id, run_id
                INTO linked_workspace, linked_run_id
                FROM public.measurements
                WHERE id = input_id
                FOR SHARE;
                IF NOT FOUND
                   OR linked_workspace IS DISTINCT FROM expected_workspace
                   OR linked_run_id IS DISTINCT FROM NEW.run_id THEN
                    RAISE EXCEPTION
                        'derived metric input crosses run or workspace'
                        USING ERRCODE = '23514';
                END IF;
            END LOOP;
            RETURN NEW;
        END;
        $$;
"""


def upgrade() -> None:
    """Replace both per-id loops with one set-based check under FOR KEY SHARE."""
    op.execute(_SET_BASED_ANALYSIS_INPUTS)
    op.execute(_SET_BASED_DERIVED_METRIC_INPUTS)


def downgrade() -> None:
    """Restore the baseline per-id loops under FOR SHARE."""
    op.execute(_LOOPING_ANALYSIS_INPUTS)
    op.execute(_LOOPING_DERIVED_METRIC_INPUTS)
