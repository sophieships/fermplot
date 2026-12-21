"""Read-only comparison of quantitative experiment designs."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.admission import PreparationSlot, admitted_preparation, deferred_preparation_slot
from app.api.command_routes import BodyLimit, no_store_route
from app.api.refusals import TEXT, coded_refusal, refusal_responses, validation_responses
from app.auth import active_workspace, require_workspace_viewer
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db, scientific_read_session
from app.schemas.auth import Principal
from app.schemas.design_planner import PlannerPreview, PlannerRequest
from app.schemas.design_sizing import SizingRead, SizingRequest
from app.services.design_planner.preview import compare_designs
from app.services.design_planner.sizing import size_design
from app.services.design_planner.snapshot import PlanningSnapshot, load_snapshot

router = APIRouter(
    route_class=no_store_route(
        "invalid_design_proposal_request",
        max_body=BodyLimit(16 * 1024, "design_proposal_request_too_large"),
    )
)


def _prepare(
    db: Session,
    actor: Principal,
    experiment_id: UUID,
    body: PlannerRequest | SizingRequest,
    response: Response,
) -> tuple[str, PlanningSnapshot]:
    bind = db.get_bind()
    db.close()
    with scientific_read_session(bind) as snapshot:
        etag, design = load_snapshot(snapshot, active_workspace(actor).id, experiment_id, body)
    response.headers["ETag"] = etag
    return etag, design


@router.post(
    "/experiments/{experiment_id}/design-proposals/preview",
    operation_id="preview_experiment_design",
    responses={
        **refusal_responses(
            404, "The experiment, response or factor is not visible", coded_refusal("not_found")
        ),
        **refusal_responses(
            413,
            "The request or prepared study is too large",
            coded_refusal("design_proposal_request_too_large"),
            coded_refusal("prepared_payload_too_large"),
        ),
        **validation_responses(coded_refusal("invalid_experiment_design", message=TEXT)),
    },
)
@limiter.limit(DATA_LIMIT)
def preview_design(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: PlannerRequest,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
    _slot: PreparationSlot = Depends(admitted_preparation),
) -> PlannerPreview:
    """Compare initial designs, follow-ups and repairs for missing response values."""
    etag, design = _prepare(db, actor, experiment_id, body, response)
    return compare_designs(body, etag, design)


@router.post(
    "/experiments/{experiment_id}/design-proposals/sizing",
    operation_id="size_experiment_design",
    responses={
        **refusal_responses(
            404, "The experiment or factor is not visible", coded_refusal("not_found")
        ),
        **refusal_responses(
            413, "The request is too large", coded_refusal("design_proposal_request_too_large")
        ),
        **validation_responses(coded_refusal("invalid_experiment_design", message=TEXT)),
    },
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
    _prepare(db, actor, experiment_id, body, response)
    slot.acquire()
    return size_design(body)
