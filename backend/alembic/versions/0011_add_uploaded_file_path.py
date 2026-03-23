"""Add durable file path storage for uploaded files.

Revision ID: 0011
Revises: 0010
Create Date: 2026-03-22 00:00:01
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "0011"
down_revision = "87e844d44a9f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add file_path to uploaded_files for durable source-file storage."""
    op.add_column("uploaded_files", sa.Column("file_path", sa.Text(), nullable=True))


def downgrade() -> None:
    """Remove file_path from uploaded_files."""
    op.drop_column("uploaded_files", "file_path")
