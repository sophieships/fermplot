"""Read the operator's selected pilot plan and check its schema."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.models.domain import ActivePilotCataloguePlan, MeasurementType, PilotCatalogueRegistration
from app.schemas.catalogue_readiness import PLAN_SCHEMA_VERSION, PilotCataloguePlan
from app.services.response_input_digests import ResponseCatalogue
from app.services.unit_resolution import symbol_lookup_key


@dataclass(frozen=True)
class ActivePlan:
    """An active registration and the revision of the control row that selected it."""

    registration: PilotCatalogueRegistration
    control_revision: int


def current_schema(plan: dict[str, object]) -> bool:
    """Whether stored plan JSON has the schema this release admits under."""
    return plan.get("schema_version") == PLAN_SCHEMA_VERSION


def _selected_plan(db: Session, *, lock: bool = False) -> ActivePlan | None:
    statement = (
        select(PilotCatalogueRegistration, ActivePilotCataloguePlan.control_revision)
        .select_from(ActivePilotCataloguePlan)
        .outerjoin(
            PilotCatalogueRegistration,
            PilotCatalogueRegistration.id == ActivePilotCataloguePlan.registration_id,
        )
        .where(ActivePilotCataloguePlan.id == 1)
    )
    with db.no_autoflush:
        if lock:
            # A registration committed while waiting for the lock needs a fresh snapshot.
            db.execute(
                select(ActivePilotCataloguePlan.id)
                .where(ActivePilotCataloguePlan.id == 1)
                .with_for_update(read=True)
            ).scalar_one()
        registration, revision = db.execute(statement).one()
    return ActivePlan(registration, revision) if registration is not None else None


def active_plan(db: Session, *, lock: bool = False) -> ActivePlan | None:
    """Return the selected current-schema plan, optionally share-locking its control row."""
    plan = _selected_plan(db, lock=lock)
    return plan if plan is not None and current_schema(plan.registration.plan) else None


def active_plan_registration(db: Session) -> PilotCatalogueRegistration | None:
    """Read the selected registration, including one that no longer admits work."""
    plan = _selected_plan(db)
    return plan.registration if plan is not None else None


def registered_plan(registration: PilotCatalogueRegistration) -> PilotCataloguePlan:
    """Rebuild the strict plan model from its retained JSON through the JSON path."""
    return PilotCataloguePlan.model_validate_json(
        canonical_bytes(registration.plan, ASCII_COMPACT_FINITE)
    )


type PlanChanges = dict[UUID, list[dict[str, str]]]


def plan_changes(
    db: Session,
    registration: PilotCatalogueRegistration,
    epoch: int,
    *,
    catalogue: ResponseCatalogue | None = None,
) -> PlanChanges:
    """Group changed dependencies by approval, including removed or reparented rows."""
    approved = registration.approved_catalogue
    if registration.catalogue_epoch == epoch:
        return {}
    scope = catalogue or ResponseCatalogue.load(db)
    plan = registered_plan(registration)
    current = scope.plan_dependencies(plan, legacy="owners" not in approved, previous=registration)
    if current["digest"] == approved["digest"]:
        return {}
    claims: dict[str, set[UUID]] = {}
    for unit in scope.units.values():
        claims.setdefault(symbol_lookup_key(unit.symbol), set()).add(unit.id)
    for alias in scope.aliases:
        claims.setdefault(symbol_lookup_key(alias.alias), set()).add(alias.unit_id)
    unambiguous = {
        str(alias.id) for alias in scope.aliases if len(claims[symbol_lookup_key(alias.alias)]) == 1
    }
    changed: PlanChanges = {}
    for table, rows in current["rows"].items():
        before = approved["rows"][table]
        for key in sorted(rows.keys() | before.keys()):
            if rows.get(key) == before.get(key):
                continue
            if table == "unit_aliases" and key not in before and key in unambiguous:
                continue
            owners = set(current["owners"][table].get(key, ()))
            owners.update(approved.get("owners", {}).get(table, {}).get(key, ()))
            # Older registrations retained only the union. A vanished dependency
            # without a known owner must fail closed.
            if not owners:
                owners = (
                    {key}
                    if table == "measurement_types"
                    else {str(m.metric_id) for m in plan.metrics}
                )
            for owner in owners:
                changed.setdefault(UUID(owner), []).append({"table": table, "key": key})
    return changed


def current_plan(
    db: Session,
    registration: PilotCatalogueRegistration,
    epoch: int,
    *,
    catalogue: ResponseCatalogue | None = None,
    adoption: bool = False,
    renewing: UUID | None = None,
) -> PilotCataloguePlan:
    """Return only the still-approved inputs and their rate pins for this read."""
    changes = plan_changes(db, registration, epoch, catalogue=catalogue)
    plan = registered_plan(registration)
    if not changes:
        return plan
    # A legacy metric hash includes editorial changes. Preserve adoption only for the same default.
    legacy = "owners" not in registration.approved_catalogue and (adoption or renewing is not None)
    for entry in plan.metrics:
        key = entry.metric_id
        if key != renewing and not (legacy and entry.absent_unit == "adopt_canonical"):
            continue
        if key in changes and all(row["table"] == "measurement_types" for row in changes[key]):
            metric = db.get(MeasurementType, key)
            if metric is not None and metric.default_unit_id == entry.canonical_unit_id:
                if metric.is_active and metric.is_reviewed and metric.data_type == "numeric":
                    changes.pop(key)
    metrics = [m for m in plan.metrics if m.metric_id not in changes]
    outputs = {rate.output_unit_id for m in metrics for rate in m.rate_approvals or ()}
    pins = [pin for pin in plan.rate_units or () if pin.output_unit_id in outputs]
    return plan.model_copy(update={"metrics": metrics, "rate_units": pins or None})
