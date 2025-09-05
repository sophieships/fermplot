"""initial baseline revision (no-op)

Revision ID: 0001
Revises: 
Create Date: 2025-09-04 00:00:00
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Baseline revision with no schema changes.
    pass


def downgrade() -> None:
    # No-op downgrade for baseline.
    pass

