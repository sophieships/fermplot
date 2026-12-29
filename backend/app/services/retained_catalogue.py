"""Prepare bounded catalogue evidence for a retained scalar or preview."""

import pickle
from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock
from typing import NamedTuple, TypedDict, cast
from uuid import UUID

from sqlalchemy import literal_column, select, text
from sqlalchemy.orm import Session, attributes, make_transient_to_detached

from app.models.domain import (
    MeasurementType,
    PilotCatalogueRegistration,
    ScientificCatalogEpoch,
    Unit,
)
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
from app.services.scientific_catalog import scientific_catalog_fingerprint
from app.services.scientific_rate_units import load_rate_units

MAX_CONTEXT_BYTES = 5 * 1024**2
_CACHED_CATALOGUES = 4


class _CatalogueEvidence(TypedDict):
    """Catalogue validation fields consumed by a retained snapshot."""

    plan_digest: str
    catalogue_digest: str
    definitions: dict[str, list[dict[str, object]]]


class _CatalogueState(NamedTuple):
    """Identity of the catalogue content one transaction snapshot sees.

    Every catalogue write advances ``epoch``, but a rolled-back write returns its number
    for reuse. ``epoch_xmin`` names the transaction that wrote it, so the pair is never
    reused, and ``database_oid`` differs in a recreated or copied database.
    """

    database_oid: int
    epoch: int
    epoch_xmin: str


@dataclass(frozen=True, slots=True)
class _CatalogueSnapshot:
    """Validated evidence and plan, serialized so that no reader can change another's copy."""

    content: bytes
    fingerprint: str


_snapshots: OrderedDict[tuple[_CatalogueState, UUID], _CatalogueSnapshot] = OrderedDict()
_snapshots_lock = Lock()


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
    """Resolve trusted catalogue facts once for every metric in a snapshot.

    Evidence under a registered plan is reused while the catalogue is unchanged. Metrics
    and units are detached, so an unloaded attribute raises instead of querying.
    """
    state = _catalogue_state(db)
    if isinstance(plan, UUID):
        snapshot = _registered_snapshot(db, plan, state)
    else:
        snapshot = _read_snapshot(db, plan, state.epoch)
    report, plan = pickle.loads(snapshot.content)  # noqa: S301 - this process wrote it
    definitions = report["definitions"]
    metrics = [MeasurementType(**row) for row in definitions["measurement_types"]]
    units = {row["id"]: Unit(**row) for row in definitions["units"]}
    for item in (*metrics, *units.values()):
        make_transient_to_detached(item)
    for unit in units.values():
        attributes.set_committed_value(unit, "base_unit", units.get(unit.base_unit_id))
    return (
        {item.id: item for item in metrics},
        units,
        report,
        snapshot.fingerprint,
        plan,
        state.epoch,
    )


def _catalogue_state(db: Session) -> _CatalogueState:
    # Autoflush stays on: a caller's pending catalogue write must advance the epoch first.
    row = db.execute(
        select(
            select(literal_column("oid"))
            .select_from(text("pg_database"))
            .where(text("datname = current_database()"))
            .scalar_subquery(),
            ScientificCatalogEpoch.revision,
            literal_column("scientific_catalog_epoch.xmin::text"),
        ).where(ScientificCatalogEpoch.id == 1)
    ).one()
    return _CatalogueState(*row)


def _registered_snapshot(
    db: Session, registration_id: UUID, state: _CatalogueState
) -> _CatalogueSnapshot:
    key = (state, registration_id)
    with _snapshots_lock:
        cached = _snapshots.get(key)
        if cached is not None:
            _snapshots.move_to_end(key)
            return cached
    snapshot = _read_snapshot(db, registration_id, state.epoch)
    # Under READ COMMITTED a catalogue commit can land between these reads.
    if _catalogue_state(db) == state:
        with _snapshots_lock:
            _snapshots[key] = snapshot
            while len(_snapshots) > _CACHED_CATALOGUES:
                _snapshots.popitem(last=False)
    return snapshot


def _read_snapshot(db: Session, plan: PilotCataloguePlan | UUID, epoch: int) -> _CatalogueSnapshot:
    try:
        definitions = load_bounded_catalogue(db, limit_bytes=MAX_CONTEXT_BYTES)
        rate_units = load_rate_units(db) if isinstance(plan, PilotCataloguePlan) else ()
    except CatalogueTooLarge as exc:
        raise RetainedStorageError("retained_catalogue_limit") from exc
    _, units, aliases, _, _ = definitions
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
    evidence = cast(_CatalogueEvidence, report)
    return _CatalogueSnapshot(
        content=pickle.dumps((evidence, plan), protocol=pickle.HIGHEST_PROTOCOL),
        fingerprint=scientific_catalog_fingerprint(db),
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
