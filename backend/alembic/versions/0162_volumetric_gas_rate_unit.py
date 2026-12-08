"""Register the calculation unit for volumetric oxygen and carbon dioxide rates.

Adding a unit to the ``mmol/L*hr`` tree changes the unit-evidence fingerprint of
metrics in that tree, including OUR and CER. Stored evidence reads
``unit_evidence_unreviewed`` until the source is reprocessed or its evidence is
restamped. A pilot plan that covers the tree answers ``catalogue_changed`` until
registered again. Alpha needs the Superseded evidence restamp in
``docs/ops/scientific-readiness.md`` or a corpus reload, then a new registration
and activation of the pilot plan.

Downgrade keeps the added unit and its references.
"""

import sqlalchemy as sa

from alembic import op

revision = "volumetric_gas_rate_20261207"
down_revision = "plan_response_limits_20261207"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Register an exact conversion from moles to the existing millimole unit."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE units, unit_aliases IN SHARE ROW EXCLUSIVE MODE")
    bind = op.get_bind()
    base = bind.execute(sa.text("SELECT id FROM units WHERE symbol = 'mmol/L*hr'")).scalar_one()
    present = bind.execute(sa.text("SELECT 1 FROM units WHERE symbol = 'mol/(L·h)'")).scalar()
    # Any statement on units advances the catalogue epoch, even one that inserts nothing.
    if present is None:
        bind.execute(
            sa.text("""
            INSERT INTO units (symbol, name, unit_type, base_unit_id,
                               conversion_factor_numerator, conversion_factor_denominator)
            VALUES ('mol/(L·h)', 'moles per liter per hour', 'rate_density', :base, 1000, 1)
            """),
            {"base": base},
        )
    bind.execute(
        sa.text("""
        SELECT id FROM units WHERE symbol = 'mol/(L·h)' AND unit_type = 'rate_density'
            AND base_unit_id = :base
            AND conversion_factor_numerator = 1000 AND conversion_factor_denominator = 1
            AND conversion_offset_numerator IS NULL AND conversion_offset_denominator IS NULL
        """),
        {"base": base},
    ).scalar_one()


def downgrade() -> None:
    """Keep the calculation unit and any references written since upgrade."""
