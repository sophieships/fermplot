"""Initial baseline revision (no-op).

Revision ID: 0001
Revises:
Create Date: 2025-09-04 00:00:00
"""

# revision identifiers, used by Alembic.
revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the baseline revision without schema changes."""
    pass


def downgrade() -> None:
    """Revert the baseline revision without schema changes."""
    pass
