"""Record the declared source of a run's working volume and its density.

``run_volume_sources`` holds at most one row per run: the source (``measured``,
``weight_over_density``, ``controller`` or ``reconstructed``), the metric whose channel
holds the series, what a measured probe reads, and for weight over density the statement
that the broth mass is tared and the density in g/L as a series, a value with its range
or a declared constant with its source. Its key into ``runs`` carries the workspace, and
deleting the run deletes it. The audit target check admits ``run_volume_source``.

No existing row is touched: every run starts with no declared source and so no volume.
Alpha needs no corpus reload.

Downgrade deletes the declarations' audit rows, narrows the target check and drops the
table with every declaration.

Revision ID: run_volume_sources_20261201_01
Revises: sample_volume_20261201_01
Create Date: 2026-12-01
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "run_volume_sources_20261201_01"
down_revision = "sample_volume_20261201_01"
branch_labels = None
depends_on = None

_TARGETS = (
    "access_request", "artifact", "artifact_request", "assay_result", "board",
    "curation_action", "data_source", "delegated_credential", "experiment",
    "ingestion_job", "measurement", "metric", "metric_quality_rules", "metric_mapping",
    "organism", "pilot_catalogue_plan", "process_phase", "report_publication",
    "response_job", "retained_storage", "run", "run_event", "sample",
    "scientific_rate_unit", "source_profile", "species", "system_setting", "unit", "upload",
    "user",
)
_CHECKS = (
    (
        "chk_run_volume_sources_source",
        "source IN ('measured', 'weight_over_density', 'controller', 'reconstructed')",
    ),
    (
        "chk_run_volume_sources_reading",
        (
            "(source = 'measured') = (reading IS NOT NULL) "
            "AND (reading IS NULL OR reading IN ('ungassed_volume', 'gassed_level'))"
        ),
    ),
    (
        "chk_run_volume_sources_tared",
        (
            "(source = 'weight_over_density') = (broth_mass_tared IS NOT NULL) "
            "AND broth_mass_tared IS NOT FALSE"
        ),
    ),
    (
        "chk_run_volume_sources_density_form",
        (
            "(source = 'weight_over_density') = (density_form IS NOT NULL) "
            "AND (density_form IS NULL OR density_form IN ('series', 'value', 'constant'))"
        ),
    ),
    (
        "chk_run_volume_sources_density_fields",
        (
            "(density_form IS NOT DISTINCT FROM 'series') = (density_metric_id IS NOT NULL) "
            "AND COALESCE(density_form IN ('value', 'constant'), false) "
            "= (density_g_per_l IS NOT NULL) "
            "AND (density_form IS NOT DISTINCT FROM 'value') = (density_start_hours IS NOT NULL) "
            "AND (density_form IS NOT DISTINCT FROM 'value') = (density_end_hours IS NOT NULL) "
            "AND (density_form IS NOT DISTINCT FROM 'constant') = (density_source IS NOT NULL)"
        ),
    ),
    (
        "chk_run_volume_sources_density_range",
        "density_start_hours IS NULL OR density_start_hours <= density_end_hours",
    ),
    (
        "chk_run_volume_sources_density_source",
        "density_source IS NULL OR length(btrim(density_source)) > 0",
    ),
)


def _audit_targets(values: tuple[str, ...]) -> None:
    members = ", ".join(f"'{value}'" for value in sorted(values))
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute("ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check "
               f"CHECK (target_type IN ({members}))")


def upgrade() -> None:
    """Create the declaration table and admit its audit target."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "run_volume_sources",
        sa.Column("id", uuid, server_default=sa.text("uuid_generate_v4()"), nullable=False),
        sa.Column("workspace_id", uuid, nullable=False),
        sa.Column("run_id", uuid, nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("reading", sa.String(32), nullable=True),
        sa.Column("metric_id", uuid, nullable=False),
        sa.Column("broth_mass_tared", sa.Boolean(), nullable=True),
        sa.Column("density_form", sa.String(16), nullable=True),
        sa.Column("density_metric_id", uuid, nullable=True),
        sa.Column("density_g_per_l", sa.Float(), nullable=True),
        sa.Column("density_start_hours", sa.Float(), nullable=True),
        sa.Column("density_end_hours", sa.Float(), nullable=True),
        sa.Column("density_source", sa.Text(), nullable=True),
        sa.Column("principal_id", uuid, nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("declared_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="run_volume_sources_pkey"),
        sa.UniqueConstraint("run_id", name="uq_run_volume_sources_run"),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="run_volume_sources_run_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["metric_id"], ["measurement_types.id"], name="run_volume_sources_metric_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["density_metric_id"],
            ["measurement_types.id"],
            name="run_volume_sources_density_metric_id_fkey",
        ),
        *(sa.CheckConstraint(condition, name=name) for name, condition in _CHECKS),
    )
    _audit_targets((*_TARGETS, "run_volume_source"))


def downgrade() -> None:
    """Delete the declarations' audit rows, narrow the target check and drop the table."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DELETE FROM audit_logs WHERE target_type = 'run_volume_source'")
    _audit_targets(_TARGETS)
    op.drop_table("run_volume_sources")
