"""Drop derived metrics, the legacy growth and peak analysis rows and their columns.

``derived_metrics`` is dropped with its three triggers and its two trigger functions,
``fermplot_check_derived_metric_inputs`` and ``fermplot_check_derived_metric_workspace``.
Every ``analysis_runs`` row whose ``analysis_type`` is not ``scientific_scalar`` is
deleted, and its ``analysis_results`` rows go with it through their cascade. The legacy
writer stored ``growth_peak``, and earlier ``growth_yield_peak`` and
``growth_yield_productivity_peak``. Scientific scalar executions and their results stay.

The ``derived_metric`` audit rows are deleted and ``audit_logs_target_type_check`` no
longer admits that target.

``analysis_runs`` loses ``input_measurement_ids``, ``uploaded_file_id`` (with its foreign
key and index) and ``selected_variables``, which only the legacy writer filled, so every
remaining row holds NULL in each. The ``trg_analysis_runs_input_workspace`` trigger and
its function ``fermplot_check_analysis_inputs`` go with them, and
``chk_analysis_run_scientific_manifest`` drops its ``input_measurement_ids`` clause.

A response job, response result, completion pin or artifact dependency that names a
legacy execution makes the upgrade refuse before anything changes, with the count per
table, because each of those references is ``ON DELETE RESTRICT`` and evidence of a
published result is never removed as a side effect. Retained execution is the only
writer of those references, so no deployed database is expected to hold one.

Alpha needs no corpus reload: nothing reads the dropped rows or columns, and the corpus
loader writes none of them.

The downgrade recreates the empty ``derived_metrics`` schema as the baseline and
revision ``set_based_inputs_20261014_01`` left it, the three columns, the input trigger,
the old manifest check and the wider audit check, so older revisions can still be
reached; the dropped rows and audit entries do not come back.

Revision ID: drop_legacy_analysis_20261116_01
Revises: artifact_job_kind_20261116_01
Create Date: 2026-11-16
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "drop_legacy_analysis_20261116_01"
down_revision = "artifact_job_kind_20261116_01"
branch_labels = None
depends_on = None

_LEGACY = "SELECT id FROM public.analysis_runs WHERE analysis_type <> 'scientific_scalar'"
_DEPENDANTS = (
    "response_jobs",
    "experiment_response_results",
    "experiment_completion_scalar_pins",
    "artifact_dependencies",
)
TARGET_TYPES = (
    "access_request", "artifact", "artifact_request", "assay_result", "board",
    "curation_action", "data_source", "delegated_credential", "experiment",
    "ingestion_job", "measurement", "metric", "metric_quality_rules", "metric_mapping",
    "pilot_catalogue_plan", "process_phase", "report_publication", "response_job",
    "retained_storage", "run", "run_event", "sample", "scientific_rate_unit",
    "source_profile", "system_setting", "unit", "upload", "user",
)
PREVIOUS_TARGET_TYPES = tuple(sorted((*TARGET_TYPES, "derived_metric")))
_MANIFEST_CHECK = (
    "(analysis_type = 'scientific_scalar') = (input_manifest_id IS NOT NULL) "
    "AND (input_manifest_id IS NULL OR (status = 'completed'{inputs} AND run_id IS NOT NULL))"
)
_WORKSPACE_FUNCTION = """
CREATE FUNCTION public.fermplot_check_derived_metric_workspace() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        DECLARE
            expected_workspace uuid;
            linked_workspace uuid;
            linked_run_id uuid;
            result_analysis_run_id uuid;
        BEGIN
            SELECT workspace_id INTO expected_workspace
            FROM public.runs WHERE id = NEW.run_id
            FOR SHARE;

            IF NEW.analysis_run_id IS NOT NULL THEN
                SELECT run_id, workspace_id
                INTO linked_run_id, linked_workspace
                FROM public.analysis_runs WHERE id = NEW.analysis_run_id
                FOR SHARE;
                IF linked_run_id IS DISTINCT FROM NEW.run_id
                   OR linked_workspace IS DISTINCT FROM expected_workspace THEN
                    RAISE EXCEPTION 'derived metric analysis run crosses run or workspace'
                        USING ERRCODE = '23514';
                END IF;
            END IF;

            IF NEW.analysis_result_id IS NOT NULL THEN
                SELECT ar.id, ar.run_id, ar.workspace_id
                INTO result_analysis_run_id, linked_run_id, linked_workspace
                FROM public.analysis_results result
                JOIN public.analysis_runs ar ON ar.id = result.analysis_run_id
                WHERE result.id = NEW.analysis_result_id
                FOR SHARE OF result, ar;

                IF linked_run_id IS DISTINCT FROM NEW.run_id
                   OR linked_workspace IS DISTINCT FROM expected_workspace THEN
                    RAISE EXCEPTION 'derived metric result crosses run or workspace'
                        USING ERRCODE = '23514';
                END IF;
                IF NEW.analysis_run_id IS NOT NULL
                   AND result_analysis_run_id IS DISTINCT FROM NEW.analysis_run_id THEN
                    RAISE EXCEPTION 'derived metric result has another analysis run'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$;
