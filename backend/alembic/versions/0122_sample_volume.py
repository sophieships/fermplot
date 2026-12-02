"""Record the broth a sample removes from the vessel, in mL.

Alpha needs no corpus reload: existing samples keep no volume.

Revision ID: sample_volume_20261201_01
Revises: workbook_aliases_20261130_01
Create Date: 2026-12-01
"""

import sqlalchemy as sa
from alembic import op

revision = "sample_volume_20261201_01"
down_revision = "workbook_aliases_20261130_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the nullable volume, positive when present."""
    op.add_column("samples", sa.Column("volume_ml", sa.Float(), nullable=True))
    op.create_check_constraint("chk_samples_volume_ml_positive", "samples", "volume_ml > 0")


def downgrade() -> None:
    """Drop the volume and its check."""
    op.drop_constraint("chk_samples_volume_ml_positive", "samples", type_="check")
    op.drop_column("samples", "volume_ml")
