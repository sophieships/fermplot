"""Pilot catalogue validation without changing definitions or historical observations."""

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any
from uuid import UUID

from sqlalchemy import String, cast, func, select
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
from app.schemas.catalogue_readiness import PilotCataloguePlan, RateUnitPin
from app.services.unit_conversion import normalize_value
from app.services.unit_resolution import symbol_lookup_key

MAX_CATALOGUE_BYTES = 5 * 1024**2


class CatalogueTooLarge(ValueError):
    """The serialized catalogue exceeds the bound every reviewer and writer materializes."""


def load_bounded_catalogue(
    db: Session, *, limit_bytes: int = MAX_CATALOGUE_BYTES
) -> tuple[list[MeasurementType], list[Unit], list[UnitAlias], list[Species], list[SpeciesPart]]:
    """Load the complete catalogue only after its serialized size passes the bound.

    Raises:
        CatalogueTooLarge: The database representation exceeds ``limit_bytes``.
    """
    models = (MeasurementType, Unit, UnitAlias, Species, SpeciesPart)
    total = 0
    for model in models:
        total += db.execute(
            select(
                func.coalesce(
                    func.sum(
                        func.octet_length(
                            cast(func.to_jsonb(model.__table__.table_valued()), String)
                        )
                    ),
                    0,
                )
            )
        ).scalar_one()
        if total > limit_bytes:
            raise CatalogueTooLarge(f"catalog exceeds {limit_bytes} serialized bytes")
    metrics, units, aliases, species, parts = [
        list(
            db.scalars(
                select(model)
                .order_by(*model.__table__.primary_key.columns)
                .execution_options(populate_existing=True)
            )
        )
        for model in models
    ]
    return metrics, units, aliases, species, parts


def catalogue_snapshot(
    metrics: Sequence[MeasurementType],
    units: Sequence[Unit],
    aliases: Sequence[UnitAlias],
    species: Sequence[Species],
    parts: Sequence[SpeciesPart],
) -> dict[str, Any]:
    """Capture metric, unit, alias and species definitions in stable identity order."""
    definitions: dict[str, list[dict[str, object]]] = {}
    for model, rows in (
        (MeasurementType, metrics),
        (Unit, units),
        (UnitAlias, aliases),
        (Species, species),
        (SpeciesPart, parts),
    ):
        keys = tuple(column.name for column in model.__table__.primary_key.columns)
        definitions[model.__tablename__] = [
            {column.name: getattr(row, column.name) for column in model.__table__.columns}
            for row in sorted(rows, key=lambda row: tuple(str(getattr(row, key)) for key in keys))
        ]
    return {
        "schema_version": 1,
        "catalogue_digest": canonical_digest(definitions, ASCII_COMPACT_FINITE_STR),
        "definitions": definitions,
    }


@dataclass(frozen=True)
class CatalogueIssue:
    """One concrete reason an approved pilot catalogue cannot be admitted."""

    code: str
    reference: str
    detail: str


class _InvalidChain(ValueError):
    """A malformed unit chain with a stable readiness diagnostic."""

    def __init__(self, code: str, unit_id: UUID, detail: str) -> None:
        self.issue = CatalogueIssue(code, str(unit_id), detail)


def _ratio(unit: Unit, kind: str) -> Fraction | None:
    numerator = getattr(unit, f"conversion_{kind}_numerator")
    denominator = getattr(unit, f"conversion_{kind}_denominator")
    if numerator is None and denominator is None:
        return None
    if (
        type(numerator) is not int
        or type(denominator) is not int
        or denominator <= 0
        or math.gcd(numerator, denominator) != 1
    ):
        raise _InvalidChain("invalid_ratio", unit.id, f"Invalid reduced {kind} ratio")
    return Fraction(numerator, denominator)


def _chain_identity(unit_id: UUID, units: dict[UUID, Unit]) -> tuple[UUID, Fraction, Fraction]:
    seen: set[UUID] = set()
    factor, offset = Fraction(1), Fraction(0)
    current_id = unit_id
    while True:
        if current_id in seen:
            raise _InvalidChain("unit_cycle", current_id, "The base-unit chain contains a cycle")
        seen.add(current_id)
        unit = units.get(current_id)
        if unit is None:
            raise _InvalidChain("unit_missing", current_id, "The unit or its parent is missing")
        step_factor, step_offset = _ratio(unit, "factor"), _ratio(unit, "offset")
        if unit.base_unit_id is None:
            if step_factor not in (None, 1) or step_offset not in (None, 0):
                raise _InvalidChain(
                    "root_transform", unit.id, "A root unit must describe the identity transform"
                )
            return unit.id, factor, offset
        if step_factor in (None, 0):
            raise _InvalidChain(
                "unit_factor_missing", unit.id, "A derived unit needs a nonzero factor"
            )
        factor *= step_factor
        offset = offset * step_factor + (step_offset or 0)
        current_id = unit.base_unit_id


