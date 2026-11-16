"""Add the units the analyser readers state that the catalogue lacks.

The Cedex Bio HT reader states ``mg/L``, ``mmol/L``, ``mmol/l`` and ``U/L``; the
NucleoView reader and a Cedex HiRes samples profile state ``cells/mL``. Each refused with
``unknown_unit``. ``cells/mL`` converts to ``10^6 cells/mL`` by 1/10^6 and ``mg/L`` to
``g/L`` by 1/1000. ``mmol/L`` and ``mmol/l`` are aliases of ``mM``: matching never folds
case, so the lower-case spelling is an alias of its own. ``U/L`` is a new root. An enzyme
unit is the substrate an assay turns over per minute under its own conditions, so ``U/L``
converts neither to the arbitrary ``AU/mL`` nor to the ``mmol/L*hr`` of an uptake rate,
although its dimension matches the latter.

A row that already holds one of these spellings with the same meaning is reused, never
duplicated: a unit with the same base and factor, a root ``U/L``, an alias naming ``mM``,
or a ``mmol/L`` or ``mmol/l`` unit converting to ``mM`` by exactly 1, which is kept in
place of the alias. The revision refuses, naming the row, when the catalogue gives one of
these spellings another meaning: a unit of that symbol that converts otherwise, a unit
whose symbol differs but matches under the resolver's lookup key, or an alias of that
spelling naming another unit.

No observation, mapping or evidence row is written. The per-metric unit-evidence
fingerprint hashes the metric's whole conversion tree, so every metric whose canonical
unit is in the ``g/L`` or ``10^6 cells/mL`` tree takes a new fingerprint, and its
existing normalized rows and assay results are excluded as ``unit_evidence_unreviewed``
until their sources are reprocessed or, for normalized rows, restamped. Alpha needs a
corpus reload afterwards for its glucose, lactate, product and cell density data. The
whole-catalogue digest changes too, so a registered pilot plan answers
``catalogue_changed`` until it is registered again. The global catalogue epoch advances
through the existing triggers.

Downgrade keeps the units and aliases: the previous revision's schema holds them
unchanged, and observations written since may reference them.

Revision ID: analyser_units_20261115_01
Revises: staged_sources_20261115_01
Create Date: 2026-11-15
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "analyser_units_20261115_01"
down_revision = "staged_sources_20261115_01"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

_DERIVED = (
    ("cells/mL", "cells per milliliter", "cell_density", "10^6 cells/mL", 1, 1_000_000),
    ("mg/L", "milligrams per liter", "concentration", "g/L", 1, 1000),
)
_ROOTS = (("U/L", "enzyme units per liter", "catalytic_activity_concentration"),)
_ALIASES = (("mmol/L", "mM"), ("mmol/l", "mM"))


def _key(symbol: str) -> str:
    return symbol.strip().replace("µ", "μ")


def _catalogue(bind):
    units = bind.execute(
        sa.text(
            "SELECT id, symbol, base_unit_id, conversion_factor_numerator AS numerator, "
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
        raise RuntimeError(f"The catalogue has no {symbol!r} unit")
    return unit_id


def _converts(unit, base_id, numerator: int, denominator: int) -> bool:
    return (
        unit.base_unit_id == base_id
        and (unit.numerator, unit.denominator) == (numerator, denominator)
        and not unit.offset
    )


def _claim(bind, symbol: str):
    units, aliases = _catalogue(bind)
    claims = [unit for unit in units if _key(unit.symbol) == _key(symbol)]
    if any(unit.symbol != symbol for unit in claims):
        raise RuntimeError(f"Unit {claims[0].symbol!r} already claims the {symbol!r} spelling")
    existing = claims[0] if claims else None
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
    existing = _claim(bind, symbol)
    if existing is None:
        _insert(bind, symbol, name, unit_type, base_id, (numerator, denominator))
    elif not _converts(existing, base_id, numerator, denominator):
        raise RuntimeError(
            f"Existing unit {symbol!r} ({existing.id}) does not convert to {base!r} "
            f"by {numerator}/{denominator}"
        )


def _ensure_root(bind, symbol: str, name: str, unit_type: str) -> None:
    existing = _claim(bind, symbol)
    if existing is None:
        _insert(bind, symbol, name, unit_type)
    elif existing.base_unit_id is not None:
        raise RuntimeError(f"Existing unit {symbol!r} ({existing.id}) converts to another unit")


def _ensure_alias(bind, alias: str, symbol: str) -> None:
    target_id = _unit_id(bind, symbol)
    units, aliases = _catalogue(bind)
    for unit in units:
        if _key(unit.symbol) != _key(alias):
            continue
        if unit.symbol == alias and _converts(unit, target_id, 1, 1):
            logger.warning("Unit %r converts to %r by 1 and is kept in place of an alias",
                           alias, symbol)
            return
        raise RuntimeError(f"Unit {unit.symbol!r} already claims the {alias!r} spelling")
    claims = [row for row in aliases if _key(row.alias) == _key(alias)]
    if any(row.unit_id != target_id for row in claims):
        raise RuntimeError(f"Alias {alias!r} already names another unit")
    if not claims:
        bind.execute(
            sa.text("INSERT INTO unit_aliases (unit_id, alias) VALUES (:unit_id, :alias)"),
            {"unit_id": target_id, "alias": alias},
        )


def upgrade() -> None:
    """Add the derived units, the root and the aliases, reusing rows of the same meaning."""
    bind = op.get_bind()
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE units, unit_aliases IN SHARE ROW EXCLUSIVE MODE")
    for derived in _DERIVED:
        _ensure_derived(bind, *derived)
    for root in _ROOTS:
        _ensure_root(bind, *root)
    for alias, symbol in _ALIASES:
        _ensure_alias(bind, alias, symbol)


def downgrade() -> None:
    """Keep the catalogue rows; the previous schema holds them and observations may use them."""
