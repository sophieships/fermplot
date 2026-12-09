"""Register offline cell densities and gas partial pressures.

Adding the FLEX2 density unit changes the cell-density conversion tree and its
unit-evidence fingerprints. Alpha needs a corpus reload to refresh existing cell
density evidence. Register and activate the pilot plan against the new catalogue.

Downgrade keeps the units, species and density metrics. It removes unused,
unmodified partial-pressure metrics and refuses if the old schema cannot hold
the remaining catalogue or its references.

Revision ID: analyser_metrics_20261209_01
Revises: run_anomaly_profile_20261209
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from alembic import op

revision = "analyser_metrics_20261209_01"
down_revision = "run_anomaly_profile_20261209"
branch_labels = None
depends_on = None

_SPECIES_KINDS = (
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
)
_PLAIN_KINDS = (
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
    "vessel_volume_feed_rate",
    "broth_volume_feed_rate",
    "vessel_mass_feed_rate",
    "broth_mass_feed_rate",
)
_UNITS = (
    ("kPa", "Kilopascals", "pressure", None, None, None),
    ("mmHg", "Millimeters of mercury", "pressure", "kPa", 26_664_477_483, 200_000_000_000),
    (
        "10^5 cells/mL",
        "Hundred thousand cells per milliliter",
        "cell_density",
        "10^6 cells/mL",
        1,
        10,
    ),
)
_METRICS = (
    ("total_cell_density", "Total cell density", "concentration", "total_cells", "10^6 cells/mL"),
    ("dead_cell_density", "Dead cell density", "concentration", "dead_cells", "10^6 cells/mL"),
    ("pco2", "Carbon dioxide partial pressure", "partial_pressure", "carbon_dioxide", "mmHg"),
    ("po2", "Oxygen partial pressure", "partial_pressure", "oxygen", "mmHg"),
)


def _constraints(species_kinds: tuple[str, ...]) -> None:
    table = "measurement_types"
    op.drop_constraint("chk_measurement_types_quantity_kind", table, type_="check")
    op.drop_constraint("chk_measurement_types_species_pairing", table, type_="check")
    op.create_check_constraint(
        "chk_measurement_types_quantity_kind",
        table,
        f"quantity_kind IN {species_kinds + _PLAIN_KINDS}",
    )
    op.create_check_constraint(
        "chk_measurement_types_species_pairing",
        table,
        f"(species IS NOT NULL) = (quantity_kind IS NOT NULL AND quantity_kind IN {species_kinds})",
    )


def _unit_id(bind, symbol: str):
    unit_id = bind.scalar(
        sa.text("SELECT id FROM units WHERE symbol = :symbol"), {"symbol": symbol}
    )
    if unit_id is None:
        raise RuntimeError(f"The catalogue has no {symbol!r} unit")
    return unit_id


def _ensure_unit(bind, symbol, name, unit_type, base, numerator, denominator) -> None:
    existing = bind.execute(
        sa.text("""
            SELECT id, symbol, unit_type, base_unit_id, conversion_factor_numerator,
                   conversion_factor_denominator, conversion_offset_numerator
            FROM units WHERE btrim(symbol) = :symbol ORDER BY symbol
        """),
        {"symbol": symbol},
    ).all()
    if any(unit.symbol != symbol for unit in existing):
        raise RuntimeError(f"Another unit already claims the {symbol!r} spelling")
    unit = existing[0] if existing else None
    for alias, unit_id in bind.execute(
        sa.text("SELECT alias, unit_id FROM unit_aliases WHERE btrim(alias) = :symbol"),
        {"symbol": symbol},
    ):
        if unit is None or unit_id != unit.id:
            raise RuntimeError(f"Alias {alias!r} already names unit {unit_id}")
    base_id = None if base is None else _unit_id(bind, base)
    if unit is None:
        bind.execute(
            sa.text("""
                INSERT INTO units (symbol, name, unit_type, base_unit_id,
                                   conversion_factor_numerator, conversion_factor_denominator)
                VALUES (:symbol, :name, :unit_type, :base_id, :numerator, :denominator)
            """),
            dict(
                symbol=symbol,
                name=name,
                unit_type=unit_type,
                base_id=base_id,
                numerator=numerator,
                denominator=denominator,
            ),
        )
    elif (
        unit.unit_type,
        unit.base_unit_id,
        unit.conversion_factor_numerator,
        unit.conversion_factor_denominator,
        unit.conversion_offset_numerator,
    ) != (unit_type, base_id, numerator, denominator, None):
        raise RuntimeError(f"Unit {symbol!r} ({unit.id}) has a different dimension or conversion")


def _ensure_metric(bind, code, name, kind, species, symbol) -> None:
    unit_id = _unit_id(bind, symbol)
    existing = bind.execute(
        sa.text("""
            SELECT quantity_kind, species, default_unit_id
            FROM measurement_types WHERE code = :code
        """),
        {"code": code},
    ).one_or_none()
    if existing is None:
        bind.execute(
            sa.text("""
                INSERT INTO measurement_types (code, name, quantity_kind, species,
                    measurement_category, valid_range_min, default_unit_id)
                VALUES (:code, :name, :kind, :species, 'offline_assay', 0, :unit_id)
            """),
            dict(code=code, name=name, kind=kind, species=species, unit_id=unit_id),
        )
    elif tuple(existing) != (kind, species, unit_id):
        raise RuntimeError(
            f"Metric {code!r} already has a different kind, species or canonical unit"
        )


def upgrade() -> None:
    """Install the analyser units, species and metrics."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE species, units, unit_aliases IN SHARE ROW EXCLUSIVE MODE")
    _constraints((*_SPECIES_KINDS, "partial_pressure"))
    op.execute("""
        INSERT INTO species (code, name, used_by_cells)
        VALUES ('total_cells', 'Total cells', 'not_known'), ('dead_cells', 'Dead cells', 'not_known')
        ON CONFLICT (code) DO NOTHING
    """)
    bind = op.get_bind()
    for unit in _UNITS:
        _ensure_unit(bind, *unit)
    for metric in _METRICS:
        _ensure_metric(bind, *metric)


def downgrade() -> None:
    """Remove unused gas metrics and restore the prior quantity-kind constraints."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE measurement_types IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DELETE FROM measurement_types
        WHERE code IN ('pco2', 'po2') AND quantity_kind = 'partial_pressure' AND current_version = 1
    """)
    _constraints(_SPECIES_KINDS)
