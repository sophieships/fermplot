"""Keep event file coordinates and relative times. Alpha needs no corpus reload."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "event_import_20261231"
down_revision = "treatment_comparison_20261230"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("run_events", sa.Column("import_source", postgresql.JSONB()))


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT FROM run_events WHERE import_source IS NOT NULL)")
    ):
        raise RuntimeError("Downgrade would discard imported event sources.")
    op.drop_column("run_events", "import_source")
