"""Check the analysis run status vocabulary.

``analysis_runs.status`` gains the CHECK its writers already obey: both write
``completed``, the only value the column holds. A row with any other status blocks the
upgrade.

Revision ID: analysis_status_20261107_01
Revises: link_generation_20261107_01
Create Date: 2026-11-07
"""

from alembic import op

revision = "analysis_status_20261107_01"
down_revision = "link_generation_20261107_01"
branch_labels = None
depends_on = None

_CHECK = "chk_analysis_runs_status"


def upgrade() -> None:
    """Add the status CHECK."""
    op.create_check_constraint(_CHECK, "analysis_runs", "status IN ('completed')")


def downgrade() -> None:
    """Drop the status CHECK."""
    op.drop_constraint(_CHECK, "analysis_runs", type_="check")
