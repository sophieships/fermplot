"""Allow an identical pilot plan to be registered once per catalog epoch.

Existing registrations and their references stay intact. Alpha needs no corpus reload.
Downgrade refuses when the same plan has registrations in multiple epochs.

Revision ID: pilot_plan_epoch_20261204_01
Revises: amount_units_20261204_01
Create Date: 2026-12-04
"""

from alembic import op

revision = "pilot_plan_epoch_20261204_01"
down_revision = "amount_units_20261204_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Enforce uniqueness within each catalog epoch."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint(
        "uq_pilot_catalogue_registrations_plan", "pilot_catalogue_registrations", type_="unique"
    )
    op.create_unique_constraint(
        "uq_pilot_catalogue_registrations_plan_epoch",
        "pilot_catalogue_registrations",
        ["plan_digest", "catalogue_epoch"],
    )


def downgrade() -> None:
    """Restore digest-only uniqueness where all registrations can be retained."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_unique_constraint(
        "uq_pilot_catalogue_registrations_plan", "pilot_catalogue_registrations", ["plan_digest"]
    )
    op.drop_constraint(
        "uq_pilot_catalogue_registrations_plan_epoch",
        "pilot_catalogue_registrations",
        type_="unique",
    )
