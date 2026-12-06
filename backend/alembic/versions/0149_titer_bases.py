"""Add catalogue identities for assayed product on three titer bases.

Alpha needs no corpus reload. Register and activate the pilot plan against the
new catalogue. Downgrade refuses metrics in use and retains the added units.
"""

import sqlalchemy as sa

from alembic import op

revision = "titer_bases_20261206"
down_revision = "plan_factor_codings_20261206"
branch_labels = None
depends_on = None

_SPECIES_KINDS = (
    "concentration", "amount_in_vessel", "cumulative_amount_delivered",
    "cumulative_amount_removed", "cumulative_net_gas_exchange", "inlet_gas_fraction",
    "outlet_gas_fraction", "volumetric_consumption_rate", "volumetric_evolution_rate",
    "vessel_consumption_rate", "vessel_evolution_rate", "optical_density",
)
_PLAIN_KINDS = (
    "volume", "cumulative_volume_withdrawn", "vessel_mass", "bottle_mass", "density",
    "cumulative_mass_delivered", "cumulative_volume_delivered", "inlet_gas_flow",
    "inlet_gas_flow_setpoint", "outlet_gas_flow", "analyser_sample_flow",
)
_METRICS = (
    ("cell_content", "Product cell content", "g/g"),
    ("mass_fraction", "Product mass fraction", "wt%"),
    ("active_titer", "Product activity concentration", "U/mL"),
)


def _constraints(species_kinds: tuple[str, ...]) -> None:
    table = "measurement_types"
    op.drop_constraint("chk_measurement_types_quantity_kind", table, type_="check")
    op.drop_constraint("chk_measurement_types_species_pairing", table, type_="check")
    op.create_check_constraint(
        "chk_measurement_types_quantity_kind", table,
        f"quantity_kind IN {species_kinds + _PLAIN_KINDS}",
    )
    op.create_check_constraint(
        "chk_measurement_types_species_pairing", table,
        f"(species IS NOT NULL) = (quantity_kind IS NOT NULL AND quantity_kind IN {species_kinds})",
    )


def upgrade() -> None:
    """Install the titer units and a product metric for each new kind."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _constraints(_SPECIES_KINDS + tuple(kind for kind, _, _ in _METRICS))
    bind = op.get_bind()
    for symbol, name, unit_type, base in (
        ("g/g", "Grams per gram", "cell_content", None),
        ("wt%", "Weight percent", "mass_fraction", None),
        ("kg/L", "Kilograms per liter", "density", None),
        ("U/mL", "Enzyme units per milliliter", "catalytic_activity_concentration", "U/L"),
    ):
        bind.execute(sa.text("""
            INSERT INTO units (symbol, name, unit_type, base_unit_id,
                               conversion_factor_numerator, conversion_factor_denominator)
            VALUES (:symbol, :name, :type, (SELECT id FROM units WHERE symbol = :base),
                    CASE WHEN :base IS NULL THEN NULL ELSE 1000 END,
                    CASE WHEN :base IS NULL THEN NULL ELSE 1 END)
            ON CONFLICT (symbol) DO NOTHING
        """), {"symbol": symbol, "name": name, "type": unit_type, "base": base})
        bind.execute(sa.text("""
            SELECT id FROM units WHERE symbol = :symbol AND unit_type = :type
                AND base_unit_id IS NOT DISTINCT FROM (SELECT id FROM units WHERE symbol = :base)
                AND conversion_factor_numerator IS NOT DISTINCT FROM
                    CASE WHEN :base IS NULL THEN NULL ELSE 1000 END
                AND conversion_factor_denominator IS NOT DISTINCT FROM
                    CASE WHEN :base IS NULL THEN NULL ELSE 1 END
                AND conversion_offset_numerator IS NULL
        """), {"symbol": symbol, "type": unit_type, "base": base}).scalar_one()
    for kind, name, symbol in _METRICS:
        bind.execute(sa.text("""
            INSERT INTO measurement_types (
                code, name, species, quantity_kind, measurement_category,
                is_timeseries, valid_range_min, default_unit_id
            )
            SELECT :code, :name, 'product', :kind, 'offline_assay', true, 0, id
            FROM units WHERE symbol = :symbol
        """), {"code": f"product_{kind}", "name": name, "kind": kind, "symbol": symbol})


def downgrade() -> None:
    """Remove unused titer metrics and restore the previous vocabulary."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    bind = op.get_bind()
    for kind, _, _ in _METRICS:
        bind.execute(sa.text("""
            DELETE FROM measurement_types
            WHERE code = :code AND quantity_kind = :kind AND current_version = 1
        """), {"code": f"product_{kind}", "kind": kind})
    _constraints(_SPECIES_KINDS)
