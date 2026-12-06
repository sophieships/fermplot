"""Content digests for consumed catalogue rows and response approvals."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT_FINITE_STR, canonical_digest
from app.models.domain import (
    MeasurementType,
    ScientificRateUnit,
    Species,
    SpeciesPart,
    Unit,
    UnitAlias,
)
from app.schemas.catalogue_readiness import PilotMetricApproval, RateUnitPin
from app.schemas.retained_inputs import ConsumedApprovalV1
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.scientific_catalog import read_catalog_epoch
from app.services.scientific_rate_units import matching_rate_approval
from app.services.unit_resolution import symbol_lookup_key

type CatalogueRow = MeasurementType | ScientificRateUnit | Species | SpeciesPart | Unit | UnitAlias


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


def _ordered_rows(rows: Iterable[CatalogueRow]) -> list[dict[str, object]]:
    return [
        _row_content(row)
        for row in sorted(
            rows,
            key=lambda row: tuple(str(getattr(row, key.name)) for key in row.__table__.primary_key),
        )
    ]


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
        self, metric: MeasurementType | None
    ) -> tuple[list[Species], list[SpeciesPart]]:
        pending = (
            {code for code in (metric.species, metric.reported_as) if code} if metric else set()
        )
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

    def digest(
        self, spec: ScientificSpecV1, approval: PilotMetricApproval | ConsumedApprovalV1
    ) -> str:
        """Hash the result's metric, conversion trees, lookup claims, species and rate row."""
        if spec.input.titer_basis in {"cell_content", "mass_fraction"}:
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
                rate.numerator_unit_id if rate else None,
            ),
            rate,
        )

    def metric_scope(self, metric_id: UUID, unit_ids: Iterable[UUID]) -> str | None:
        """Hash a plotted metric, its default and consumed unit trees, and its species."""
        metric = self.db.get(MeasurementType, metric_id, populate_existing=True)
        if metric is None:
            return None
        return self._digest_rows(metric, (metric.default_unit_id, *unit_ids))

    def _digest_rows(
        self,
        metric: MeasurementType | None,
        seeds: Iterable[UUID | None],
        rate: ScientificRateUnit | None = None,
    ) -> str:
        tree = self._walk_units(seeds, tree=True)
        keys = {symbol_lookup_key(self.units[unit_id].symbol) for unit_id in tree}
        keys.update(
            symbol_lookup_key(alias.alias) for alias in self.aliases if alias.unit_id in tree
        )
        aliases = [alias for alias in self.aliases if symbol_lookup_key(alias.alias) in keys]
        claimants = {
            unit.id for unit in self.units.values() if symbol_lookup_key(unit.symbol) in keys
        }
        claimants.update(alias.unit_id for alias in aliases)
        unit_ids = tree | self._walk_units(claimants - tree, tree=False)
        species, parts = self._species_rows(metric)
        return canonical_digest(
            {
                "measurement_types": _ordered_rows([metric] if metric else []),
                "units": _ordered_rows(self.units[unit_id] for unit_id in unit_ids),
                "unit_aliases": _ordered_rows(aliases),
                "species": _ordered_rows(species),
                "species_parts": _ordered_rows(parts),
                "scientific_rate_units": _ordered_rows([rate] if rate else []),
            },
            ASCII_COMPACT_FINITE_STR,
        )


def plan_approval_digest(
    spec: ScientificSpecV1, approval: PilotMetricApproval | None, rate_pin: RateUnitPin | None
) -> str | None:
    """Hash the metric approval and the exact rate approval and pin, when applicable."""
    if approval is None:
        return None
    content = approval.model_dump(mode="json", exclude={"rate_approvals"})
    content["source_unit_ids"] = sorted(content["source_unit_ids"])
    content["conversions"] = sorted(
        content["conversions"],
        key=lambda item: (item["source_unit_id"], item["input_value"], item["expected_value"]),
    )
    rate = matching_rate_approval(spec, approval)
    if rate is not None:
        content["rate_approval"] = rate.model_dump(mode="json")
        content["rate_unit"] = rate_pin.model_dump(mode="json") if rate_pin is not None else None
    return canonical_digest(content, ASCII_COMPACT_FINITE_STR)
