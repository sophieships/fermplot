"""Tie a metric mapping's unit state to whether it carries a unit.

``resolved`` and ``absent_default`` name a unit, so they require ``unit_id``;
``absent`` and ``explicit_unresolved`` name none, so they forbid it. Every writer already
obeys the rule; the CHECK is added without a backfill, so a row that breaks it stops the
upgrade rather than being rewritten.

Revision ID: mapping_unit_check_20261107_01
Revises: access_pending_20261107_01
Create Date: 2026-11-07
"""

from alembic import op

revision = "mapping_unit_check_20261107_01"
down_revision = "access_pending_20261107_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the pairing check."""
    op.execute(
        "ALTER TABLE metric_mappings ADD CONSTRAINT chk_metric_mappings_unit_resolution_unit "
        "CHECK ((unit_resolution IN ('resolved','absent_default')) = (unit_id IS NOT NULL))"
    )


def downgrade() -> None:
    """Drop the pairing check."""
    op.execute(
        "ALTER TABLE metric_mappings DROP CONSTRAINT chk_metric_mappings_unit_resolution_unit"
    )
