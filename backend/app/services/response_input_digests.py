"""Content digests for consumed catalogue rows and response approvals."""

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, TypedDict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT_FINITE_STR, canonical_digest
from app.core.feed_rates import FEED_RATES
from app.core.quantity_kinds import (
    PAIRED_TITER_PARTNER_UNITS,
    PAIRED_TITER_SOURCE_UNITS,
    TITER_MASS_CONCENTRATION_UNIT,
)
from app.models.domain import (
    MeasurementType,
    ScientificRateUnit,
    Species,
    SpeciesPart,
    Unit,
    UnitAlias,
)
from app.schemas.catalogue_readiness import PilotCataloguePlan, PilotMetricApproval, RateUnitPin
from app.schemas.retained_balance_results import balance_catalog_symbol, balance_output_identity
from app.schemas.run_solutions import SpeciesLineDeclaration
from app.schemas.scientific_specs import BalanceMethod, ScientificSpecV1
from app.services.scientific_catalog import read_catalog_epoch
from app.services.scientific_rate_units import matching_rate_approval
from app.services.unit_resolution import symbol_lookup_key

if TYPE_CHECKING:
    from app.services.balance.run_facts import RunFacts

type CatalogueRow = MeasurementType | ScientificRateUnit | Species | SpeciesPart | Unit | UnitAlias


class CatalogueDependencies(TypedDict):
    """The aggregate digest and the row hashes that identify changes to it."""

    digest: str
    rows: dict[str, dict[str, str]]


@dataclass(frozen=True)
class ResponseInputDigests:
    """Content identities stored with a result, or computed from current inputs."""

    catalogue: str | None
    approval: str | None


def _row_content(row: CatalogueRow) -> dict[str, object]:
    values = {column.name: getattr(row, column.name) for column in row.__table__.columns}
    return {
        name: value.astimezone(UTC) if isinstance(value, datetime) else value
        for name, value in values.items()
    }


def _row_key(row: CatalogueRow) -> tuple[str, ...]:
    return tuple(str(getattr(row, key.name)) for key in row.__table__.primary_key)


def _ordered_rows(rows: Iterable[CatalogueRow]) -> list[dict[str, object]]:
    return [_row_content(row) for row in sorted(rows, key=_row_key)]


