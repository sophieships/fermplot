"""The one service that turns a supplied unit symbol into a catalog unit.

Ingestion and API writes use it for reported unit text
(docs/contracts/metric-identity.md, "Unit resolution").
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.gas_references import ADMITTED_MOLAR_FLOW_SYMBOLS, GAS_REFERENCES, MOLAR_FLOW_ROOT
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
_GAS_REFERENCES_BY_SYMBOL = {reference.symbol: reference for reference in GAS_REFERENCES}


class AssayUnitIncompatibleError(ValueError):
    """An assay row cannot use its reported or canonical unit."""

    code = ASSAY_UNIT_INCOMPATIBLE_CODE

    def __init__(
        self,
        *,
        analyte: str,
        unit_symbol: str,
        canonical_symbol: str | None,
        row: int | None = None,
        rejected_symbol: str | None = None,
    ) -> None:
        self.context: dict[str, Any] = {
            "analyte": analyte,
            "unit": unit_symbol,
            "canonical_unit": canonical_symbol,
        }
        if row is not None:
            self.context["row"] = row
        prefix = f"Row {row}: " if row is not None else ""
        if rejected_symbol is not None:
            self.context["rejected_unit"] = rejected_symbol
            super().__init__(
                f"{prefix}the unit catalog rejects {rejected_symbol!r} for analyte {analyte!r}"
            )
            return
        super().__init__(
            f"{prefix}unit {unit_symbol!r} is not convertible to the canonical unit "
            f"{canonical_symbol!r} of analyte {analyte!r}"
        )


class RejectedCanonicalUnitError(ValueError):
    """A metric's configured canonical unit fails the catalog binding checks."""

    def __init__(self, metric_code: str, symbol: str) -> None:
        self.symbol = symbol
        super().__init__(
            f"Metric {metric_code!r} references canonical unit {symbol!r}, "
            "which is not admissible for binding"
        )


def symbol_lookup_key(symbol: str) -> str:
    """Return the catalog lookup key for a supplied unit symbol.

    Surrounding whitespace is dropped and the micro sign (U+00B5) is folded onto the
    Greek small letter mu (U+03BC). Nothing else is normalized: matching is
    case-sensitive, so ``mS`` and ``ms`` name different units.
    """
    return symbol.strip().replace(MICRO_SIGN, GREEK_SMALL_LETTER_MU)


def _gas_registry_ids(units: Iterable[Unit]) -> set[UUID]:
    children: dict[UUID, list[UUID]] = defaultdict(list)
    pending: list[UUID] = []
    reserved: set[UUID] = set()
    for unit in units:
        base_id = getattr(unit, "base_unit_id", None)
        if base_id is not None:
            children[base_id].append(unit.id)
        key = symbol_lookup_key(unit.symbol)
        if key == MOLAR_FLOW_ROOT:
            pending.append(unit.id)
        if key in ADMITTED_MOLAR_FLOW_SYMBOLS:
            reserved.add(unit.id)

    descendants: set[UUID] = set()
    while pending:
        unit_id = pending.pop()
        if unit_id not in descendants:
            descendants.add(unit_id)
            pending.extend(children[unit_id])
    return descendants | reserved


def _matches_gas_registry(unit: Unit) -> bool:
    root = unit.base_unit if unit.base_unit_id is not None else unit
    if (
        root is None
        or root.symbol != MOLAR_FLOW_ROOT
        or root.base_unit_id is not None
        or root.base_unit is not None
        or root.conversion_factor_ratio not in (None, 1)
        or root.conversion_offset_ratio not in (None, 0)
    ):
        return False
    if unit is root:
        return True
    reference = _GAS_REFERENCES_BY_SYMBOL.get(unit.symbol)
    return (
        reference is not None
        and unit.base_unit_id == root.id
        and unit.conversion_factor_ratio == reference.factor
        and unit.conversion_offset_ratio in (None, 0)
    )


@dataclass(frozen=True)
class UnitResolution:
    """One symbol's resolution outcome, the unit it named, and the text as supplied."""

    state: UnitResolutionState
    unit: Unit | None
    supplied_symbol: str | None
    catalog_rejected: bool = False


