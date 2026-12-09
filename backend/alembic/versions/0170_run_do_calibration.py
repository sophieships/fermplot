"""Add optional DO calibration evidence on runs. Alpha needs no corpus reload."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "run_do_calibration_20261209"
down_revision = "service_principal_keys_20261208"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Store DO calibrations alongside the run's existing probe evidence."""
    op.add_column("runs", sa.Column("do_calibration", JSONB(none_as_null=True), nullable=True))


def downgrade() -> None:
    """Discard recorded DO calibrations."""
    op.drop_column("runs", "do_calibration")
