"""Add per-metric quality rule configuration.

Revision ID: 0002_quality_rules
Revises: 0001_v0_1
Create Date: 2026-05-18 00:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002_quality_rules"
down_revision = "0001_v0_1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add quality_rules to measurement_types."""
    op.add_column(
        "measurement_types",
        sa.Column(
            "quality_rules",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    """Remove quality_rules from measurement_types."""
    op.drop_column("measurement_types", "quality_rules")
