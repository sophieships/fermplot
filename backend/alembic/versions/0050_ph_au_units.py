"""Add the pH and absorbance units and give six metrics a canonical unit.

``pH`` and ``AU`` are new root units: neither converts to ``1``, to ``%`` or to each
other, so a ratio of two pH values or a pH plotted on a fraction axis has no conversion to
hide behind. ``OD`` is an alias of ``AU``. ``L/min`` is added as a root so ``airflow_lpm``
can name it; ``L``, ``g/L`` and ``kg`` already exist.

A symbol already in the catalogue is reused, never duplicated. The revision refuses,
naming the row, when the catalogue already gives one of these spellings another meaning:
a ``pH`` or ``AU`` unit that converts to another unit, a unit whose symbol differs but
matches under the resolver's lookup key, or an alias of that spelling that names another
unit. Reusing such a row would make the new unit convertible or shadow it.

A metric whose ``default_unit_id`` is NULL takes its unit, with a ``metric_revisions``
snapshot of the previous definition and a version bump, as every catalogue edit does. A
metric already holding that unit is left alone. A metric holding another unit, such as the
dimensionless ``1`` an operator plan may have adopted for ``ph`` or ``od_600``, keeps it
and the revision logs it: replacing a reviewed canonical unit restates historical assay
canonical values, which is the operator plan's job. A missing metric is skipped; a fresh
database seeds the catalogue after migrating. No observation, mapping or evidence row is
written; the global catalogue epoch advances through the existing triggers.

Downgrade keeps the units, the alias and the defaults: the previous revision's schema
holds them unchanged, and observations written since may reference them.

Revision ID: ph_au_units_20261027_01
Revises: run_slice_20261023_01
Create Date: 2026-10-27
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "ph_au_units_20261027_01"
down_revision = "run_slice_20261023_01"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

_UNITS = (
    ("pH", "pH", "acidity", True),
    ("AU", "absorbance unit", "absorbance", True),
    ("L/min", "liters per minute", "volumetric_flow", False),
)
_ALIASES = (("OD", "AU"),)
_DEFAULTS = (
    ("ph", "pH"),
    ("od_600", "AU"),
    ("airflow_lpm", "L/min"),
    ("sampled_volume", "L"),
    ("amino_acids", "g/L"),
    ("amino_acids_delivered", "kg"),
)
_SNAPSHOT_FIELDS = (
    "code", "name", "description", "default_unit_id", "data_type", "valid_range_min",
    "valid_range_max", "quality_rules", "metadata_schema", "molar_mass", "method", "basis",
    "wavelength", "assay_type", "is_timeseries", "alternative_names",
    "measurement_category", "is_active", "is_reviewed", "analysis_role",
)


def _key(symbol: str) -> str:
    return symbol.strip().replace("µ", "μ")


def _catalogue(bind):
    units = bind.execute(sa.text("SELECT id, symbol, base_unit_id FROM units")).all()
    aliases = bind.execute(sa.text("SELECT alias, unit_id FROM unit_aliases")).all()
    return units, aliases


def _ensure_unit(bind, symbol: str, name: str, unit_type: str, root: bool):
    units, aliases = _catalogue(bind)
    claims = [unit for unit in units if _key(unit.symbol) == _key(symbol)]
    if any(unit.symbol != symbol for unit in claims):
        raise RuntimeError(f"Unit {claims[0].symbol!r} already claims the {symbol!r} spelling")
    existing = claims[0] if claims else None
    if existing is not None and root and existing.base_unit_id is not None:
        raise RuntimeError(f"Existing unit {symbol!r} ({existing.id}) converts to another unit")
    for alias in aliases:
        if _key(alias.alias) == _key(symbol) and (
            existing is None or alias.unit_id != existing.id
        ):
            raise RuntimeError(f"Alias {alias.alias!r} already names unit {alias.unit_id}")
    if existing is not None:
        return existing.id
    return bind.execute(
        sa.text(
            "INSERT INTO units (symbol, name, unit_type) VALUES (:symbol, :name, :unit_type) "
            "RETURNING id"
        ),
        {"symbol": symbol, "name": name, "unit_type": unit_type},
    ).scalar_one()


def _ensure_alias(bind, alias: str, unit_id) -> None:
    units, aliases = _catalogue(bind)
    for unit in units:
        if _key(unit.symbol) == _key(alias):
            raise RuntimeError(f"Unit {unit.symbol!r} already claims the {alias!r} spelling")
    claims = [row for row in aliases if _key(row.alias) == _key(alias)]
    if any(row.unit_id != unit_id for row in claims):
        raise RuntimeError(f"Alias {alias!r} already names another unit")
    if not claims:
        bind.execute(
            sa.text("INSERT INTO unit_aliases (unit_id, alias) VALUES (:unit_id, :alias)"),
            {"unit_id": unit_id, "alias": alias},
        )


def _adopt_default(bind, code: str, symbol: str) -> None:
    metric = bind.execute(
        sa.text(
            "SELECT mt.id, mt.default_unit_id, current.symbol AS current_symbol, target.id "
            "AS target_id FROM measurement_types mt "
            "LEFT JOIN units current ON current.id = mt.default_unit_id "
            "JOIN units target ON target.symbol = :symbol WHERE mt.code = :code"
        ),
        {"code": code, "symbol": symbol},
    ).one_or_none()
    if metric is None or metric.default_unit_id == metric.target_id:
        return
    if metric.default_unit_id is not None:
        logger.warning(
            "Metric %s keeps its canonical unit %r instead of %r",
            code, metric.current_symbol, symbol,
        )
        return
    snapshot = ", ".join(f"'{field}', {field}" for field in _SNAPSHOT_FIELDS)
    bind.execute(
        sa.text(
            "INSERT INTO metric_revisions "
            "(measurement_type_id, version, changed_by, snapshot, change_note) "
            f"SELECT id, current_version, :changed_by, jsonb_build_object({snapshot}), :note "
            "FROM measurement_types WHERE id = :id"
        ),
        {
            "id": metric.id,
            "changed_by": f"alembic {revision}",
            "note": f"Canonical unit {symbol} (revision {revision})",
        },
    )
    bind.execute(
        sa.text(
            "UPDATE measurement_types SET default_unit_id = :unit_id, "
            "current_version = current_version + 1, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = :id"
        ),
        {"id": metric.id, "unit_id": metric.target_id},
    )


def upgrade() -> None:
    """Add the units and alias, then adopt each unset canonical unit with a revision."""
    bind = op.get_bind()
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE units, unit_aliases, measurement_types IN SHARE ROW EXCLUSIVE MODE")
    unit_ids = {
        symbol: _ensure_unit(bind, symbol, name, unit_type, root)
        for symbol, name, unit_type, root in _UNITS
    }
    for alias, symbol in _ALIASES:
        _ensure_alias(bind, alias, unit_ids[symbol])
    for code, symbol in _DEFAULTS:
        _adopt_default(bind, code, symbol)


def downgrade() -> None:
    """Keep the catalogue rows; the previous schema holds them and observations may use them."""
