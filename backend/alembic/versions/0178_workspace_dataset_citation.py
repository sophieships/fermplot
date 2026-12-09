"""Store a dataset citation once per workspace.

Alpha does not need a corpus reload. The public example loader fills the citation.

Revision ID: workspace_citation_20261209
Revises: split_plot_design_20261209
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "workspace_citation_20261209"
down_revision = "run_liquid_fraction_20261209"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add optional public dataset attribution to workspaces."""
    op.add_column("workspaces", sa.Column("dataset_citation", JSONB(none_as_null=True)))


def downgrade() -> None:
    """Drop workspace dataset attribution."""
    op.drop_column("workspaces", "dataset_citation")