def validate_pilot_catalogue(
    plan: PilotCataloguePlan,
    metrics: Sequence[MeasurementType],
    units: Sequence[Unit],
    aliases: Sequence[UnitAlias],
    species: Sequence[Species],
    parts: Sequence[SpeciesPart],
    *,
    rate_units: Sequence[ScientificRateUnit | RateUnitPin] = (),
) -> dict[str, Any]:
    """Check an explicit approval against its exact catalogue and conversion fixtures.

    Reviewer identity is a recorded operator assertion, not an authentication grant.
    A passing report does not repair or approve historical observation provenance.
    """
    snapshot = catalogue_snapshot(metrics, units, aliases, species, parts)
    issues: list[CatalogueIssue] = []
    if plan.expected_catalogue_digest != snapshot["catalogue_digest"]:
        issues.append(
            CatalogueIssue(
                "catalogue_changed",
                "catalogue",
                "Inspect and review the changed catalog before admission",
            )
        )
    by_metric = {metric.id: metric for metric in metrics}
    by_unit = {unit.id: unit for unit in units}
    claimed: dict[str, set[UUID]] = defaultdict(set)
    for unit in units:
        claimed[symbol_lookup_key(unit.symbol)].add(unit.id)
    for alias in aliases:
        claimed[symbol_lookup_key(alias.alias)].add(alias.unit_id)

    identities: dict[UUID, tuple[UUID, Fraction, Fraction]] = {}

    def identity(unit_id: UUID) -> tuple[UUID, Fraction, Fraction]:
        if unit_id not in identities:
            identities[unit_id] = _chain_identity(unit_id, by_unit)
        return identities[unit_id]

    checked_conversions = 0
    for approved in plan.metrics:
        reference = str(approved.metric_id)
        metric = by_metric.get(approved.metric_id)
        if metric is None:
            issues.append(
                CatalogueIssue("metric_missing", reference, "The approved metric is absent")
            )
            continue
        if not metric.is_active or not metric.is_reviewed or metric.data_type != "numeric":
            issues.append(
                CatalogueIssue(
                    "metric_unavailable",
                    reference,
                    "The metric must be active, reviewed and numeric",
                )
            )
        if metric.default_unit_id != approved.canonical_unit_id:
            issues.append(
                CatalogueIssue(
                    "canonical_target_mismatch",
                    reference,
                    "The current canonical target differs from the approval",
                )
            )
        required = set(approved.source_unit_ids) | {approved.canonical_unit_id}
        invalid = False
        for unit_id in sorted(required, key=str):
            try:
                unit_identity = identity(unit_id)
                if unit_identity[0] != identity(approved.canonical_unit_id)[0]:
                    issues.append(
                        CatalogueIssue(
                            "incompatible_source_unit",
                            str(unit_id),
                            "The source and target have different base roots",
                        )
                    )
                    invalid = True
                for key, candidates in sorted(claimed.items()):
                    if unit_id not in candidates:
                        continue
                    if not key or any(
                        identity(candidate) != unit_identity for candidate in candidates
                    ):
                        issues.append(
                            CatalogueIssue(
                                "ambiguous_unit_symbol",
                                key,
                                "Normalized symbols or aliases claim different exact meanings",
                            )
                        )
                        invalid = True
            except _InvalidChain as exc:
                issues.append(exc.issue)
                invalid = True
        if invalid:
            continue
        for check in approved.conversions:
            source = by_unit[check.source_unit_id]
            target = by_unit[approved.canonical_unit_id]
            actual = normalize_value(float(check.input_value), source, target)
            expected = float(check.expected_value)
            checked_conversions += 1
            if actual != expected:
                issues.append(
                    CatalogueIssue(
                        "conversion_fixture_mismatch",
                        reference,
                        f"Conversion from {source.symbol} to {target.symbol} did not match",
                    )
                )
    from app.services.scientific_rate_units import rate_approval_error, validate_rate_units

    try:
        validate_rate_units(rate_units, by_unit)
        actual = {row.output_unit_id: row.numerator_unit_id for row in rate_units}
        for pin in plan.rate_units or ():
            if (
                pin.output_unit_id not in actual
                or actual[pin.output_unit_id] != pin.numerator_unit_id
            ):
                issues.append(
                    CatalogueIssue(
                        "rate_unit_changed",
                        str(pin.output_unit_id),
                        "The reviewed rate relationship differs",
                    )
                )
        pins = {pin.output_unit_id: pin for pin in plan.rate_units or ()}
        for approved in plan.metrics:
            for rate in approved.rate_approvals or ():
                error = rate_approval_error(rate, approved, pins[rate.output_unit_id], by_unit)
                if error is not None:
                    issues.append(
                        CatalogueIssue(
                            error,
                            str(approved.metric_id),
                            "The reviewed rate tuple is incompatible",
                        )
                    )
    except _InvalidChain as exc:
        issues.append(exc.issue)
    except ValueError as exc:
        issues.append(CatalogueIssue("rate_unit_invalid", "rate_units", str(exc)))
    unique_issues = sorted(set(issues), key=lambda item: (item.code, item.reference, item.detail))
    return {
        "schema_version": 1,
        "ready": not unique_issues,
        "catalogue_digest": snapshot["catalogue_digest"],
        "plan_digest": canonical_digest(plan.model_dump(mode="json"), ASCII_COMPACT_FINITE_STR),
        "reviewer": plan.reviewer,
        "reviewed_at": plan.reviewed_at.isoformat(),
        "approved_metric_ids": [str(metric.metric_id) for metric in plan.metrics],
        "checked_conversions": checked_conversions,
        "issues": [issue.__dict__ for issue in unique_issues],
        "definitions": snapshot["definitions"],
    }
