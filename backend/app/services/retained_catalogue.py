"""Prepare bounded catalogue evidence for a retained scalar or preview."""

import pickle
from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock
from typing import TypedDict, cast
from uuid import UUID

from sqlalchemy import func, literal, literal_column, select, text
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


# Epoch, the transaction that wrote it, database, registration, the transaction that wrote it.
type _CatalogueState = tuple[int, str, int, UUID | None, str | None]


@dataclass(frozen=True, slots=True)
class _CatalogueSnapshot:
    """Validated evidence and plan, serialized so that no reader can change another's copy."""

    content: bytes
    fingerprint: str


_snapshots: OrderedDict[_CatalogueState, _CatalogueSnapshot] = OrderedDict()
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
    if isinstance(plan, UUID):
        state = _catalogue_state(db, plan)
        snapshot = _registered_snapshot(db, plan, state)
    else:
        state = _catalogue_state(db)
        snapshot = _read_snapshot(db, plan, state[0])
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
        state[0],
    )


def _catalogue_state(db: Session, registration_id: UUID | None = None) -> _CatalogueState:
    """Identify the catalogue content and registration this transaction sees.

    Every catalogue write advances the epoch. The writing transactions tell apart rows that
    reuse an epoch or registration, as a restored database can, and the last item is None
    when this transaction cannot see the registration.
    """
    # Autoflush stays on: a caller's pending catalogue write must advance the epoch first.
    row = db.execute(
        select(
            ScientificCatalogEpoch.revision,
            literal_column("scientific_catalog_epoch.xmin::text"),
            select(literal_column("oid"))
            .select_from(text("pg_database"))
            .where(text("datname = current_database()"))
            .scalar_subquery(),
            literal(registration_id, PilotCatalogueRegistration.id.type),
            select(literal_column("pilot_catalogue_registrations.xmin::text"))
            .where(PilotCatalogueRegistration.id == registration_id)
            .scalar_subquery(),
        ).where(ScientificCatalogEpoch.id == 1)
    ).one()
    return cast(_CatalogueState, tuple(row))


def _registered_snapshot(
    db: Session, registration_id: UUID, state: _CatalogueState
) -> _CatalogueSnapshot:
    # An unseen registration never matches: only a read that found its row stores a state.
    with _snapshots_lock:
        cached = _snapshots.get(state)
        if cached is not None:
            _snapshots.move_to_end(state)
            return cached
    snapshot = _read_snapshot(db, registration_id, state[0])
    # A transaction without an ID has written nothing, under a savepoint or not, so all it
    # read is committed. Under READ COMMITTED a commit can still land between these reads.
    unwritten = db.scalar(select(func.pg_current_xact_id_if_assigned())) is None
    if unwritten and _catalogue_state(db, registration_id) == state:
        with _snapshots_lock:
            _snapshots[state] = snapshot
            while len(_snapshots) > _CACHED_CATALOGUES:
                _snapshots.popitem(last=False)
    return snapshot


def _read_snapshot(
    caller: Session, plan: PilotCataloguePlan | UUID, epoch: int
) -> _CatalogueSnapshot:
    # The caller's loaded rows can hold edits that were never written, so read the stored
    # ones through a session of their own in the same transaction.
    with Session(caller.connection(), autoflush=False, join_transaction_mode="rollback_only") as db:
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
