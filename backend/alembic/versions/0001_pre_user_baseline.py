"""Create the mutable rolling pre-user schema baseline.

Revision ID: pre_user_20260824_01
Revises:
Create Date: 2026-08-23
"""

from alembic import op

from app.db.current_schema import create_current_schema

revision = "pre_user_20260824_01"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the complete current schema on an empty PostgreSQL database."""
    create_current_schema(op.get_bind())


def downgrade() -> None:
    """Refuse destructive reversal of the rolling pre-user baseline."""
    raise RuntimeError(
        "The rolling pre-user baseline cannot be downgraded; "
        "run `make dev-db-rebuild` from the repository root instead."
    )