class ResponseCatalogue:
    """The catalogue inputs available to a publication or one freshness read."""

    def __init__(self, db: Session, units: Iterable[Unit], aliases: Iterable[UnitAlias]) -> None:
        self.db = db
        self.units = {unit.id: unit for unit in units}
        self.aliases = tuple(aliases)
        self.children: dict[UUID, list[UUID]] = defaultdict(list)
        for unit in self.units.values():
            if unit.base_unit_id is not None:
                self.children[unit.base_unit_id].append(unit.id)

    @classmethod
    def load(cls, db: Session) -> "ResponseCatalogue":
        """Read current unit definitions and alias claims in the caller's snapshot."""
        return cls(
            db,
            db.scalars(select(Unit).execution_options(populate_existing=True)),
            db.scalars(select(UnitAlias).execution_options(populate_existing=True)),
        )

    def _walk_units(self, seeds: Iterable[UUID | None], *, tree: bool) -> set[UUID]:
        pending = [unit_id for unit_id in seeds if unit_id is not None]
        found: set[UUID] = set()
        while pending:
            unit_id = pending.pop()
            unit = self.units.get(unit_id)
            if unit is None or unit_id in found:
                continue
            found.add(unit_id)
            if unit.base_unit_id is not None:
                pending.append(unit.base_unit_id)
            if tree:
                pending.extend(self.children.get(unit_id, ()))
        return found

    def _species_rows(
        self, metrics: Sequence[MeasurementType], extra: Iterable[str]
    ) -> tuple[list[Species], list[SpeciesPart]]:
        pending = set(extra) | {
            code
            for metric in metrics
            for code in (metric.species, metric.reported_as)
            if code is not None
        }
        codes: set[str] = set()
        parts: list[SpeciesPart] = []
        while pending:
            codes.update(pending)
            matched = self.db.scalars(
                select(SpeciesPart)
                .where(SpeciesPart.species_code.in_(pending))
                .execution_options(populate_existing=True)
            ).all()
            parts.extend(matched)
            pending = {part.gives_species for part in matched} - codes
        species = (
            self.db.scalars(
                select(Species)
                .where(Species.code.in_(codes))
                .execution_options(populate_existing=True)
            ).all()
            if codes
            else ()
        )
        return list(species), parts

    def digest(self, spec: ScientificSpecV1, approval: PilotMetricApproval) -> str:
        """Hash the result's metric, conversion trees, lookup claims, species and rate row."""
        if spec.formula or spec.input.titer_basis in {"cell_content", "mass_fraction"}:
            return canonical_digest(read_catalog_epoch(self.db), ASCII_COMPACT_FINITE_STR)
        metric = self.db.get(MeasurementType, spec.input.metric_id, populate_existing=True)
        output = spec.output.unit_id
        rate = (
            self.db.get(ScientificRateUnit, output, populate_existing=True)
            if output is not None and spec.calculation.method == "rate:v1"
            else None
        )
        return self._digest_rows(
            metric,
            (
                approval.canonical_unit_id,
                *approval.source_unit_ids,
                output,
                rate.numerator_unit_id if rate is not None else None,
            ),
            [rate] if rate is not None else [],
        )

    def metric_scope(self, metric_id: UUID, unit_ids: Iterable[UUID]) -> str | None:
        """Hash a plotted metric, its default and consumed unit trees, and its species."""
        metric = self.db.get(MeasurementType, metric_id, populate_existing=True)
        if metric is None:
            return None
        return self._digest_rows(metric, (metric.default_unit_id, *unit_ids))

    def balance_digest(
        self,
        metric_ids: set[UUID],
        approvals: Mapping[str, PilotMetricApproval],
        facts: "RunFacts",
        species: set[str],
        method: BalanceMethod,
    ) -> str:
        """Hash the balance's metrics, conversions, recipe ingredients and closure species."""
        metrics = self.db.scalars(
            select(MeasurementType)
            .where(MeasurementType.id.in_(metric_ids))
            .execution_options(populate_existing=True)
        ).all()
        output_symbol, _ = balance_output_identity(method)
        symbols = {balance_catalog_symbol(output_symbol)}
        if method in ("specific_rate:v1", "mean_specific_rate:v1"):
            symbols.update(("pg/cell/day", "pmol/cell/day"))
        species = set(species)
        if facts.solutions:
            symbols.update(("g", "L"))
        for solution in facts.solutions:
            symbols.update(item.unit for item in solution.declared_additions)
            for line in solution.declaration.lines:
                symbols.add(line.unit)
                if isinstance(line, SpeciesLineDeclaration):
                    species.add(line.species)
            rate = FEED_RATES.get(solution.channel_kind or "")
            if rate is not None:
                symbols.add(rate.unit)
        scope = self._scope_rows(
            metrics,
            (
                *(metric.default_unit_id for metric in metrics),
                *(entry.canonical_unit_id for entry in approvals.values()),
                *(unit for entry in approvals.values() for unit in entry.source_unit_ids),
            ),
            (),
            species_codes=species,
            lookup_keys={symbol_lookup_key(symbol) for symbol in symbols},
        )
        return self._digest_scope(scope)

    def _digest_rows(
        self,
        metric: MeasurementType | None,
        seeds: Iterable[UUID | None],
        rates: Iterable[ScientificRateUnit] = (),
    ) -> str:
        return self._digest_scope(
            self._scope_rows([metric] if metric is not None else [], seeds, rates)
        )

    @staticmethod
    def _digest_scope(scope: dict[str, Iterable[CatalogueRow]]) -> str:
        return canonical_digest(
            {table: _ordered_rows(rows) for table, rows in scope.items()},
            ASCII_COMPACT_FINITE_STR,
        )

    def plan_dependencies(self, plan: PilotCataloguePlan) -> CatalogueDependencies:
        """Hash the union of the catalogue rows covered by every reviewed approval."""
        metrics = self.db.scalars(
            select(MeasurementType)
            .where(MeasurementType.id.in_([approval.metric_id for approval in plan.metrics]))
            .execution_options(populate_existing=True)
        ).all()
        paired_symbols = {
            symbol
            for metric in metrics
            if (kind := metric.quantity_kind) is not None and kind in PAIRED_TITER_SOURCE_UNITS
            for symbol in (
                TITER_MASS_CONCENTRATION_UNIT,
                PAIRED_TITER_SOURCE_UNITS[kind],
                PAIRED_TITER_PARTNER_UNITS[kind],
            )
        }
        output_ids = [pin.output_unit_id for pin in plan.rate_units or ()]
        rates = (
            self.db.scalars(
                select(ScientificRateUnit)
                .where(ScientificRateUnit.output_unit_id.in_(output_ids))
                .execution_options(populate_existing=True)
            ).all()
            if output_ids
            else ()
        )
        seeds = (
            *(approval.canonical_unit_id for approval in plan.metrics),
            *(unit_id for approval in plan.metrics for unit_id in approval.source_unit_ids),
            *(unit.id for unit in self.units.values() if unit.symbol in paired_symbols),
            *output_ids,
            *(rate.numerator_unit_id for rate in rates),
        )
        hashes = {
            table: {
                ":".join(_row_key(row)): canonical_digest(
                    _row_content(row), ASCII_COMPACT_FINITE_STR
                )
                for row in rows
            }
            for table, rows in self._scope_rows(metrics, seeds, rates).items()
        }
        return {"digest": canonical_digest(hashes, ASCII_COMPACT_FINITE_STR), "rows": hashes}

    def _scope_rows(
        self,
        metrics: Sequence[MeasurementType],
        seeds: Iterable[UUID | None],
        rates: Iterable[ScientificRateUnit],
        *,
        species_codes: Iterable[str] = (),
        lookup_keys: Collection[str] = (),
    ) -> dict[str, Iterable[CatalogueRow]]:
        if lookup_keys:
            seeds = (
                *seeds,
                *(
                    unit.id
                    for unit in self.units.values()
                    if symbol_lookup_key(unit.symbol) in lookup_keys
                ),
                *(
                    alias.unit_id
                    for alias in self.aliases
                    if symbol_lookup_key(alias.alias) in lookup_keys
                ),
            )
        tree = self._walk_units(seeds, tree=True)
        keys = set(lookup_keys) | {
            symbol_lookup_key(self.units[unit_id].symbol) for unit_id in tree
        }
        keys.update(
            symbol_lookup_key(alias.alias) for alias in self.aliases if alias.unit_id in tree
        )
        aliases = [alias for alias in self.aliases if symbol_lookup_key(alias.alias) in keys]
        claimants = {
            unit.id for unit in self.units.values() if symbol_lookup_key(unit.symbol) in keys
        }
        claimants.update(alias.unit_id for alias in aliases)
        unit_ids = tree | self._walk_units(claimants - tree, tree=False)
        species, parts = self._species_rows(metrics, species_codes)
        return {
            "measurement_types": metrics,
            "units": (self.units[unit_id] for unit_id in unit_ids),
            "unit_aliases": aliases,
            "species": species,
            "species_parts": parts,
            "scientific_rate_units": rates,
        }


