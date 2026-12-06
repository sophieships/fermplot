"""Classify stated deliveries at or before hour zero as initial charges.

Alpha can upgrade in place without reloading the corpus. Downgrade retains
every delivery and drops its kind.
"""

import sqlalchemy as sa
from alembic import op

revision = "initial_charges_20261206_01"
down_revision = "response_choices_20261206"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Backfill the kind of every stated delivery and constrain the vocabulary."""
    op.add_column("run_solution_additions", sa.Column("kind", sa.String(14)))
    op.execute(
        "UPDATE run_solution_additions SET kind = CASE "
        "WHEN time_hours <= 0 THEN 'initial_charge' ELSE 'addition' END"
    )
    op.alter_column("run_solution_additions", "kind", nullable=False)
    op.create_check_constraint(
        "chk_run_solution_additions_kind",
        "run_solution_additions",
        "kind IN ('initial_charge', 'addition')",
    )


def downgrade() -> None:
    """Drop the delivery kind and keep the original rows."""
    op.drop_column("run_solution_additions", "kind")
