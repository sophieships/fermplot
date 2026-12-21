"""Read-only comparison of initial experiment designs."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.admission import PreparationSlot, deferred_preparation_slot
from app.api.command_routes import BodyLimit, no_store_route
from app.api.refusals import TEXT, coded_refusal, refusal_responses, validation_responses
from app.auth import active_workspace, require_workspace_viewer
from app.core.experiment_status import ExperimentStatus
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db, scientific_read_session
from app.kernel.refusals import NotVisible
from app.kernel.wire import versioned_etag
from app.models.domain import ExperimentDesignUnit, FactorDefinition, Run
from app.schemas.auth import Principal
from app.schemas.design_planner import PlannerDesign, PlannerPreview, PlannerRequest
from app.schemas.design_sizing import SizingRead, SizingRequest
from app.services.analysis_plans import current_analysis_plan
from app.services.design_planner.preview import compare_designs, invalid_design
from app.services.design_planner.sizing import size_design
from app.services.experiment_design import _latest_version
from app.services.experiments import visible_experiment

router = APIRouter(
    route_class=no_store_route(
        "invalid_design_proposal_request",
        max_body=BodyLimit(16 * 1024, "design_proposal_request_too_large"),
    )
)


def _initial_design(
    db: Session, workspace_id: UUID, experiment_id: UUID, body: PlannerDesign
) -> str:
    experiment = visible_experiment(db, workspace_id, experiment_id)
    factors = {
        identity: kind
        for identity, kind in db.execute(
            select(FactorDefinition.id, FactorDefinition.kind).where(
                FactorDefinition.workspace_id == workspace_id,
                FactorDefinition.experiment_id == experiment_id,
                FactorDefinition.retired_at.is_(None),
            )
        )
    }
    requested = set(body.factor_ids())
    if requested - factors.keys():
        raise NotVisible()
    if isinstance(body, SizingRequest) and "categorical" in factors.values():
        raise invalid_design(
            "Sizing supports only numeric experiments. Use preview for mixed designs."
        )
    if requested != factors.keys() or any(factors[a.factor_id] != "numeric" for a in body.factors):
        raise invalid_design(
            "Select all active factors and supply ranges only for numeric factors."
        )
    if isinstance(body, PlannerRequest) and (category := body.categorical):
        if factors[category.factor_id] != "categorical":
            raise invalid_design("Choose a categorical factor for the declared labels.")
        current = _latest_version(db, category.factor_id).levels
        if not current or sorted(category.levels) != sorted(current):
            raise invalid_design("Supply every current category label exactly once.")
    planned = select(ExperimentDesignUnit).where(
        ExperimentDesignUnit.workspace_id == workspace_id,
        ExperimentDesignUnit.experiment_id == experiment_id,
        ExperimentDesignUnit.retired_at.is_(None),
    )
    home = select(Run).where(Run.workspace_id == workspace_id, Run.experiment_id == experiment_id)
    occupied = db.execute(select(planned.exists() | home.exists())).scalar_one()
    if experiment.status != ExperimentStatus.PLANNED or occupied:
        raise invalid_design("Use a planned experiment without active planned units or home runs.")
    plan = current_analysis_plan(db, experiment)
    if plan is not None and any(
        item.stratum and item.factor_id in requested for item in plan.factor_codings
    ):
        raise invalid_design("A split-plot analysis plan requires a separate whole-plot design.")
    return versioned_etag("experiment", experiment_id, experiment.record_revision)


def _prepare(
    db: Session,
    actor: Principal,
    experiment_id: UUID,
    body: PlannerDesign,
    response: Response,
    slot: PreparationSlot,
) -> str:
    bind = db.get_bind()
    db.close()
    with scientific_read_session(bind) as snapshot:
        etag = _initial_design(snapshot, active_workspace(actor).id, experiment_id, body)
    response.headers["ETag"] = etag
    slot.acquire()
    return etag


_RESPONSES = {
    **refusal_responses(404, "The experiment or factor is not visible", coded_refusal("not_found")),
    **refusal_responses(
        413, "The request is too large", coded_refusal("design_proposal_request_too_large")
    ),
    **validation_responses(coded_refusal("invalid_experiment_design", message=TEXT)),
}


@router.post(
    "/experiments/{experiment_id}/design-proposals/preview",
    operation_id="preview_experiment_design",
    responses=_RESPONSES,
)
@limiter.limit(DATA_LIMIT)
def preview_design(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: PlannerRequest,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
    slot: PreparationSlot = Depends(deferred_preparation_slot),
) -> PlannerPreview:
    """Compare initial run sheets and sensitivity to lost runs."""
    etag = _prepare(db, actor, experiment_id, body, response, slot)
    return compare_designs(body, etag)


@router.post(
    "/experiments/{experiment_id}/design-proposals/sizing",
    operation_id="size_experiment_design",
    responses=_RESPONSES,
)
@limiter.limit(DATA_LIMIT)
def size_initial_design(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: SizingRequest,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
    slot: PreparationSlot = Depends(deferred_preparation_slot),
) -> SizingRead:
    """Find qualifying run sheets for one prespecified contrast within a finite catalog."""
    _prepare(db, actor, experiment_id, body, response, slot)
    return size_design(body)
