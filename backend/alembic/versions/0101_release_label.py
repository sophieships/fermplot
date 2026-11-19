"""Record the release image on each new scalar execution and ingestion attempt.

``analysis_runs.release`` and ``ingestion_jobs.release`` hold the ``IMAGE_TAG`` of the
process that computed the execution or ran the job's latest attempt. Both are nullable
labels outside any digest: existing rows keep null, and a row written outside a
container stays null.

Alpha needs no corpus reload. Downgrade drops both columns and their values.

Revision ID: release_label_20261119_01
Revises: preview_job_kind_20261119_01
Create Date: 2026-11-19
"""

import sqlalchemy as sa
from alembic import op

revision = "release_label_20261119_01"
down_revision = "preview_job_kind_20261119_01"
branch_labels = None
depends_on = None

_TABLES = ("analysis_runs", "ingestion_jobs")


def upgrade() -> None:
    """Add the nullable release column to both tables."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in _TABLES:
        op.add_column(table, sa.Column("release", sa.String(128), nullable=True))


def downgrade() -> None:
    """Drop the release columns."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in _TABLES:
        op.drop_column(table, "release")
