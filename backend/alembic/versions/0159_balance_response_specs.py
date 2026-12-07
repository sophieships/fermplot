"""Store balance response specifications and their per-input catalog references.

Alpha needs no corpus reload. Downgrade preserves scalar specifications and
refuses while balance specifications or their input references exist.

Revision ID: balance_specs_20261207
Revises: assay_repeats_20261207
Create Date: 2026-12-07 04:36:40.049077
"""

import sqlalchemy as sa
from alembic import op

revision = "balance_specs_20261207"
down_revision = "assay_repeats_20261207"
branch_labels = None
depends_on = None

_VERSIONS = "experiment_response_spec_versions"
_METRICS = "experiment_response_spec_metrics"
_OUTPUT = "chk_experiment_response_spec_versions_output_identity"
_SCALAR_OUTPUT = "(output_unit_id IS NULL) = output_dimensionless"


def upgrade() -> None:
    """Allow balance definitions and pin their input metrics to the owning workspace."""
    op.alter_column(_VERSIONS, "metric_id", existing_type=sa.Uuid(), nullable=True)
    op.create_check_constraint(
        "chk_response_spec_version_metric",
        _VERSIONS,
        "metric_id IS NOT NULL OR spec->>'schema_version' IS NOT DISTINCT FROM '2'",
    )
    op.drop_constraint(_OUTPUT, _VERSIONS, type_="check")
    op.create_check_constraint(
        _OUTPUT,
        _VERSIONS,
        f"{_SCALAR_OUTPUT} "
        "OR (spec->>'schema_version' IS NOT DISTINCT FROM '2' AND NOT output_dimensionless "
        "AND (spec #>> '{calculation,method}' IN ("
        "'growth_rate_on_amounts:v1', 'specific_rate:v1', 'mean_specific_rate:v1')) IS TRUE)",
    )
    op.create_unique_constraint("uq_response_spec_version_workspace", _VERSIONS, ["id", "workspace_id"])
    op.create_table(
        _METRICS,
        sa.Column("spec_version_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("input_key", sa.Text(), nullable=False),
        sa.Column("metric_id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("spec_version_id", "input_key"),
        sa.ForeignKeyConstraint(
            ["spec_version_id", "workspace_id"],
            [f"{_VERSIONS}.id", f"{_VERSIONS}.workspace_id"],
            name="response_spec_metric_version_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["metric_id"], ["measurement_types.id"],
            name="response_spec_metric_metric_fkey", ondelete="RESTRICT",
        ),
    )
    op.create_index("idx_response_spec_metrics_metric", _METRICS, ["metric_id"])
    op.execute("""
        CREATE FUNCTION public.fermplot_guard_response_spec_metric() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' AND EXISTS (
                SELECT 1 FROM public.experiment_response_spec_versions
                WHERE id = NEW.spec_version_id AND spec->>'schema_version' = '2'
                    AND xmin = pg_current_xact_id()::xid
            ) THEN
                RETURN NEW;
            END IF;
            IF TG_OP = 'DELETE' AND NOT EXISTS (
                SELECT 1 FROM public.experiment_response_spec_versions WHERE id = OLD.spec_version_id
            ) THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'response specification metrics are immutable' USING ERRCODE = '23514';
        END $$;
        CREATE TRIGGER trg_response_spec_metrics_immutable
        BEFORE INSERT OR UPDATE OR DELETE ON public.experiment_response_spec_metrics
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_response_spec_metric();
    """)


def downgrade() -> None:
    """Restore scalar-only storage when there are no balance definitions to lose."""
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM public.experiment_response_spec_versions
                       WHERE spec->>'schema_version' = '2')
                OR EXISTS (SELECT 1 FROM public.experiment_response_spec_metrics) THEN
                RAISE EXCEPTION 'stored balance specifications require restoring a compatible backup';
            END IF;
        END $$;
    """)
    op.drop_table(_METRICS)
    op.execute("DROP FUNCTION public.fermplot_guard_response_spec_metric()")
    op.drop_constraint("uq_response_spec_version_workspace", _VERSIONS, type_="unique")
    op.drop_constraint("chk_response_spec_version_metric", _VERSIONS, type_="check")
    op.drop_constraint(_OUTPUT, _VERSIONS, type_="check")
    op.create_check_constraint(_OUTPUT, _VERSIONS, _SCALAR_OUTPUT)
    op.alter_column(_VERSIONS, "metric_id", existing_type=sa.Uuid(), nullable=False)
