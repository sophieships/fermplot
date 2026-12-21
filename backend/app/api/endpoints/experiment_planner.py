"""Compare, adopt and revisit experiment designs."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.admission import (
    PreparationSlot,
    admitted_preparation,
    deferred_preparation_slot,
    get_scientific_db,
)
from app.api.command_routes import BodyLimit, no_store_route, run_prepared_command
from app.api.experiment_commands import experiment_read_headers, experiment_receipt_response
from app.api.refusals import INTEGER, TEXT, coded_refusal, refusal_responses, validation_responses
from app.auth import (
    active_workspace,
    require_idempotency_key,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db, scientific_read_session
from app.schemas.auth import Principal
from app.schemas.design_adoption import PlannerApply, PlannerHistory, SizingApply
from app.schemas.design_planner import PlannerPreview, PlannerRequest
from app.schemas.design_sizing import SizingRead, SizingRequest
from app.schemas.experiments import CommandReceiptRead
from app.services.command_receipts import CommandRequest, command_body
from app.services.design_planner.apply import (
    apply_design,
    check_design_references,
    prepare_adoption,
)
from app.services.design_planner.history import design_history
from app.services.design_planner.preview import compare_designs
from app.services.design_planner.sizing import review_sizing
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
        etag, design = load_snapshot(
            snapshot, active_workspace(actor).id, experiment_id, body, actor.id
        )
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
            404, "The experiment, response or factor is not visible", coded_refusal("not_found")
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
    etag, design = _prepare(db, actor, experiment_id, body, response)
    slot.acquire()
    return review_sizing(body, etag, design)


@router.post(
    "/experiments/{experiment_id}/design-proposals/apply",
    operation_id="apply_experiment_design",
    responses={
        **refusal_responses(
            409,
            "The experiment or reviewed inputs changed",
            coded_refusal("experiment_not_editable"),
            coded_refusal("prepared_cohort_incomplete"),
            coded_refusal("prepared_cohort_over_capacity"),
            coded_refusal("experiment_capacity_exceeded", limit=INTEGER),
            coded_refusal("inputs_changed"),
        ),
        **refusal_responses(
            412,
            "Stale experiment revision",
            coded_refusal("precondition_failed", current_record_revision=TEXT, etag=TEXT),
        ),
        **refusal_responses(
            413,
            "Request or study too large",
            coded_refusal("design_proposal_request_too_large"),
            coded_refusal("prepared_payload_too_large"),
            coded_refusal("context_snapshot_too_large"),
        ),
        **refusal_responses(
            428, "Missing experiment revision", coded_refusal("precondition_required")
        ),
        **validation_responses(
            coded_refusal("invalid_experiment_design", message=TEXT),
            coded_refusal("analysis_plan_number_coding_invalid", factor_id=TEXT, message=TEXT),
            coded_refusal(
                "analysis_plan_equivalence_target_invalid",
                response_id=TEXT,
                factor_id=TEXT,
                level=TEXT,
                reference_level=TEXT,
                message=TEXT,
            ),
            coded_refusal("analysis_plan_response_limit_invalid", response_id=TEXT, message=TEXT),
        ),
    },
)
@limiter.limit(DATA_LIMIT)
def adopt_design(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: PlannerApply | SizingApply,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
    slot: PreparationSlot = Depends(deferred_preparation_slot),
) -> CommandReceiptRead:
    """Retain the prior analysis and append one reviewed run sheet."""
    workspace_id = active_workspace(actor).id
    outcome = run_prepared_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="experiment.design.apply",
            idempotency_key=key,
            path={"experiment_id": str(experiment_id)},
            body=command_body(body),
            precondition=if_match,
        ),
        slot,
        prepare=lambda: prepare_adoption(
            db.get_bind(), actor, experiment_id, body, if_match, slot.acquire
        ),
        handler=lambda context, prepared: apply_design(db, context, experiment_id, body, prepared),
        check_visibility=lambda: check_design_references(
            db, workspace_id, experiment_id, body.request
        ),
        minimum_role="scientist",
        capability=None,
    )
    return experiment_receipt_response(response, outcome)


@router.get(
    "/experiments/{experiment_id}/design-proposals/history",
    operation_id="list_experiment_designs",
)
@limiter.limit(DATA_LIMIT)
def read_design_history(
    request: Request,
    response: Response,
    experiment_id: UUID,
    limit: int = Query(10, ge=1, le=10),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> PlannerHistory:
    """List adopted proposals in reverse order with their original evidence."""
    workspace_id = experiment_read_headers(db, actor, experiment_id, response)
    return design_history(db, workspace_id, experiment_id, limit, offset)