class UnitResolver:
    """Resolve supplied unit symbols against the unit catalog and its alias table."""

    def __init__(
        self,
        units: Iterable[Unit],
        aliases: Iterable[tuple[str, Unit]] = (),
    ) -> None:
        catalog = sorted(units, key=lambda entry: entry.symbol)
        self._gas_ids = _gas_registry_ids(catalog)
        self._by_key: dict[str, Unit] = {}
        self._by_id: dict[UUID, Unit] = {}
        self._unbound_ids: set[UUID] = set()
        catalog_keys: set[str] = set()
        for unit in catalog:
            key = symbol_lookup_key(unit.symbol)
            catalog_keys.add(key)
            self._by_id[unit.id] = unit
            if self.is_gas_unit(unit.id) and not _matches_gas_registry(unit):
                self._unbound_ids.add(unit.id)
            else:
                self._claim_key(key, unit)
        # A catalog symbol outranks an alias: an alias may not shadow a real unit.
        for alias, unit in sorted(aliases, key=lambda entry: entry[0]):
            if self.is_gas_unit(unit.id):
                logger.error(
                    "Unit catalog defect: ignoring alias %r for gas unit %r", alias, unit.symbol
                )
                continue
            key = symbol_lookup_key(alias)
            if key not in catalog_keys and key not in self._by_key:
                self._claim_key(key, unit)
        self._rejected_keys = catalog_keys.difference(self._by_key)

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
        key = symbol_lookup_key(symbol)
        unit = self._by_key.get(key)
        if unit is None:
            return UnitResolution(
                UnitResolutionState.EXPLICIT_UNRESOLVED,
                None,
                symbol,
                catalog_rejected=key in self._rejected_keys,
            )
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
        """Return the catalog unit named by a stored identity."""
        return None if unit_id is None else self._by_id.get(unit_id)

    def binding_by_id(self, unit_id: UUID | None) -> Unit | None:
        """Return the catalog unit if its identity is admissible for a binding."""
        return None if unit_id in self._unbound_ids else self.by_id(unit_id)

    def is_gas_unit(self, unit_id: UUID | None) -> bool:
        """Return whether the registry governs this catalog unit."""
        return unit_id is not None and unit_id in self._gas_ids

    def canonical_unit(self, metric: MeasurementType) -> Unit | None:
        """Return a bindable canonical unit, or None when the metric has no default.

        Raises:
            ValueError: the configured default is missing from the catalog.
            RejectedCanonicalUnitError: the configured default fails its binding checks.
        """
        if metric.default_unit_id is None:
            return None
        unit = self.binding_by_id(metric.default_unit_id)
        if unit is None:
            rejected = self.by_id(metric.default_unit_id)
            if rejected is not None:
                raise RejectedCanonicalUnitError(metric.code, rejected.symbol)
            raise ValueError(
                f"Metric '{metric.code}' references default_unit_id "
                f"{metric.default_unit_id}, which is missing from the unit catalog"
            )
        return unit

    def accepted_symbols(self, metric: MeasurementType) -> list[str]:
        """Return the catalog symbols an assay of this analyte can be entered in, sorted.

        With a canonical unit these are the bindable units that share its dimension.
        Without one, all bindable catalog symbols are accepted.

        Raises:
            ValueError: the metric's canonical unit is invalid or missing, or a unit chain
                is cyclic.
        """
        canonical = self.canonical_unit(metric)
        return sorted(
            unit.symbol
            for unit in self._by_id.values()
            if unit.id not in self._unbound_ids
            and (canonical is None or units_share_dimension(unit, canonical))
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

    Runs before any sample or result is written.

    Raises:
        AssayUnitIncompatibleError: a row's reported or canonical unit fails binding
            checks, or the units have different roots.
        ValueError: a configured canonical unit is missing from the catalog.
    """
    for row in rows:
        metric = metrics_by_code.get(row.analyte)
        if metric is None:
            continue
        resolution = resolver.resolve(row.unit)
        try:
            canonical_unit = resolver.canonical_unit(metric)
        except RejectedCanonicalUnitError as exc:
            raise AssayUnitIncompatibleError(
                analyte=metric.code,
                unit_symbol=row.unit,
                canonical_symbol=exc.symbol,
                row=row.row_number,
                rejected_symbol=exc.symbol,
            ) from exc
        unit = resolution.unit
        if resolution.catalog_rejected:
            raise AssayUnitIncompatibleError(
                analyte=metric.code,
                unit_symbol=row.unit,
                canonical_symbol=canonical_unit.symbol if canonical_unit is not None else None,
                row=row.row_number,
                rejected_symbol=row.unit,
            )
        if (
            unit is not None
            and canonical_unit is not None
            and not units_share_dimension(unit, canonical_unit)
        ):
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
