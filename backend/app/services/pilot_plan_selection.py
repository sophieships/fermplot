"""Read the operator's selected pilot plan and check its schema."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import ActivePilotCataloguePlan, PilotCatalogueRegistration
from app.schemas.catalogue_readiness import PLAN_SCHEMA_VERSION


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
