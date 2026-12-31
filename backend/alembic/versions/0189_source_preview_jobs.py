"""Keep layout review inputs and results for the life of the staged source.

Alpha needs no corpus reload.
"""

import sqlalchemy as sa
from alembic import op

revision = "source_preview_jobs_20261231"
down_revision = "treatment_comparison_20261230"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "source_preview_jobs",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("source_file_id", sa.UUID(), nullable=False),
        sa.Column("request", sa.Text(), nullable=False),
        sa.Column("catalog_epoch", sa.BigInteger(), nullable=False),
        sa.Column("result", sa.Text()),
        sa.Column("layout_signature", sa.Text()),
        sa.ForeignKeyConstraint(
            ["id", "workspace_id"],
            ["jobs.id", "jobs.workspace_id"],
            name="fk_source_preview_job",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_file_id", "workspace_id"],
            ["staged_source_files.id", "staged_source_files.workspace_id"],
            name="fk_source_preview_file",
            ondelete="CASCADE",
        ),
    )
    op.create_index("idx_source_preview_file", "source_preview_jobs", ["source_file_id"])


def downgrade() -> None:
    op.drop_table("source_preview_jobs")
