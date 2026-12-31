"""The one service that turns a supplied unit symbol into a catalog unit.

Ingestion and API writes use it for reported unit text
(docs/contracts/metric-identity.md, "Unit resolution").
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.gas_references import ADMITTED_MOLAR_FLOW_SYMBOLS, GAS_REFERENCES, MOLAR_FLOW_ROOT
from app.core.record_producers import TRAILING_HEADER_UNIT, unit_may_be_cut
from app.models.domain import MeasurementType, Unit, UnitAlias, UnitResolutionState
from app.services.species_conversion import (
    Formulas,
    RootPair,
    SpeciesBasis,
    SpeciesBasisMissing,
    paired_root,
    root_pair,
    species_basis,
)
from app.services.unit_conversion import (
    conversion_root,
    normalize_value,
    units_share_dimension,
)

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

# Header-only spellings never override a catalogue entry or repair a rejected alias.
_HEADER_ALIASES = {
    "mPa.s": "cP",
    "mPa·s": "cP",
    "N.m": "N·m",
    "N m": "N·m",
    "h⁻¹": "1/h",
    "h^-1": "1/h",
    "g/l": "g/L",
    "mg/l": "mg/L",
    "mg/dl": "mg/dL",
    "µg/mL": "mg/L",
    "μg/mL": "mg/L",
    "microns": "um",
    "ml": "mL",
    "cells/ml": "cells/mL",
    "Zellen/ml": "cells/mL",
    "Zellen/mL": "cells/mL",
    "10^6/mL": "10^6 cells/mL",
    "x10^6 cells/mL": "10^6 cells/mL",
    "1e6 cells/mL": "10^6 cells/mL",
    "e6/mL": "10^6 cells/mL",
    "1/min": "RPM",
    "U/min": "RPM",
    "tr/min": "RPM",
    "mmol/L/h": "mmol/L*hr",
    "mmol/(L·h)": "mmol/L*hr",
    "mOsmol/kg": "mOsm/kg",
    "Vol%": "%",
    "vol%": "%",
    "Vol.-%": "%",
    "vol.-%": "%",
    "% sat": "%",
    "%sat": "%",
    "% a.s.": "%",
    "% air sat": "%",
    "% air sat.": "%",
    "% air saturation": "%",
}

MICRO_SIGN = "µ"
GREEK_SMALL_LETTER_MU = "μ"
_GAS_REFERENCES_BY_SYMBOL = {reference.symbol: reference for reference in GAS_REFERENCES}


class AssayUnitIncompatibleError(ValueError):
    """An assay row cannot use its reported or canonical unit.

    A unit that converts only through a species names, in ``reason``, why the analyte has
    none to convert through, and in ``species`` the species that lacks what is needed.
    """

    code = ASSAY_UNIT_INCOMPATIBLE_CODE

    def __init__(
        self,
        *,
        analyte: str,
        unit_symbol: str,
        canonical_symbol: str | None,
        row: int | None = None,
        rejected_symbol: str | None = None,
        missing: SpeciesBasisMissing | None = None,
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
        cause = ""
        if missing is not None:
            self.context |= {"reason": missing.reason, "species": missing.species}
            cause = f": {missing.reason}" + (
                f" for species {missing.species!r}" if missing.species is not None else ""
            )
        target = f"analyte {analyte!r}"
        if canonical_symbol is not None:
            target = f"the canonical unit {canonical_symbol!r} of {target}"
        super().__init__(f"{prefix}unit {unit_symbol!r} is not convertible to {target}{cause}")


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
        result = self.resolve(unit_raw)
        if result.unit is None and not result.catalog_rejected and unit_raw in _HEADER_ALIASES:
            if (unit := self.resolve(_HEADER_ALIASES[unit_raw]).unit) is not None:
                return UnitResolution(UnitResolutionState.RESOLVED, unit, unit_raw)
        return result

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

    def accepted_symbols(self, metric: MeasurementType, formulas: Formulas) -> list[str]:
        """Return the catalog symbols an assay of this analyte can be entered in, sorted.

        With a canonical unit these are the bindable units that share its dimension and
        any paired-root units that can convert through its species. Without one, all
        bindable catalog symbols are accepted.

        Raises:
            ValueError: the metric's canonical unit is invalid or missing, or a unit chain
                is cyclic.
        """
        canonical = self.canonical_unit(metric)
        paired = None if canonical is None else paired_root(conversion_root(canonical).symbol)
        if paired is not None:
            try:
                species_basis(metric.species, metric.reported_as, formulas)
            except SpeciesBasisMissing:
                paired = None
        return sorted(
            unit.symbol
            for unit in self._by_id.values()
            if unit.id not in self._unbound_ids
            and (
                canonical is None
                or units_share_dimension(unit, canonical)
                or (paired is not None and conversion_root(unit).symbol == paired)
            )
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
    formulas: Formulas,
) -> None:
    """Refuse a parsed assay row with an incompatible unit or ammonium mass basis.

    Runs before any sample or result is written.

    Raises:
        AssayUnitIncompatibleError: a unit fails binding checks, cannot convert to the
            analyte's canonical unit, or reports ammonium mass for a different basis.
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
        if resolution.catalog_rejected:
            raise AssayUnitIncompatibleError(
                analyte=metric.code,
                unit_symbol=row.unit,
                canonical_symbol=canonical_unit.symbol if canonical_unit is not None else None,
                row=row.row_number,
                rejected_symbol=row.unit,
            )
        unit = resolution.unit
        if (
            unit is not None
            and metric.code == "ammonia_conc"
            and (metric.reported_as or metric.species) != "ammonium"
            and conversion_root(unit).symbol == "g/L"
            and TRAILING_HEADER_UNIT.sub("", row.source_field).strip().casefold() == "nh4+"
        ):
            raise AssayUnitIncompatibleError(
                analyte=metric.code,
                unit_symbol=unit.symbol,
                canonical_symbol=None if canonical_unit is None else canonical_unit.symbol,
                row=row.row_number,
                missing=SpeciesBasisMissing("ammonium_mass_basis", "ammonium"),
            )
        assay_species_basis(metric, canonical_unit, unit, formulas, row=row.row_number)