"""


def _audit_targets(values: tuple[str, ...]) -> None:
    members = ", ".join(f"'{value}'" for value in sorted(values))
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute("ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check "
               f"CHECK (target_type IN ({members}))")


def _manifest_check(inputs: str) -> None:
    op.drop_constraint("chk_analysis_run_scientific_manifest", "analysis_runs", type_="check")
    op.create_check_constraint(
        "chk_analysis_run_scientific_manifest",
        "analysis_runs",
        _MANIFEST_CHECK.format(inputs=inputs),
    )


def _set_based_inputs():
    path = Path(__file__).with_name("0041_set_based_inputs.py")
    spec = importlib.util.spec_from_file_location("set_based_inputs_20261014_01", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _refuse_referenced_legacy_rows() -> None:
    counts = " || ".join(
        f"CASE WHEN EXISTS (SELECT 1 FROM public.{table} WHERE analysis_run_id IN ({_LEGACY})) "
        f"THEN ' {table}=' || (SELECT count(*) FROM public.{table} "
        f"WHERE analysis_run_id IN ({_LEGACY})) ELSE '' END"
        for table in _DEPENDANTS
    )
    op.execute(f"""
        DO $$ DECLARE referenced text; BEGIN
          referenced := {counts};
          IF referenced <> '' THEN
            RAISE EXCEPTION 'legacy analysis rows are still referenced:%', referenced
              USING ERRCODE = '23503',
                    HINT = 'Remove or re-point these rows before dropping legacy analysis.';
          END IF;
        END $$;
    """)


def upgrade() -> None:
    """Refuse referenced legacy rows, then drop derived metrics, legacy runs and columns."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _refuse_referenced_legacy_rows()
    op.drop_table("derived_metrics")
    op.execute("DROP FUNCTION public.fermplot_check_derived_metric_inputs()")
    op.execute("DROP FUNCTION public.fermplot_check_derived_metric_workspace()")
    op.execute("DELETE FROM public.analysis_runs WHERE analysis_type <> 'scientific_scalar'")
    op.execute("DELETE FROM audit_logs WHERE target_type = 'derived_metric'")
    _audit_targets(TARGET_TYPES)
    op.execute("DROP TRIGGER trg_analysis_runs_input_workspace ON public.analysis_runs")
    op.execute("DROP FUNCTION public.fermplot_check_analysis_inputs()")
    _manifest_check("")
    op.drop_column("analysis_runs", "input_measurement_ids")
    op.drop_column("analysis_runs", "selected_variables")
    op.drop_index("idx_analysis_runs_uploaded_file_id", table_name="analysis_runs")
    op.drop_constraint("analysis_runs_uploaded_file_id_fkey", "analysis_runs", type_="foreignkey")
    op.drop_column("analysis_runs", "uploaded_file_id")


