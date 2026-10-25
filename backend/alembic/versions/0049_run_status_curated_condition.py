"""Lock the run status vocabulary and give the curated row its own value condition.

``runs.status`` gains the CHECK the writers already obey. ``measurements`` gains
``value_condition`` so the curated row says itself whether its value is a reading or an
unavailable observation; the backfill copies the condition from the normalized row the
curated row descends from, and classifies a curated NaN without lineage as ``nan``. The
pairing CHECK differs from the source tables: the curated row keeps NaN in the value
column for an unavailable observation, so only a finite value may be ``finite``.

Revision ID: run_slice_20261023_01
Revises: run_duration_20261022_01
Create Date: 2026-10-23
"""

from alembic import op

revision = "run_slice_20261023_01"
down_revision = "run_duration_20261022_01"
branch_labels = None
depends_on = None

_RUN_STATUSES = "'draft', 'running', 'completed', 'archived'"
_CONDITIONS = "'finite', 'nan', 'pos_inf', 'neg_inf', 'blank', 'invalid_lexical'"
_FINITE_VALUE = "(value_numeric IS NOT NULL AND value_numeric <> 'NaN'::double precision)"


def upgrade() -> None:
    """Add both checks after a backfill that reads each curated row's lineage once."""
    op.execute(
        f"ALTER TABLE runs ADD CONSTRAINT chk_runs_status CHECK (status IN ({_RUN_STATUSES}))"
    )
    op.execute(
        "ALTER TABLE measurements ADD COLUMN value_condition varchar(20) NOT NULL DEFAULT 'finite'"
    )
    op.execute(
        """
        UPDATE measurements AS m
        SET value_condition = n.value_condition
        FROM measurements_normalized AS n
        WHERE m.normalized_measurement_id = n.id AND n.value_condition <> 'finite'
        """
    )
    op.execute(
        f"UPDATE measurements SET value_condition = 'nan' "
        f"WHERE value_condition = 'finite' AND NOT {_FINITE_VALUE}"
    )
    op.execute(
        "ALTER TABLE measurements "
        f"ADD CONSTRAINT chk_measurements_value_condition "
        f"CHECK (value_condition IN ({_CONDITIONS})), "
        f"ADD CONSTRAINT chk_measurements_value_condition_numeric "
        f"CHECK ((value_condition = 'finite') = {_FINITE_VALUE})"
    )


def downgrade() -> None:
    """Drop the curated condition and the status check; the curated NaN marker remains."""
    op.execute("ALTER TABLE measurements DROP CONSTRAINT chk_measurements_value_condition_numeric")
    op.execute("ALTER TABLE measurements DROP CONSTRAINT chk_measurements_value_condition")
    op.drop_column("measurements", "value_condition")
    op.execute("ALTER TABLE runs DROP CONSTRAINT chk_runs_status")
