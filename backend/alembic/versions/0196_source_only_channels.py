"""Allow a private source column to have readings before metric assignment.

Alpha needs no corpus reload. Downgrade refuses while unmapped readings or
saved layout decisions exist.
"""

import sqlalchemy as sa
from alembic import op

revision = "source_only_channels_20261231"
down_revision = "source_preview_jobs_20261231"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("measurement_channels", "measurement_type_id", nullable=True)
    op.create_check_constraint(
        "chk_measurement_channels_unassigned",
        "measurement_channels",
        "measurement_type_id IS NOT NULL OR (metric_mapping_id IS NOT NULL AND "
        "variable_name IS NOT NULL AND measurement_type_version IS NULL AND "
        "unit_id IS NULL AND source_unit_id IS NULL AND "
        "unit_evidence IS NULL AND unit_review IS NULL)",
    )
    op.add_column("metric_mappings", sa.Column("column_layout", sa.String(64)))
    op.add_column(
        "metric_mappings",
        sa.Column("reuse_layout", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("idx_metric_mappings_column_layout", "metric_mappings", ["column_layout"])


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT FROM metric_mappings WHERE reuse_layout) OR EXISTS (SELECT FROM measurement_channels WHERE measurement_type_id IS NULL)"
        )
    ):
        raise RuntimeError("Resolve unmapped readings and saved layout decisions before downgrade")
    op.drop_index("idx_metric_mappings_column_layout", table_name="metric_mappings")
    op.drop_column("metric_mappings", "reuse_layout")
    op.drop_column("metric_mappings", "column_layout")
    op.drop_constraint("chk_measurement_channels_unassigned", "measurement_channels")
    op.alter_column("measurement_channels", "measurement_type_id", nullable=False)
