"""The one service that turns a supplied unit symbol into a catalog unit.

Every write path that carries a unit resolves through it, and none keeps its own symbol
dictionary (docs/contracts/metric-identity.md, "Unit resolution amendment (2026-08-30)"
and "Unit resolution delivery amendment (2026-09-04)").
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Unit, UnitAlias, UnitResolutionState
from app.services.unit_conversion import normalize_value, units_share_dimension

ASSAY_UNIT_INCOMPATIBLE_CODE = "assay_unit_incompatible"

MICRO_SIGN = "µ"
GREEK_SMALL_LETTER_MU = "μ"


class AssayUnitIncompatibleError(ValueError):
    """One assay row names a unit outside its analyte's dimension."""

    code = ASSAY_UNIT_INCOMPATIBLE_CODE

    def __init__(
        self,
        *,
        analyte: str,
        unit_symbol: str,
        canonical_symbol: str,
        row: int | None = None,
    ) -> None:
        self.context: dict[str, Any] = {
            "analyte": analyte,
            "unit": unit_symbol,
            "canonical_unit": canonical_symbol,
        }
        if row is not None:
            self.context["row"] = row
        prefix = f"Row {row}: " if row is not None else ""
        super().__init__(
            f"{prefix}unit {unit_symbol!r} is not convertible to the canonical unit "
            f"{canonical_symbol!r} of analyte {analyte!r}"
        )


def symbol_lookup_key(symbol: str) -> str:
    """Return the catalog lookup key for a supplied unit symbol.

    Surrounding whitespace is dropped and the micro sign (U+00B5) is folded onto the
    Greek small letter mu (U+03BC). Nothing else is normalized: matching is
    case-sensitive, so ``mS`` and ``ms`` name different units.
    """
    return symbol.strip().replace(MICRO_SIGN, GREEK_SMALL_LETTER_MU)


@dataclass(frozen=True)
class UnitResolution:
    """One symbol's resolution outcome, the unit it named, and the text as supplied."""

    state: UnitResolutionState
    unit: Unit | None
    supplied_symbol: str | None

    @property
    def is_resolved(self) -> bool:
        """Whether a supplied symbol matched a catalog unit."""
        return self.state is UnitResolutionState.RESOLVED


class UnitResolver:
    """Resolve supplied unit symbols against the unit catalog and its alias table."""

    def __init__(
        self,
        units: Iterable[Unit],
        aliases: Iterable[tuple[str, Unit]] = (),
    ) -> None:
        self._by_key: dict[str, Unit] = {}
        self._by_id: dict[Any, Unit] = {}
        for unit in units:
            self._by_key[symbol_lookup_key(unit.symbol)] = unit
            self._by_id[unit.id] = unit
        # A catalog symbol outranks an alias: an alias may not shadow a real unit.
        for alias, unit in aliases:
            self._by_key.setdefault(symbol_lookup_key(alias), unit)

    def resolve(self, symbol: str | None) -> UnitResolution:
        """Classify one supplied symbol as absent, resolved, or explicitly unresolved."""
        if symbol is None or not symbol.strip():
            return UnitResolution(UnitResolutionState.ABSENT, None, symbol)
        unit = self._by_key.get(symbol_lookup_key(symbol))
        if unit is None:
            return UnitResolution(UnitResolutionState.EXPLICIT_UNRESOLVED, None, symbol)
        return UnitResolution(UnitResolutionState.RESOLVED, unit, symbol)

    def by_id(self, unit_id: UUID | None) -> Unit | None:
        """Return a catalog unit by identity, for units already bound to a row."""
        return None if unit_id is None else self._by_id.get(unit_id)


def load_unit_resolver(db: Session) -> UnitResolver:
    """Build a resolver over the whole unit catalog and its controlled aliases."""
    units = db.query(Unit).all()
    by_id = {unit.id: unit for unit in units}
    aliases = [
        (alias.alias, by_id[alias.unit_id])
        for alias in db.query(UnitAlias).all()
        if alias.unit_id in by_id
    ]
    return UnitResolver(units, aliases)


def refuse_incompatible_assay_units(
    rows: Sequence[Any],
    *,
    metrics_by_code: dict[str, MeasurementType],
    resolver: UnitResolver,
) -> None:
    """Refuse every parsed assay row whose unit cannot become a canonical value.

    Runs before any sample or result is written, so a wrong-dimension unit anywhere in
    the file leaves the run untouched.

    Raises:
        AssayUnitIncompatibleError: a row's known unit shares no base-unit root with its
            analyte's canonical unit.
    """
    for row in rows:
        metric = metrics_by_code.get(row.analyte)
        if metric is None:
            continue
        unit = resolver.resolve(row.unit).unit
        canonical_unit = resolver.by_id(metric.default_unit_id)
        if unit is None or canonical_unit is None:
            continue
        if not units_share_dimension(unit, canonical_unit):
            raise AssayUnitIncompatibleError(
                analyte=metric.code,
                unit_symbol=unit.symbol,
                canonical_symbol=canonical_unit.symbol,
                row=row.row_number,
            )


def assay_canonical_value(
    metric: MeasurementType,
    canonical_unit: Unit | None,
    unit: Unit | None,
    value: float | None,
) -> float | None:
    """Return one assay value in the analyte's canonical unit.

    A metric with no default unit has no canonical unit, so it accepts any unit and
    normalizes nothing.

    Raises:
        AssayUnitIncompatibleError: the supplied unit shares no base-unit root with the
            analyte's canonical unit, so no conversion is defined.
    """
    if canonical_unit is None or unit is None or value is None:
        return None
    if not units_share_dimension(unit, canonical_unit):
        raise AssayUnitIncompatibleError(
            analyte=metric.code,
            unit_symbol=unit.symbol,
            canonical_symbol=canonical_unit.symbol,
        )
    return normalize_value(value, unit, canonical_unit)
