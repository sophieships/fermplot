"""Add feed-rate units, metrics and solution rate bases.

Alpha needs no corpus reload. Register and activate the pilot plan against the new
catalogue. Downgrade refuses rate declarations and retains the added units and aliases.
"""

import sqlalchemy as sa

from alembic import op

revision = "feed_rate_basis_20261206"
down_revision = "rebuilt_volume_gas_20261206"
branch_labels = None
depends_on = None

_KINDS = (
    "concentration",
    "cell_content",
    "mass_fraction",
    "active_titer",
    "amount_in_vessel",
    "cumulative_amount_delivered",
    "cumulative_amount_removed",
    "cumulative_net_gas_exchange",
    "inlet_gas_fraction",
    "outlet_gas_fraction",
    "volumetric_consumption_rate",
    "volumetric_evolution_rate",
    "vessel_consumption_rate",
    "vessel_evolution_rate",
    "optical_density",
    "volume",
    "cumulative_volume_withdrawn",
    "vessel_mass",
    "bottle_mass",
    "density",
    "cumulative_mass_delivered",
    "cumulative_volume_delivered",
    "inlet_gas_flow",
    "inlet_gas_flow_setpoint",
    "outlet_gas_flow",
    "analyser_sample_flow",
)
_METRICS = (
    ("feed_volume_rate", "Feed volume rate", "vessel_volume_feed_rate", "mL/h"),
    ("feed_volume_rate_per_liter", "Feed volume rate per liter", "broth_volume_feed_rate", "mL/(h·L)"),
    ("feed_mass_rate", "Feed mass rate", "vessel_mass_feed_rate", "g/h"),
    ("feed_mass_rate_per_liter", "Feed mass rate per liter", "broth_mass_feed_rate", "g/L/h"),
)
_UNITS = (
    ("L/h", "Liters per hour", "volumetric_flow", None, None, None),
    ("mL/h", "Milliliters per hour", "volumetric_flow", "L/h", 1, 1000),
    ("L/(h·L)", "Liters per hour per liter", "volume_feed_rate_density", None, None, None),
    ("mL/(h·L)", "Milliliters per hour per liter", "volume_feed_rate_density", "L/(h·L)", 1, 1000),
    ("g/h", "Grams per hour", "mass_flow", None, None, None),
    ("kg/h", "Kilograms per hour", "mass_flow", "g/h", 1000, 1),
)
_ALIASES = (("mL/L/h", "mL/(h·L)"), ("L/L/h", "L/(h·L)"), ("g/(h·L)", "g/L/h"))


def _constraint(kinds: tuple[str, ...]) -> None:
    table = "measurement_types"
    op.drop_constraint("chk_measurement_types_quantity_kind", table, type_="check")
    op.create_check_constraint("chk_measurement_types_quantity_kind", table, f"quantity_kind IN {kinds}")


def upgrade() -> None:
    """Allow explicit rate bases and install feed rate catalog entries."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _constraint(_KINDS + tuple(kind for _, _, kind, _ in _METRICS))
    op.add_column("run_solutions", sa.Column("rate_basis", sa.String(20)))
    op.create_check_constraint(
        "chk_run_solutions_rate_basis",
        "run_solutions",
        "rate_basis IS NULL OR (channel_metric_id IS NOT NULL "
        "AND rate_basis IN ('vessel', 'current_volume', 'initial_volume'))",
    )
    bind = op.get_bind()
    op.execute("LOCK TABLE units, unit_aliases IN SHARE ROW EXCLUSIVE MODE")
    for symbol, name, unit_type, base, numerator, denominator in _UNITS:
        params = dict(symbol=symbol, name=name, type=unit_type, base=base, num=numerator, den=denominator)
        bind.execute(sa.text("""
            INSERT INTO units (symbol, name, unit_type, base_unit_id,
                               conversion_factor_numerator, conversion_factor_denominator)
            VALUES (:symbol, :name, :type, (SELECT id FROM units WHERE symbol = :base), :num, :den)
            ON CONFLICT (symbol) DO NOTHING
        """), params)
        bind.execute(sa.text("""
            SELECT id FROM units WHERE symbol = :symbol AND unit_type = :type
                AND base_unit_id IS NOT DISTINCT FROM (SELECT id FROM units WHERE symbol = :base)
                AND conversion_factor_numerator IS NOT DISTINCT FROM :num
                AND conversion_factor_denominator IS NOT DISTINCT FROM :den
                AND conversion_offset_numerator IS NULL
        """), params).scalar_one()
    for alias, symbol in _ALIASES:
        params = dict(alias=alias, symbol=symbol)
        if bind.scalar(sa.text("SELECT id FROM units WHERE symbol = :alias"), params):
            raise RuntimeError(f"Unit {alias!r} already claims the feed-rate alias")
        bind.execute(sa.text("""
            INSERT INTO unit_aliases (alias, unit_id)
            VALUES (:alias, (SELECT id FROM units WHERE symbol = :symbol))
            ON CONFLICT (alias) DO NOTHING
        """), params)
        bind.execute(sa.text("""
            SELECT a.id FROM unit_aliases a JOIN units u ON u.id = a.unit_id
            WHERE a.alias = :alias AND u.symbol = :symbol
        """), params).scalar_one()
    for code, name, kind, symbol in _METRICS:
        bind.execute(sa.text("""
            INSERT INTO measurement_types (
                code, name, quantity_kind, measurement_category,
                is_timeseries, valid_range_min, default_unit_id
            )
            VALUES (:code, :name, :kind, 'process_variable', true, 0,
                    (SELECT id FROM units WHERE symbol = :symbol))
        """), dict(code=code, name=name, kind=kind, symbol=symbol))


def downgrade() -> None:
    """Remove unused rate metrics and restore the previous checks."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE run_solutions IN ACCESS EXCLUSIVE MODE")
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM run_solutions WHERE rate_basis IS NOT NULL)")):
        raise RuntimeError("Remove run solution rate declarations before downgrading.")
    for code, _, kind, _ in _METRICS:
        bind.execute(sa.text("""
            DELETE FROM measurement_types
            WHERE code = :code AND quantity_kind = :kind AND current_version = 1
        """), dict(code=code, kind=kind))
    _constraint(_KINDS)
    op.drop_constraint("chk_run_solutions_rate_basis", "run_solutions", type_="check")
    op.drop_column("run_solutions", "rate_basis")
