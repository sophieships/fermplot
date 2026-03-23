"""Fix quality vocabulary.

Revision ID: b48bfe970d86
Revises: 0010
Create Date: 2026-03-22 01:04:59.796548
"""

from alembic import op


revision = "b48bfe970d86"
down_revision = "0011"
branch_labels = None
depends_on = None


QUALITY_CHECK = "quality IN ('good','suspect','bad')"


def _replace_check_constraint(table_name: str, constraint_name: str, condition: str) -> None:
    op.execute(f'ALTER TABLE "{table_name}" DROP CONSTRAINT IF EXISTS "{constraint_name}"')
    op.execute(
        f"""
        ALTER TABLE "{table_name}"
        ADD CONSTRAINT "{constraint_name}" CHECK ({condition})
        """
    )


def upgrade() -> None:
    """Normalize legacy quality values and refresh the table constraints."""
    op.execute("UPDATE measurements SET quality = 'suspect' WHERE quality = 'questionable'")
    op.execute(
        "UPDATE measurements_normalized SET quality = 'suspect' WHERE quality = 'questionable'"
    )
    # Handle any legacy 'interpolated' rows
    op.execute("UPDATE measurements SET quality = 'good' WHERE quality = 'interpolated'")
    op.execute(
        "UPDATE measurements_normalized SET quality = 'good' WHERE quality = 'interpolated'"
    )
    _replace_check_constraint("measurements", "chk_measurements_quality", QUALITY_CHECK)
    _replace_check_constraint(
        "measurements_normalized",
        "chk_measurements_normalized_quality",
        QUALITY_CHECK,
    )


def downgrade() -> None:
    """Restore the prior quality vocabulary and constraint definitions."""
    # Remove the new constraints
    op.execute(
        'ALTER TABLE "measurements" '
        'DROP CONSTRAINT IF EXISTS "chk_measurements_quality"'
    )
    op.execute(
        'ALTER TABLE "measurements_normalized" '
        'DROP CONSTRAINT IF EXISTS "chk_measurements_normalized_quality"'
    )
    # Reverse the data backfill
    op.execute(
        "UPDATE measurements "
        "SET quality = 'questionable' WHERE quality = 'suspect'"
    )
    op.execute(
        "UPDATE measurements_normalized "
        "SET quality = 'questionable' WHERE quality = 'suspect'"
    )
