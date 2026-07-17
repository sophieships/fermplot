"""Allow workspace mappings to remain unresolved.

Revision ID: 0007_unresolved_metric_mappings
Revises: 0006_workspace_ownership
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0007_unresolved_metric_mappings"
down_revision = "0006_workspace_ownership"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Permit mappings without a promoted global metric."""
    op.alter_column(
        "metric_mappings",
        "measurement_type_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=True,
    )


def downgrade() -> None:
    """Restore required metric identities when no unresolved rows remain."""
    connection = op.get_bind()
    unresolved = connection.execute(
        sa.text(
            "SELECT count(*) FROM metric_mappings "
            "WHERE measurement_type_id IS NULL"
        )
    ).scalar_one()
    if unresolved:
        raise RuntimeError(
            "Cannot downgrade while unresolved metric mappings exist"
        )
    op.alter_column(
        "metric_mappings",
        "measurement_type_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )
