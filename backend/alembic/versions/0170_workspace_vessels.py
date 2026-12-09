"""Add workspace vessels and an optional same-workspace vessel link on runs.

Alpha needs no corpus reload. Existing runs keep a null vessel link and their stored
results are unchanged. Downgrade drops vessel records, links and vessel audit entries.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import TIMESTAMP

from alembic import op

revision = "workspace_vessels_20261209"
down_revision = "service_principal_keys_20261208"
branch_labels = None
depends_on = None

_GEOMETRY = ("total_volume_l", "tank_diameter_m", "impeller_diameter_m")
_OPTIONAL = ("power_number", "max_airflow_l_min", "max_agitation_rpm", "max_head_pressure_kpa")

_TARGETS = (
    "'access_request', 'artifact', 'artifact_request', 'assay_result', 'board', "
    "'curation_action', 'data_source', 'delegated_credential', 'experiment', 'ingestion_job', "
    "'measurement', 'metric', 'metric_quality_rules', 'metric_mapping', 'organism', "
    "'pilot_catalogue_plan', 'process_phase', 'report_publication', 'response_job', "
    "'retained_storage', 'run', 'run_event', 'run_calibration', 'run_solution', "
    "'run_solution_addition', 'run_volume_source', 'sample', 'scientific_rate_unit', "
    "'source_profile', 'species', 'system_command', 'system_setting', 'unit', 'upload', 'user', "
    "'run_gas_source'"
)


def _audit_targets(targets: str) -> None:
    name = "audit_logs_target_type_check"
    op.drop_constraint(name, "audit_logs", type_="check")
    op.create_check_constraint(name, "audit_logs", f"target_type IN ({targets})")


def upgrade() -> None:
    """Add vessel records, audit support and same-workspace run links."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "vessels",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuid_generate_v4()"), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        *(sa.Column(name, sa.Float(), nullable=False) for name in _GEOMETRY),
        sa.Column("impeller_type", sa.String(30), nullable=False),
        sa.Column("impeller_count", sa.Integer(), nullable=False),
        *(sa.Column(name, sa.Float()) for name in _OPTIONAL),
        sa.Column("power_number_origin", sa.String(20)),
        sa.Column("power_number_reference", sa.String(500)),
        sa.Column("baffle_count", sa.Integer(), nullable=False),
        sa.Column("sparger_type", sa.String(100), nullable=False),
        sa.Column("record_revision", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column(
            "created_at",
            TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.UniqueConstraint("id", "workspace_id", name="uq_vessels_id_workspace"),
        sa.CheckConstraint(
            "impeller_type IN ('rushton_turbine', 'pitched_blade', 'marine_propeller', 'other')",
            name="chk_vessels_impeller_type",
        ),
        sa.CheckConstraint("impeller_count > 0 AND baffle_count >= 0", name="chk_vessels_counts"),
        sa.CheckConstraint(
            "power_number IS NULL AND power_number_origin IS NULL AND power_number_reference IS NULL "
            "OR power_number IS NOT NULL AND power_number_origin IS NOT NULL "
            "AND power_number_origin IN ('vendor_sheet', 'measured', 'literature') "
            "AND power_number_reference IS NOT NULL AND length(btrim(power_number_reference)) > 0",
            name="chk_vessels_power_evidence",
        ),
        sa.CheckConstraint(
            " AND ".join(
                f"{name} > 0 AND {name} < 'Infinity'::float8" for name in (*_GEOMETRY, *_OPTIONAL)
            ),
            name="chk_vessels_positive_finite",
        ),
    )
    _audit_targets(_TARGETS + ", 'vessel'")
    op.create_index(
        "idx_vessels_workspace_created_id", "vessels", ["workspace_id", "created_at", "id"]
    )
    op.add_column("runs", sa.Column("vessel_id", sa.Uuid()))
    op.create_foreign_key(
        "runs_vessel_id_fkey",
        "runs",
        "vessels",
        ["vessel_id", "workspace_id"],
        ["id", "workspace_id"],
    )
    op.create_index(
        "idx_runs_workspace_vessel",
        "runs",
        ["workspace_id", "vessel_id"],
        postgresql_where=sa.text("vessel_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Remove run links before dropping their vessel records."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index("idx_runs_workspace_vessel", table_name="runs")
    op.drop_constraint("runs_vessel_id_fkey", "runs", type_="foreignkey")
    op.drop_column("runs", "vessel_id")
    op.drop_table("vessels")
    op.execute("DELETE FROM audit_logs WHERE target_type = 'vessel'")
    _audit_targets(_TARGETS)
