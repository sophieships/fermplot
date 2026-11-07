"""Give each account the generation its invite and reset links must carry.

Every user starts at generation 0. Links signed before this revision carry no generation,
so they stop working when it applies.

Revision ID: link_generation_20261107_01
Revises: ingest_status_guard_20261107_01
Create Date: 2026-11-07
"""

from alembic import op

revision = "link_generation_20261107_01"
down_revision = "ingest_status_guard_20261107_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the link generation, 0 for every existing account."""
    op.execute("ALTER TABLE users ADD COLUMN link_generation INTEGER NOT NULL DEFAULT 0")


def downgrade() -> None:
    """Drop the link generation."""
    op.execute("ALTER TABLE users DROP COLUMN link_generation")
