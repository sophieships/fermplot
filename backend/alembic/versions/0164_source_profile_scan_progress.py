"""Store the last processed file for each source profile approval scan.

Existing jobs start without a cursor. Downgrade drops cursors and keeps recorded
matches and jobs. Alpha needs no corpus reload.
"""

import sqlalchemy as sa
from alembic import op

revision = "source_profile_scan_20261207"
down_revision = "production_start_event_20261207"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the cursor table owned by the job and its workspace."""
    op.create_table(
        "source_profile_scan_progress",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("last_file_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["id", "workspace_id"],
            ["jobs.id", "jobs.workspace_id"],
            name="fk_source_profile_scan_progress_job",
            ondelete="CASCADE",
        ),
    )


def downgrade() -> None:
    """Drop scan cursors and preserve the jobs and matches."""
    op.drop_table("source_profile_scan_progress")
