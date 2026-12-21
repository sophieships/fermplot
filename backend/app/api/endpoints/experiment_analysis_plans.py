"""Workspace-scoped analysis plan reads and revision commands."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.admission import PreparationSlot, deferred_preparation_slot, get_scientific_db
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
from app.core.study_limits import PLANNING_LIMITS
from app.db.database import get_db
from app.schemas.analysis_plans import AnalysisPlanRead, AnalysisPlanRevise, ControlPreview
from app.schemas.auth import Principal
from app.schemas.experiment_design import ConditionBatch, FactorBatch, UnitBatch
from app.schemas.experiments import CommandReceiptRead
from app.services.analysis_plan_controls import control_preview
from app.services.analysis_plans import read_analysis_plan, revise_analysis_plan
from app.services.command_receipts import CommandRequest, command_body
from app.services.effects.retained import (
    capture_revision_effects,
    prepare_revision_effects,
    read_effects_suggestions,
)
from app.services.experiment_design import check_design_visibility
from app.services.experiments import visible_experiment

_TOO_LARGE = "command_body_too_large"

router = APIRouter(
    prefix="/experiments/{experiment_id}/analysis-plan",
    route_class=no_store_route(
        "invalid_analysis_plan_request",
        max_body=BodyLimit(PLANNING_LIMITS["command_bytes"], _TOO_LARGE),
    ),
)


@router.get("", operation_id="get_experiment_analysis_plan")
@limiter.limit(DATA_LIMIT)
def get_analysis_plan(
    request: Request,
    response: Response,
    experiment_id: UUID,
    limit: int = Query(50, ge=1, le=100),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> AnalysisPlanRead:
    """Read the current analysis plan, any missing declarations and its revision history."""
    workspace_id = experiment_read_headers(db, actor, experiment_id, response)
    model, codings = read_effects_suggestions(db, workspace_id, experiment_id)
    return read_analysis_plan(
        db,
        workspace_id,
        experiment_id,
        limit=limit,
        offset=offset,
        effects_model_suggestion=model,
        effects_factor_coding_suggestions=codings,
    )


@router.post("/control-preview", operation_id="preview_experiment_control")
@limiter.limit(DATA_LIMIT)
def preview_control(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: UnitBatch | ConditionBatch | FactorBatch,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> ControlPreview:
    """Preview the effect of a design batch on the comparison control without saving."""
    workspace_id = experiment_read_headers(db, actor, experiment_id, response)
    edits = body.model_dump(mode="json", exclude_unset=True)
    check_design_visibility(db, workspace_id, experiment_id, edits)
    return control_preview(db, workspace_id, experiment_id, edits)


@router.put(
    "",
    operation_id="revise_experiment_analysis_plan",
    responses={
        **validation_responses(
            coded_refusal("analysis_plan_correction_evidence_required"),
            coded_refusal("analysis_plan_duplicate_factor_coding", message=TEXT),
            coded_refusal("analysis_plan_duplicate_factor_stratum", message=TEXT),
            coded_refusal("analysis_plan_model_reason_required", message=TEXT),
            coded_refusal("analysis_plan_model_factors_invalid", message=TEXT),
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
            coded_refusal(
                "analysis_plan_retired_response_declaration",
                response_id=TEXT,
                path=TEXT,
                message=TEXT,
            ),
            coded_refusal(
                "analysis_convention_version_not_current", current_convention_version=INTEGER
            ),
        ),
        **refusal_responses(
            412,
            "The experiment ETag is stale",
            coded_refusal("precondition_failed", current_record_revision=TEXT, etag=TEXT),
        ),
        **refusal_responses(
            409,
            "The Effects cohort cannot be read whole or its inputs changed",
            coded_refusal("prepared_cohort_incomplete"),
            coded_refusal("prepared_cohort_over_capacity"),
            coded_refusal("scientific_catalogue_changed"),
            coded_refusal("inputs_changed"),
        ),
        **refusal_responses(
            413,
            "The request or Effects read exceeds its bound",
            coded_refusal(_TOO_LARGE),
            coded_refusal("prepared_payload_too_large"),
        ),
        **refusal_responses(
            428, "The experiment ETag is missing", coded_refusal("precondition_required")
        ),
    },
)
@limiter.limit(DATA_LIMIT)
def put_analysis_plan(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: AnalysisPlanRevise,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
    slot: PreparationSlot = Depends(deferred_preparation_slot),
) -> CommandReceiptRead:
    """Revise the analysis plan at the expected experiment revision."""
    outcome = run_prepared_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="experiment.analysis_plan.revise",
            idempotency_key=key,
            path={"experiment_id": str(experiment_id)},
            body=command_body(body),
            precondition=if_match,
        ),
        slot,
        prepare=lambda: prepare_revision_effects(
            db.get_bind(), actor, experiment_id, body, if_match, admit=slot.acquire
        ),
        handler=lambda context, prepared: revise_analysis_plan(
            db,
            context,
            experiment_id,
            lambda experiment, scope: capture_revision_effects(db, experiment, scope, prepared),
        ),
        check_visibility=lambda: visible_experiment(db, active_workspace(actor).id, experiment_id),
        minimum_role="scientist",
        capability=None,
    )
    return experiment_receipt_response(response, outcome)