def _approval_content(approval: PilotMetricApproval) -> dict[str, object]:
    content = approval.model_dump(mode="json", exclude={"rate_approvals"})
    content["source_unit_ids"] = sorted(content["source_unit_ids"])
    content["conversions"] = sorted(
        content["conversions"],
        key=lambda item: (item["source_unit_id"], item["input_value"], item["expected_value"]),
    )
    return content


def balance_approval_digest(approvals: Mapping[str, PilotMetricApproval]) -> str:
    """Hash the approvals consumed by the named inputs in a stable order."""
    return canonical_digest(
        [(key, _approval_content(approval)) for key, approval in sorted(approvals.items())],
        ASCII_COMPACT_FINITE_STR,
    )


def plan_approval_digest(
    spec: ScientificSpecV1,
    approval: PilotMetricApproval | None,
    rate_pin: RateUnitPin | None,
    partner: PilotMetricApproval | None = None,
) -> str | None:
    """Hash the metric approval and the exact rate approval and pin, when applicable."""
    if approval is None:
        return None
    content = _approval_content(approval)
    if spec.formula and spec.formula.right:
        if partner is None:
            return None
        content["partner"] = _approval_content(partner)
    rate = matching_rate_approval(spec, approval)
    if rate is not None:
        content["rate_approval"] = rate.model_dump(mode="json")
        content["rate_unit"] = rate_pin.model_dump(mode="json") if rate_pin is not None else None
    return canonical_digest(content, ASCII_COMPACT_FINITE_STR)
