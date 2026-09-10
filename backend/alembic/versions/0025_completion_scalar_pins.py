"""Retain exact immutable scalar lineage for prepared study completion.

Revision ID: completion_pins_20260905_01
Revises: storage_ops_20260905_01
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "completion_pins_20260905_01"
down_revision = "storage_ops_20260905_01"
branch_labels = None
depends_on = None


def upgrade():
    """Add relational scalar pins without rewriting existing unavailable milestones."""
    op.add_column("experiment_completion_snapshots",
                  sa.Column("publishing_transaction_id", sa.BigInteger(), nullable=True))
    op.create_unique_constraint(
        "uq_completion_snapshot_parent", "experiment_completion_snapshots",
        ["id", "experiment_id", "workspace_id"],
    )
    op.create_unique_constraint(
        "uq_analysis_runs_id_run_workspace", "analysis_runs", ["id", "run_id", "workspace_id"],
    )
    op.create_table(
        "experiment_completion_scalar_pins",
        sa.Column("snapshot_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("response_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("experiment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("spec_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("analysis_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("analysis_result_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("input_manifest_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "experiment_id", "workspace_id"],
            ["experiment_completion_snapshots.id", "experiment_completion_snapshots.experiment_id",
             "experiment_completion_snapshots.workspace_id"],
            name="completion_scalar_pin_snapshot_fkey", ondelete="CASCADE",
            deferrable=True, initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["spec_version_id", "response_id", "experiment_id", "workspace_id"],
            ["experiment_response_spec_versions.id", "experiment_response_spec_versions.response_id",
             "experiment_response_spec_versions.experiment_id",
             "experiment_response_spec_versions.workspace_id"],
            name="completion_scalar_pin_spec_fkey", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id", "run_id", "workspace_id"],
            ["analysis_runs.id", "analysis_runs.run_id", "analysis_runs.workspace_id"],
            name="completion_scalar_pin_execution_fkey", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_result_id", "analysis_run_id"],
            ["analysis_results.id", "analysis_results.analysis_run_id"],
            name="completion_scalar_pin_result_fkey", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id", "input_manifest_id"],
            ["analysis_runs.id", "analysis_runs.input_manifest_id"],
            name="completion_scalar_pin_manifest_fkey", ondelete="RESTRICT",
        ),
    )
    op.execute("""
        CREATE FUNCTION public.fermplot_guard_completion_publication()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_TABLE_NAME = 'experiment_completion_snapshots' THEN
                NEW.publishing_transaction_id := txid_current();
            ELSIF NOT EXISTS (
                SELECT 1 FROM public.experiment_completion_snapshots
                WHERE id = NEW.snapshot_id AND publishing_transaction_id = txid_current()
                  AND experiment_id = NEW.experiment_id AND workspace_id = NEW.workspace_id
                  AND response_manifest->>'schema_version' = '2'
            ) THEN
                RAISE EXCEPTION 'completion pins belong to their snapshot publication transaction' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER trg_completion_snapshot_publication
            BEFORE INSERT ON public.experiment_completion_snapshots
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_completion_publication();
        CREATE TRIGGER trg_completion_scalar_pin_publication
            BEFORE INSERT ON public.experiment_completion_scalar_pins
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_completion_publication();
        CREATE FUNCTION public.fermplot_check_completion_scalar_pins()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            snapshot public.experiment_completion_snapshots;
            target uuid;
            expected_count bigint;
            actual_count bigint;
        BEGIN
            target := NEW.id;
            SELECT * INTO snapshot FROM public.experiment_completion_snapshots WHERE id = target;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'completion scalar pin requires its snapshot' USING ERRCODE='23514';
            END IF;
            SELECT count(*) INTO actual_count FROM public.experiment_completion_scalar_pins
                WHERE snapshot_id = target;
            IF snapshot.response_manifest->>'schema_version' = '1' THEN
                IF actual_count <> 0 THEN
                    RAISE EXCEPTION 'unavailable completion cannot contain scalar pins' USING ERRCODE='23514';
                END IF;
                RETURN NULL;
            END IF;
            IF snapshot.response_manifest->>'schema_version' IS DISTINCT FROM '2'
                OR snapshot.response_manifest->>'availability' IS DISTINCT FROM 'prepared'
                OR snapshot.response_manifest#>>'{matrix,experiment_id}' IS DISTINCT FROM snapshot.experiment_id::text
                OR snapshot.response_manifest#>>'{matrix,record_revision}' IS DISTINCT FROM snapshot.record_revision::text
                OR snapshot.response_manifest#>>'{matrix,context_revision}' IS DISTINCT FROM snapshot.context_revision::text
                OR snapshot.response_manifest#>>'{matrix,cohort_complete}' IS DISTINCT FROM 'true' THEN
                RAISE EXCEPTION 'completion prepared manifest parent mismatch' USING ERRCODE='23514';
            END IF;
            SELECT count(*) INTO expected_count
              FROM jsonb_array_elements(snapshot.response_manifest#>'{matrix,rows}') r,
                   jsonb_array_elements(r->'cells') c
             WHERE c->>'analysis_run_id' IS NOT NULL;
            IF expected_count <> actual_count OR EXISTS (
                SELECT 1
                FROM jsonb_array_elements(snapshot.response_manifest#>'{matrix,rows}') r,
                     jsonb_array_elements(r->'cells') c
                WHERE c->>'analysis_run_id' IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM public.experiment_completion_scalar_pins p
                    WHERE p.snapshot_id = target AND p.run_id = (r->>'id')::uuid
                      AND p.response_id = (c->>'response_id')::uuid
                      AND p.spec_version_id = (c->>'spec_version_id')::uuid
                      AND p.analysis_run_id = (c->>'analysis_run_id')::uuid
                      AND p.analysis_result_id = (c->>'analysis_result_id')::uuid
                      AND p.input_manifest_id = (c->>'input_manifest_id')::uuid
                )
            ) OR EXISTS (
                SELECT 1 FROM public.experiment_completion_scalar_pins p
                JOIN public.analysis_runs a ON a.id = p.analysis_run_id
                JOIN public.experiment_response_spec_versions v ON v.id = p.spec_version_id
                JOIN public.scientific_input_manifests m ON m.id = p.input_manifest_id
                WHERE p.snapshot_id = target
                  AND (a.parameters IS DISTINCT FROM v.spec
                    OR m.run_id IS DISTINCT FROM p.run_id
                    OR m.workspace_id IS DISTINCT FROM p.workspace_id)
            ) THEN
                RAISE EXCEPTION 'completion scalar pins do not match retained manifest and specification' USING ERRCODE='23514';
            END IF;
            RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER trg_completion_snapshot_scalar_pins
            AFTER INSERT ON public.experiment_completion_snapshots DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_completion_scalar_pins();
        CREATE TRIGGER trg_completion_scalar_pins_immutable
            BEFORE UPDATE ON public.experiment_completion_scalar_pins
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_update();
        CREATE TRIGGER trg_completion_scalar_pins_retained
            BEFORE DELETE ON public.experiment_completion_scalar_pins
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_retain_experiment_history();
    """)


def downgrade():
    """Remove scalar pin support while preserving the preceding snapshot schema."""
    op.execute("""
        DROP TRIGGER trg_completion_snapshot_scalar_pins ON public.experiment_completion_snapshots;
        DROP TRIGGER trg_completion_snapshot_publication ON public.experiment_completion_snapshots;
        DROP TABLE public.experiment_completion_scalar_pins;
        DROP FUNCTION public.fermplot_guard_completion_publication();
        DROP FUNCTION public.fermplot_check_completion_scalar_pins();
    """)
    op.drop_constraint("uq_analysis_runs_id_run_workspace", "analysis_runs", type_="unique")
    op.drop_constraint("uq_completion_snapshot_parent", "experiment_completion_snapshots", type_="unique")
    op.drop_column("experiment_completion_snapshots", "publishing_transaction_id")
