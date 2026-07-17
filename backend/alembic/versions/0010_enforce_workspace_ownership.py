"""Enforce final workspace ownership and analysis input lineage.

Revision ID: 0010_enforce_workspace_ownership
Revises: 0009_workspace_audit_hashes
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0010_enforce_workspace_ownership"
down_revision = "0009_workspace_audit_hashes"
branch_labels = None
depends_on = None

DIRECT_OWNER_TABLES = (
    "experiments",
    "runs",
    "uploaded_files",
    "data_sources",
    "measurements",
    "analysis_runs",
    "curation_actions",
)


def upgrade() -> None:
    """Reject unowned rows, validate analysis JSON lineage, and require owners."""
    connection = op.get_bind()
    for table_name in DIRECT_OWNER_TABLES:
        unowned_id = connection.execute(
            sa.text(
                f"""
                SELECT id
                FROM public.{table_name}
                WHERE workspace_id IS NULL
                LIMIT 1
                """
            )
        ).scalar_one_or_none()
        if unowned_id is not None:
            raise RuntimeError(
                f"Workspace enforcement found unowned {table_name} row {unowned_id}"
            )

    invalid_analysis_id = _invalid_analysis_row(connection)
    if invalid_analysis_id is not None:
        raise RuntimeError(
            "Workspace enforcement found invalid analysis_runs lineage "
            f"for row {invalid_analysis_id}"
        )
    invalid_derived_id = _invalid_derived_metric_row(connection)
    if invalid_derived_id is not None:
        raise RuntimeError(
            "Workspace enforcement found invalid derived_metrics lineage "
            f"for row {invalid_derived_id}"
        )

    _create_analysis_input_guards()
    for table_name in DIRECT_OWNER_TABLES:
        op.alter_column(
            table_name,
            "workspace_id",
            existing_type=sa.UUID(),
            nullable=False,
        )


def downgrade() -> None:
    """Restore transitional nullable ownership and remove JSON lineage guards."""
    for table_name in reversed(DIRECT_OWNER_TABLES):
        op.alter_column(
            table_name,
            "workspace_id",
            existing_type=sa.UUID(),
            nullable=True,
        )
    op.execute(
        """
        DROP TRIGGER IF EXISTS trg_derived_metrics_input_workspace
        ON public.derived_metrics;
        DROP FUNCTION IF EXISTS public.fermplot_check_derived_metric_inputs();
        DROP TRIGGER IF EXISTS trg_analysis_runs_input_workspace
        ON public.analysis_runs;
        DROP FUNCTION IF EXISTS public.fermplot_check_analysis_inputs();
        """
    )


def _invalid_analysis_row(connection) -> object | None:
    shape_or_direct_id = connection.execute(
        sa.text(
            """
            SELECT id
            FROM public.analysis_runs
            WHERE (
                input_query IS NOT NULL
                AND jsonb_typeof(input_query) <> 'object'
            )
            OR (
                input_measurement_ids IS NOT NULL
                AND jsonb_typeof(input_measurement_ids) <> 'array'
            )
            OR CASE
                WHEN input_query ? 'run_id' THEN
                    CASE
                        WHEN jsonb_typeof(input_query -> 'run_id') = 'string'
                             AND pg_input_is_valid(
                                 input_query ->> 'run_id',
                                 'uuid'
                             )
                        THEN run_id IS NULL
                             OR (input_query ->> 'run_id')::uuid
                                IS DISTINCT FROM run_id
                        ELSE TRUE
                    END
                ELSE FALSE
            END
            OR CASE
                WHEN input_query ? 'file_id' THEN
                    CASE
                        WHEN jsonb_typeof(input_query -> 'file_id') = 'string'
                             AND pg_input_is_valid(
                                 input_query ->> 'file_id',
                                 'uuid'
                             )
                        THEN uploaded_file_id IS NULL
                             OR (input_query ->> 'file_id')::uuid
                                IS DISTINCT FROM uploaded_file_id
                        ELSE TRUE
                    END
                ELSE FALSE
            END
            ORDER BY id
            LIMIT 1
            """
        )
    ).scalar_one_or_none()
    if shape_or_direct_id is not None:
        return shape_or_direct_id

    return connection.execute(
        sa.text(
            """
            SELECT analysis.id
            FROM (
                SELECT
                    id,
                    workspace_id,
                    run_id,
                    uploaded_file_id,
                    input_measurement_ids
                FROM public.analysis_runs
                WHERE jsonb_typeof(input_measurement_ids) = 'array'
            ) AS analysis
            CROSS JOIN LATERAL jsonb_array_elements_text(
                analysis.input_measurement_ids
            ) AS input(value)
            LEFT JOIN public.measurements AS measurement
              ON measurement.id = CASE
                    WHEN pg_input_is_valid(input.value, 'uuid')
                    THEN input.value::uuid
                    ELSE NULL
                 END
            WHERE NOT pg_input_is_valid(input.value, 'uuid')
               OR measurement.id IS NULL
               OR measurement.workspace_id
                  IS DISTINCT FROM analysis.workspace_id
               OR (
                    analysis.run_id IS NOT NULL
                    AND measurement.run_id IS DISTINCT FROM analysis.run_id
               )
               OR (
                    analysis.uploaded_file_id IS NOT NULL
                    AND measurement.file_id
                        IS DISTINCT FROM analysis.uploaded_file_id
               )
            ORDER BY analysis.id
            LIMIT 1
            """
        )
    ).scalar_one_or_none()


def _invalid_derived_metric_row(connection) -> object | None:
    shape_or_analysis_id = connection.execute(
        sa.text(
            """
            SELECT derived.id
            FROM public.derived_metrics AS derived
            LEFT JOIN public.analysis_runs AS analysis
              ON analysis.id = derived.analysis_run_id
            WHERE (
                derived.input_measurement_ids IS NOT NULL
                AND jsonb_typeof(derived.input_measurement_ids) <> 'array'
            )
            OR (
                derived.analysis_run_id IS NOT NULL
                AND (
                    analysis.id IS NULL
                    OR derived.input_measurement_ids
                       IS DISTINCT FROM analysis.input_measurement_ids
                )
            )
            ORDER BY derived.id
            LIMIT 1
            """
        )
    ).scalar_one_or_none()
    if shape_or_analysis_id is not None:
        return shape_or_analysis_id

    return connection.execute(
        sa.text(
            """
            SELECT derived.id
            FROM (
                SELECT
                    id,
                    run_id,
                    input_measurement_ids
                FROM public.derived_metrics
                WHERE jsonb_typeof(input_measurement_ids) = 'array'
            ) AS derived
            JOIN public.runs AS run ON run.id = derived.run_id
            CROSS JOIN LATERAL jsonb_array_elements_text(
                derived.input_measurement_ids
            ) AS input(value)
            LEFT JOIN public.measurements AS measurement
              ON measurement.id = CASE
                    WHEN pg_input_is_valid(input.value, 'uuid')
                    THEN input.value::uuid
                    ELSE NULL
                 END
            WHERE NOT pg_input_is_valid(input.value, 'uuid')
               OR measurement.id IS NULL
               OR measurement.workspace_id IS DISTINCT FROM run.workspace_id
               OR measurement.run_id IS DISTINCT FROM derived.run_id
            ORDER BY derived.id
            LIMIT 1
            """
        )
    ).scalar_one_or_none()


def _create_analysis_input_guards() -> None:
    op.execute(
        r"""
        CREATE FUNCTION public.fermplot_check_analysis_inputs()
        RETURNS trigger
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

        CREATE CONSTRAINT TRIGGER trg_analysis_runs_input_workspace
        AFTER INSERT OR UPDATE OF
            workspace_id,
            run_id,
            uploaded_file_id,
            input_query,
            input_measurement_ids
        ON public.analysis_runs
        DEFERRABLE INITIALLY IMMEDIATE
        FOR EACH ROW
        EXECUTE FUNCTION public.fermplot_check_analysis_inputs();

        CREATE FUNCTION public.fermplot_check_derived_metric_inputs()
        RETURNS trigger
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

        CREATE CONSTRAINT TRIGGER trg_derived_metrics_input_workspace
        AFTER INSERT OR UPDATE OF
            run_id,
            analysis_run_id,
            input_measurement_ids
        ON public.derived_metrics
        DEFERRABLE INITIALLY IMMEDIATE
        FOR EACH ROW
        EXECUTE FUNCTION public.fermplot_check_derived_metric_inputs();
        """
    )
