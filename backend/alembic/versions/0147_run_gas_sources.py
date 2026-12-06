"""Add run gas source declarations and the molar respiratory quotient metric.

Alpha needs no corpus reload. Register and activate any pilot plan against
the updated catalog. Downgrade drops declarations and their audit history.
The metric and unit remain available to imported observations.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "run_gas_sources_20261206"
down_revision = "sample_storage_ph_20261206_01"
branch_labels = None
depends_on = None

_TARGETS = (
    "access_request", "artifact", "artifact_request", "assay_result", "board",
    "curation_action", "data_source", "delegated_credential", "experiment", "ingestion_job",
    "measurement", "metric", "metric_quality_rules", "metric_mapping", "organism",
    "pilot_catalogue_plan", "process_phase", "report_publication", "response_job",
    "retained_storage", "run", "run_event", "run_calibration", "run_solution",
    "run_solution_addition", "run_volume_source", "sample", "scientific_rate_unit",
    "source_profile", "species", "system_command", "system_setting", "unit", "upload", "user",
)


def _audit_targets(targets: tuple[str, ...]) -> None:
    members = ", ".join(f"'{target}'" for target in targets)
    name = "audit_logs_target_type_check"
    op.drop_constraint(name, "audit_logs", type_="check")
    op.create_check_constraint(name, "audit_logs", f"target_type IN ({members})")


def upgrade() -> None:
    """Create the run declaration and register the molar RQ unit and metric."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "run_gas_sources",
        sa.Column("run_id", sa.Uuid, primary_key=True),
        sa.Column("workspace_id", sa.Uuid, nullable=False),
        sa.Column("declaration", postgresql.JSONB, nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"], ["runs.id", "runs.workspace_id"],
            name="fk_run_gas_sources_run", ondelete="CASCADE",
        ),
        sa.CheckConstraint("jsonb_typeof(declaration) = 'object'", name="ck_run_gas_sources_object"),
    )
    op.execute("""
        CREATE FUNCTION check_run_gas_acquisitions() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (
                SELECT FROM jsonb_path_query(
                    NEW.declaration->'gas', '$.**.acquisition_selection.bindings[*]'
                ) AS binding
                WHERE (binding->>'run_id')::uuid IS DISTINCT FROM NEW.run_id
                    OR NOT EXISTS (
                        SELECT FROM acquisitions
                        WHERE id = (binding->>'acquisition_id')::uuid
                            AND run_id = NEW.run_id AND workspace_id = NEW.workspace_id
                    )
            ) THEN
                RAISE EXCEPTION 'gas inputs must bind acquisitions of their run'
                    USING ERRCODE = '23503';
            END IF;
            RETURN NEW;
        END $$;

        CREATE TRIGGER run_gas_acquisitions
        BEFORE INSERT OR UPDATE ON run_gas_sources
        FOR EACH ROW EXECUTE FUNCTION check_run_gas_acquisitions();
    """)
    _audit_targets((*_TARGETS, "run_gas_source"))
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM units WHERE symbol = 'mol/mol') THEN
                INSERT INTO units (symbol, name, unit_type)
                VALUES ('mol/mol', 'moles per mole', 'dimensionless');
            END IF;
            IF NOT EXISTS (SELECT FROM measurement_types WHERE code = 'rq') THEN
                INSERT INTO measurement_types (
                    code, name, default_unit_id, description, measurement_category, is_timeseries,
                    alternative_names
                )
                SELECT 'rq', 'Respiratory quotient', id,
                    'Molar CO2 evolution per mole of O2 uptake', 'process_variable', true,
                    '["RQ", "RQ (mol/mol)"]'::jsonb
                FROM units WHERE symbol = 'mol/mol';
            END IF;
        END $$;
    """)


def downgrade() -> None:
    """Drop declarations and their audit history while retaining compatible catalog rows."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DELETE FROM audit_logs WHERE target_type = 'run_gas_source'")
    _audit_targets(_TARGETS)
    op.drop_table("run_gas_sources")
    op.execute("DROP FUNCTION check_run_gas_acquisitions()")
