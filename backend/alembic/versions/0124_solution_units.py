"""Add the units for declared solution strengths and stock doses.

``g/kg`` and ``mL/L`` are roots for mass and volume fractions. ``% w/w`` converts
to ``g/kg`` by 10, ``% w/v`` to ``g/L`` by 10, ``M`` to ``mM`` by 1000 and
``% v/v`` to ``mL/L`` by 10. Existing rows of the same meaning are reused. The
revision names and refuses conflicting units or aliases that claim those spellings.

The per-metric unit-evidence fingerprint hashes the metric's whole conversion tree.
Every metric with a canonical unit in the ``g/L`` or ``mM`` tree takes a new
fingerprint. Existing evidence reads ``unit_evidence_unreviewed`` until its source
is reprocessed or, for normalized rows, its evidence is restamped. Alpha needs a
corpus reload. The whole-catalog digest also changes, so a registered pilot plan
answers ``catalogue_changed`` until it is registered again.

Downgrade keeps the units so rows written since upgrade can still reference them.

Revision ID: solution_units_20261202_01
Revises: run_volume_sources_20261201_01
Create Date: 2026-12-02
"""

import sqlalchemy as sa
from alembic import op

revision = "solution_units_20261202_01"
down_revision = "run_volume_sources_20261201_01"
branch_labels = None
depends_on = None

_ROOTS = (
    ("g/kg", "grams per kilogram", "mass_fraction"),
    ("mL/L", "millilitres per litre", "volume_fraction"),
)
_DERIVED = (
    ("% w/w", "percent weight by weight", "mass_fraction", "g/kg", 10, 1),
    ("% w/v", "percent weight by volume", "concentration", "g/L", 10, 1),
    ("M", "molar", "concentration", "mM", 1000, 1),
    ("% v/v", "percent volume by volume", "volume_fraction", "mL/L", 10, 1),
)


def _key(symbol: str) -> str:
    return symbol.strip().replace("µ", "μ")


def _catalogue(bind):
    units = bind.execute(
        sa.text(
            "SELECT id, symbol, unit_type, base_unit_id, conversion_factor_numerator AS numerator, "
            "conversion_factor_denominator AS denominator, "
            "conversion_offset_numerator AS offset FROM units"
        )
    ).all()
    aliases = bind.execute(sa.text("SELECT alias, unit_id FROM unit_aliases")).all()
    return units, aliases


def _unit_id(bind, symbol: str):
    unit_id = bind.execute(
        sa.text("SELECT id FROM units WHERE symbol = :symbol"), {"symbol": symbol}
    ).scalar_one_or_none()
    if unit_id is None:
        raise RuntimeError(f"The catalog has no {symbol!r} unit")
    return unit_id


def _converts(unit, base_id, numerator: int | None, denominator: int | None) -> bool:
    return (
        unit.base_unit_id == base_id
        and (unit.numerator, unit.denominator) == (numerator, denominator)
        and not unit.offset
    )


def _claim(bind, symbol: str, unit_type: str):
    units, aliases = _catalogue(bind)
    existing = None
    for unit in units:
        if _key(unit.symbol) == _key(symbol):
            if unit.symbol != symbol:
                raise RuntimeError(f"Unit {unit.symbol!r} already claims the {symbol!r} spelling")
            if unit.unit_type != unit_type:
                raise RuntimeError(
                    f"Existing unit {symbol!r} ({unit.id}) has type {unit.unit_type!r}, "
                    f"expected {unit_type!r}"
                )
            existing = unit
    for alias in aliases:
        if _key(alias.alias) == _key(symbol) and (
            existing is None or alias.unit_id != existing.id
        ):
            raise RuntimeError(f"Alias {alias.alias!r} already names unit {alias.unit_id}")
    return existing


def _insert(bind, symbol: str, name: str, unit_type: str, base_id=None, factor=(None, None)):
    bind.execute(
        sa.text(
            "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
            "conversion_factor_numerator, conversion_factor_denominator) "
            "VALUES (:symbol, :name, :unit_type, :base_id, :numerator, :denominator)"
        ),
        {
            "symbol": symbol,
            "name": name,
            "unit_type": unit_type,
            "base_id": base_id,
            "numerator": factor[0],
            "denominator": factor[1],
        },
    )


def _ensure_derived(bind, symbol, name, unit_type, base, numerator, denominator) -> None:
    base_id = _unit_id(bind, base)
    existing = _claim(bind, symbol, unit_type)
    if existing is None:
        _insert(bind, symbol, name, unit_type, base_id, (numerator, denominator))
    elif not _converts(existing, base_id, numerator, denominator):
        raise RuntimeError(
            f"Existing unit {symbol!r} ({existing.id}) does not convert to {base!r} "
            f"by {numerator}/{denominator} with zero offset"
        )


def _ensure_root(bind, symbol: str, name: str, unit_type: str) -> None:
    existing = _claim(bind, symbol, unit_type)
    if existing is None:
        _insert(bind, symbol, name, unit_type)
    elif not (
        _converts(existing, None, None, None) or _converts(existing, None, 1, 1)
    ):
        raise RuntimeError(f"Existing unit {symbol!r} ({existing.id}) is not an identity root")


def upgrade() -> None:
    """Claim the strength units in the catalog."""
    bind = op.get_bind()
    bind.execute(sa.text("LOCK TABLE units, unit_aliases IN SHARE ROW EXCLUSIVE MODE"))
    for root in _ROOTS:
        _ensure_root(bind, *root)
    for derived in _DERIVED:
        _ensure_derived(bind, *derived)


def downgrade() -> None:
    """Keep the strength units and their references."""