def _pair(unit: Unit, canonical_unit: Unit) -> RootPair | None:
    return root_pair(conversion_root(unit).symbol, conversion_root(canonical_unit).symbol)


def assay_species_basis(
    metric: MeasurementType,
    canonical_unit: Unit | None,
    unit: Unit | None,
    formulas: Formulas,
    *,
    row: int | None = None,
) -> SpeciesBasis | None:
    """Return the species an assay unit converts through, None when it needs no species.

    It needs none when either unit is missing or the unit shares the canonical unit's
    root. Otherwise the two roots must pair, as ``mM`` and ``g/L`` do, and the analyte's
    species must have a formula.

    Raises:
        AssayUnitIncompatibleError: the roots do not pair, or the analyte has no species
            to convert through; the latter names the reason and the species.
    """
    if canonical_unit is None or unit is None or units_share_dimension(unit, canonical_unit):
        return None
    refusal = partial(
        AssayUnitIncompatibleError,
        analyte=metric.code,
        unit_symbol=unit.symbol,
        canonical_symbol=canonical_unit.symbol,
        row=row,
    )
    if _pair(unit, canonical_unit) is None:
        raise refusal()
    try:
        return species_basis(metric.species, metric.reported_as, formulas)
    except SpeciesBasisMissing as missing:
        raise refusal(missing=missing) from missing


def assay_canonical_value(
    metric: MeasurementType,
    canonical_unit: Unit | None,
    unit: Unit | None,
    value: float | None,
    basis: SpeciesBasis | None = None,
) -> float | None:
    """Return one assay value in the analyte's canonical unit, or None when there is none.

    There is none when the analyte defines no canonical unit, when no unit was supplied,
    or when the value is not numeric. A unit of the paired root converts through the
    molar mass of ``basis``, the species ``assay_species_basis`` returned.

    Raises:
        AssayUnitIncompatibleError: the supplied unit shares no base-unit root with the
            analyte's canonical unit, and no basis converts between their roots.
        ConversionOverflowError: the value in the canonical unit is too large for a float.
    """
    if canonical_unit is None or unit is None or value is None:
        return None
    if units_share_dimension(unit, canonical_unit):
        return normalize_value(value, unit, canonical_unit)
    pair = _pair(unit, canonical_unit)
    if pair is None or basis is None:
        raise AssayUnitIncompatibleError(
            analyte=metric.code,
            unit_symbol=unit.symbol,
            canonical_symbol=canonical_unit.symbol,
        )
    grams_per_molar_unit = pair.grams_per_molar_unit(basis.molar_mass)
    return normalize_value(
        value,
        unit,
        canonical_unit,
        root_factor=grams_per_molar_unit if pair.to_mass else 1 / grams_per_molar_unit,
    )
