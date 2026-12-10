"""Prepare bounded catalogue evidence for a retained scalar or preview."""

from typing import TypedDict, cast
from uuid import UUID

from sqlalchemy.orm import Session, attributes

from app.models.domain import MeasurementType, PilotCatalogueRegistration, Unit
from app.schemas.catalogue_readiness import PilotCataloguePlan, PilotMetricApproval
from app.schemas.retained_inputs import RetainedUnit
from app.services.catalogue_readiness import (
    catalogue_snapshot,
    load_bounded_catalogue,
    validate_pilot_catalogue,
)
from app.services.catalogue_validation import CatalogueTooLarge
from app.services.pilot_catalogue_plans import changed_plan_rows, registered_plan
from app.services.response_input_digests import ResponseCatalogue
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_catalog import read_catalog_epoch, scientific_catalog_fingerprint
from app.services.scientific_rate_units import load_rate_units

MAX_CONTEXT_BYTES = 5 * 1024**2


class _CatalogueEvidence(TypedDict):
    """Catalogue validation fields consumed by a retained snapshot."""

    plan_digest: str
    catalogue_digest: str
    definitions: dict[str, list[dict[str, object]]]


def catalogue(
    db: Session,
    plan: PilotCataloguePlan | UUID,
    metric_id: UUID,
) -> tuple[
    MeasurementType,
    PilotMetricApproval,
    dict[UUID, Unit],
    _CatalogueEvidence,
    str,
    PilotCataloguePlan,
    int,
]:
    """Read bounded catalogue evidence under a reviewed registration or an explicit plan."""
    metrics, units, report, fingerprint, plan, epoch = load_catalogue(db, plan)
    approved = next((item for item in plan.metrics if item.metric_id == metric_id), None)
    if approved is None:
        raise RetainedStorageError("retained_metric_unapproved")
    return metrics[metric_id], approved, units, report, fingerprint, plan, epoch


def load_catalogue(
    db: Session, plan: PilotCataloguePlan | UUID
) -> tuple[
    dict[UUID, MeasurementType], dict[UUID, Unit], _CatalogueEvidence, str, PilotCataloguePlan, int
]:
    """Resolve trusted catalogue facts once for every metric in a snapshot."""
    epoch = read_catalog_epoch(db)
    try:
        definitions = load_bounded_catalogue(db, limit_bytes=MAX_CONTEXT_BYTES)
        rate_units = load_rate_units(db) if isinstance(plan, PilotCataloguePlan) else ()
    except CatalogueTooLarge as exc:
        raise RetainedStorageError("retained_catalogue_limit") from exc
    metrics, units, aliases, _, _ = definitions
    if isinstance(plan, UUID):
        registration = db.get_one(PilotCatalogueRegistration, plan)
        plan = registered_plan(registration)
        scope = ResponseCatalogue(db, units, aliases)
        if changed_plan_rows(db, registration, epoch, catalogue=scope) is not None:
            raise RetainedStorageError("retained_catalogue_unapproved")
        report = {**catalogue_snapshot(*definitions), "plan_digest": registration.plan_digest}
    else:
        report = validate_pilot_catalogue(plan, *definitions, rate_units=rate_units)
        if not report["ready"]:
            raise RetainedStorageError("retained_catalogue_unapproved")
    by_unit = {item.id: item for item in units}
    for unit in units:
        attributes.set_committed_value(unit, "base_unit", by_unit.get(unit.base_unit_id))
    return (
        {item.id: item for item in metrics},
        by_unit,
        cast(_CatalogueEvidence, report),
        scientific_catalog_fingerprint(db),
        plan,
        epoch,
    )


def retained_units(units: dict[UUID, Unit]) -> tuple[RetainedUnit, ...]:
    """Freeze exact transforms used by approval and canonical-to-output conversion."""
    return tuple(
        RetainedUnit(
            id=unit.id,
            symbol=unit.symbol,
            base_unit_id=unit.base_unit_id,
            factor_numerator=unit.conversion_factor_numerator,
            factor_denominator=unit.conversion_factor_denominator,
            offset_numerator=unit.conversion_offset_numerator,
            offset_denominator=unit.conversion_offset_denominator,
        )
        for unit in sorted(units.values(), key=lambda item: item.id.int)
    )
