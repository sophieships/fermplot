"""The one service that turns a supplied unit symbol into a catalog unit.

Every write path that carries a unit resolves through it: time-series column mapping,
operator mapping edits, curation remaps, assay CSV ingestion, and the manual
assay-result API (docs/contracts/metric-identity.md, "Unit resolution amendment
(2026-08-30)" and "Unit resolution delivery amendment (2026-09-04)").
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.record_producers import unit_may_be_cut
from app.models.domain import MeasurementType, Unit, UnitAlias, UnitResolutionState
from app.services.unit_conversion import normalize_value, units_share_dimension

logger = logging.getLogger(__name__)

ASSAY_UNIT_INCOMPATIBLE_CODE = "assay_unit_incompatible"
UNIT_INCOMPATIBLE_CODE = "unit_incompatible"
UNIT_VALUE_NOT_FINITE_CODE = "unit_value_not_finite"

# The two states a normalized row can hold that keep it out of the curated measurements,
# each with the reason the reader is told. Curation and the reader-facing notice read one
# definition, so a state can never be uncurated and silent.
UNIT_NOTICE_REASONS: dict[str, str] = {
    UnitResolutionState.EXPLICIT_UNRESOLVED.value: "unresolved",
    UnitResolutionState.INCOMPATIBLE.value: "incompatible",
}
UNCURATABLE_UNIT_STATES = tuple(UNIT_NOTICE_REASONS)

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
    """One symbol's resolution outcome, the unit it named, and the text as supplied.

    Raises:
        ValueError: the state and the unit disagree, or the state is one of the
            ingestion policy's, which resolution never produces.
    """

    state: UnitResolutionState
    unit: Unit | None
    supplied_symbol: str | None

    _POLICY_STATES = (UnitResolutionState.ABSENT_DEFAULT, UnitResolutionState.INCOMPATIBLE)

    def __post_init__(self) -> None:
        """Refuse a state and unit that contradict each other."""
        if self.state in self._POLICY_STATES:
            raise ValueError(f"{self.state} is an ingestion policy state, not a resolution")
        if (self.state is UnitResolutionState.RESOLVED) != (self.unit is not None):
            raise ValueError("a unit is carried by exactly the RESOLVED state")


class UnitResolver:
    """Resolve supplied unit symbols against the unit catalog and its alias table."""

    def __init__(
        self,
        units: Iterable[Unit],
        aliases: Iterable[tuple[str, Unit]] = (),
    ) -> None:
        self._by_key: dict[str, Unit] = {}
        self._by_id: dict[UUID, Unit] = {}
        for unit in sorted(units, key=lambda entry: entry.symbol):
            self._claim_key(symbol_lookup_key(unit.symbol), unit)
            self._by_id[unit.id] = unit
        # A catalog symbol outranks an alias: an alias may not shadow a real unit.
        for alias, unit in sorted(aliases, key=lambda entry: entry[0]):
            key = symbol_lookup_key(alias)
            if key not in self._by_key:
                self._claim_key(key, unit)

    def _claim_key(self, key: str, unit: Unit) -> None:
        """Bind one lookup key to one unit, refusing to let a second silently win.

        `Unit.symbol` and `UnitAlias.alias` are unique on their raw text, so two spellings
        that differ only by the micro sign both satisfy the database and collide here. The
        symbol order is deterministic so the winner does not depend on the query plan.
        """
        existing = self._by_key.setdefault(key, unit)
        if existing is not unit:
            logger.error(
                "Unit catalog defect: %r and %r share the lookup key %r; %r wins",
                existing.symbol,
                unit.symbol,
                key,
                existing.symbol,
            )

    def resolve(self, symbol: str | None) -> UnitResolution:
        """Classify one supplied symbol as absent, resolved, or explicitly unresolved."""
        if symbol is None or not symbol.strip():
            return UnitResolution(UnitResolutionState.ABSENT, None, symbol)
        unit = self._by_key.get(symbol_lookup_key(symbol))
        if unit is None:
            return UnitResolution(UnitResolutionState.EXPLICIT_UNRESOLVED, None, symbol)
        return UnitResolution(UnitResolutionState.RESOLVED, unit, symbol)

    def resolve_stated(self, unit_raw: str | None) -> UnitResolution:
        """Classify the unit a source file states, as a reader keeps it in ``unit_raw``.

        A reader cuts the unit at ``UNIT_RAW_LIMIT`` characters, and the cut can change it:
        ``C``, 49 spaces and ``K`` becomes ``C`` and spaces. So text that long is explicitly
        unresolved, never resolved and never absent.
        """
        if unit_may_be_cut(unit_raw):
            return UnitResolution(UnitResolutionState.EXPLICIT_UNRESOLVED, None, unit_raw)
        return self.resolve(unit_raw)

    def by_id(self, unit_id: UUID | None) -> Unit | None:
        """Return a catalog unit by identity."""
        return None if unit_id is None else self._by_id.get(unit_id)

    def canonical_unit(self, metric: MeasurementType) -> Unit | None:
        """Return an analyte's canonical unit, or None when it defines none.

        Raises:
            ValueError: the metric names a ``default_unit_id`` the catalog no longer
                holds, which would otherwise read as "this analyte has no canonical unit".
        """
        if metric.default_unit_id is None:
            return None
        unit = self._by_id.get(metric.default_unit_id)
        if unit is None:
            raise ValueError(
                f"Metric '{metric.code}' references default_unit_id "
                f"{metric.default_unit_id}, which is missing from the unit catalog"
            )
        return unit

    def accepted_symbols(self, metric: MeasurementType) -> list[str]:
        """Return the catalog symbols an assay of this analyte can be entered in, sorted.

        With a canonical unit these are the units that share its dimension; without one
        every catalog unit is accepted. Aliases are left out: they are alternative
        spellings of the symbols listed.

        Raises:
            ValueError: the metric's canonical unit is missing from the catalog, or a unit
                chain is cyclic.
        """
        canonical = self.canonical_unit(metric)
        return sorted(
            unit.symbol
            for unit in self._by_id.values()
            if canonical is None or units_share_dimension(unit, canonical)
        )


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
        canonical_unit = resolver.canonical_unit(metric)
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
    """Return one assay value in the analyte's canonical unit, or None when there is none.

    There is none when the analyte defines no canonical unit, when no unit was supplied,
    or when the value is not numeric.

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
