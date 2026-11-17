"""Drop ``curation_actions.affected_measurement_ids``.

The column named the curated ``measurements`` rows an action touched. A curation action
now names its points by source cell in ``target_identity`` and writes point overrides, so
nothing writes or reads the column (``docs/contracts/measurement-rw.md``, "Stable
correction identity").

Alpha needs no corpus reload: the corpus loader writes no curation action, and no reader
uses the dropped values.

The downgrade adds the column back as nullable ``jsonb``; the dropped values do not come
back.

Revision ID: drop_affected_ids_20261116_01
Revises: drop_legacy_analysis_20261116_01
Create Date: 2026-11-16
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "drop_affected_ids_20261116_01"
down_revision = "drop_legacy_analysis_20261116_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Drop the column."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column("curation_actions", "affected_measurement_ids")


def downgrade() -> None:
    """Add the column back, empty."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "curation_actions", sa.Column("affected_measurement_ids", JSONB, nullable=True)
    )