def downgrade() -> None:
    """Recreate the dropped columns, input trigger, audit target and derived-metrics schema."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        ALTER TABLE public.analysis_runs
            ADD COLUMN uploaded_file_id uuid,
            ADD COLUMN input_measurement_ids jsonb,
            ADD COLUMN selected_variables jsonb;
        ALTER TABLE public.analysis_runs ADD CONSTRAINT analysis_runs_uploaded_file_id_fkey
            FOREIGN KEY (uploaded_file_id, workspace_id)
            REFERENCES public.uploaded_files(id, workspace_id) ON DELETE SET NULL (uploaded_file_id);
        CREATE INDEX idx_analysis_runs_uploaded_file_id ON public.analysis_runs
            USING btree (uploaded_file_id);
    """)
    _manifest_check(" AND input_measurement_ids IS NULL")
    op.execute(_set_based_inputs()._SET_BASED_ANALYSIS_INPUTS)
    op.execute("""
        CREATE CONSTRAINT TRIGGER trg_analysis_runs_input_workspace
            AFTER INSERT OR UPDATE OF workspace_id, run_id, uploaded_file_id, input_query,
                input_measurement_ids
            ON public.analysis_runs DEFERRABLE INITIALLY IMMEDIATE
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_analysis_inputs();
    """)
    _audit_targets(PREVIOUS_TARGET_TYPES)
    op.execute("""
        CREATE TABLE public.derived_metrics (
            id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
            run_id uuid NOT NULL,
            analysis_run_id uuid,
            analysis_result_id uuid,
            result_type character varying(50) NOT NULL,
            measurement_type_id uuid,
            variable_code character varying(100),
            variable_display_name character varying(255),
            method_version character varying(100) NOT NULL,
            version integer NOT NULL,
            lineage_hash character varying(64) NOT NULL,
            value_numeric double precision,
            value_json jsonb,
            quality_filter jsonb,
            input_measurement_ids jsonb,
            stale boolean DEFAULT false NOT NULL,
            created_by character varying(255),
            created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
            CONSTRAINT derived_metrics_pkey PRIMARY KEY (id),
            CONSTRAINT uq_derived_metrics_version
                UNIQUE (run_id, result_type, variable_code, method_version, version),
            CONSTRAINT derived_metrics_analysis_result_id_fkey FOREIGN KEY (analysis_result_id)
                REFERENCES public.analysis_results(id) ON DELETE SET NULL,
            CONSTRAINT derived_metrics_analysis_run_id_fkey FOREIGN KEY (analysis_run_id)
                REFERENCES public.analysis_runs(id) ON DELETE SET NULL,
            CONSTRAINT derived_metrics_measurement_type_id_fkey FOREIGN KEY (measurement_type_id)
                REFERENCES public.measurement_types(id) ON DELETE SET NULL,
            CONSTRAINT derived_metrics_run_id_fkey FOREIGN KEY (run_id)
                REFERENCES public.runs(id) ON DELETE CASCADE
        );
        CREATE INDEX idx_derived_metrics_latest_key ON public.derived_metrics
            USING btree (run_id, result_type, variable_code, method_version, version);
        CREATE INDEX idx_derived_metrics_run_created ON public.derived_metrics
            USING btree (run_id, created_at);
    """)
    op.execute(_WORKSPACE_FUNCTION)
    op.execute(_set_based_inputs()._SET_BASED_DERIVED_METRIC_INPUTS)
    op.execute("""
        CREATE TRIGGER trg_derived_metrics_immutable_lineage
            BEFORE UPDATE OF run_id ON public.derived_metrics
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('run_id');
        CREATE CONSTRAINT TRIGGER trg_derived_metrics_input_workspace
            AFTER INSERT OR UPDATE OF run_id, analysis_run_id, input_measurement_ids
            ON public.derived_metrics DEFERRABLE INITIALLY IMMEDIATE
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_derived_metric_inputs();
        CREATE CONSTRAINT TRIGGER trg_derived_metrics_workspace
            AFTER INSERT OR UPDATE ON public.derived_metrics DEFERRABLE INITIALLY IMMEDIATE
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_derived_metric_workspace();
    """)
