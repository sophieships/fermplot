"""Store sample storage conditions and run-level pH calibrations.

Alpha can upgrade in place without reloading the corpus. Downgrade drops the
storage conditions and pH declarations and retains the samples and readings.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "sample_storage_ph_20261206_01"
down_revision = "initial_charges_20261206_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the optional facts and constrain the shape of stored sample conditions."""
    op.add_column("samples", sa.Column("storage_condition", postgresql.JSONB()))
    op.create_check_constraint(
        "chk_samples_storage_condition",
        "samples",
        """
        storage_condition IS NULL OR (
            jsonb_typeof(storage_condition) = 'object' AND (
                (jsonb_typeof(storage_condition->'label') = 'string'
                    AND length(btrim(storage_condition->>'label')) BETWEEN 1 AND 255
                    AND storage_condition - 'label' = '{}'::jsonb)
                OR
                (jsonb_typeof(storage_condition->'temperature_c') = 'number'
                    AND storage_condition->>'origin' IN ('lab_preset', 'measured')
                    AND storage_condition - ARRAY['temperature_c', 'origin'] = '{}'::jsonb)
            )
        ) IS TRUE
        """,
    )
    op.add_column("runs", sa.Column("ph_calibration_buffers", postgresql.ARRAY(sa.Numeric())))


def downgrade() -> None:
    """Remove the optional facts."""
    op.drop_column("runs", "ph_calibration_buffers")
    op.drop_column("samples", "storage_condition")
