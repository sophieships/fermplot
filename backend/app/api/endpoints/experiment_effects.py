"""Read Effects fits and predictions and commit a prediction for a future run."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.admission import PreparationSlot, deferred_preparation_slot, get_scientific_db
from app.api.command_routes import (
    BodyLimit,
    batch_validation_route,
    no_store_route,
    private_refusals,
    run_prepared_command,
)
from app.api.experiment_commands import experiment_read_headers, experiment_receipt_response
from app.api.refusals import (
    INTEGER,
    TEXT,
    coded_refusal,
    coded_validation_responses,
    refusal_responses,
    validation_responses,
)
from app.auth import (
    active_workspace,
    require_idempotency_key,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db, scientific_read_session
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE, versioned_etag
from app.schemas.auth import Principal
from app.schemas.experiment_confirmations import CommitConfirmation, ConfirmationPage
from app.schemas.experiments import CommandReceiptRead
from app.schemas.prepared_study import PreparedSelection
from app.schemas.study_effects import StudyEffectsRead
from app.schemas.study_effects_equipment import (
    EffectsEquipmentRead,
    EquipmentGridRequest,
    EquipmentSettingRequest,
)
from app.schemas.study_effects_prediction import EffectsPredictionRead
from app.services.command_receipts import CommandRequest, command_body
from app.services.confirmation_history import confirmation_history
from app.services.effects.retained import (
    EffectsInputs,
    check_confirmation_visibility,
    check_effects_equipment,
    commit_confirmation,
    fit_effects,
    load_effects_inputs,
    predict_effects,
    prepare_confirmation,
)

router = APIRouter(route_class=batch_validation_route("response_validation_failed"))
_prediction_router = APIRouter()
_confirmation_router = APIRouter(
    prefix="/experiments/{experiment_id}/effects/confirmations",
    route_class=no_store_route(
        "invalid_confirmation_request",
        max_body=BodyLimit(16 * 1024, "confirmation_request_too_large"),
    ),
)
_equipment_router = APIRouter(
    route_class=no_store_route(
        "invalid_equipment_input", max_body=BodyLimit(16 * 1024, "equipment_request_too_large")
    )
)


_SETTING_VALIDATION = validation_responses(
    coded_refusal("setting_incomplete", message=TEXT),
    coded_refusal("level_not_designed", message=TEXT, factor=TEXT, level=TEXT),
    coded_refusal("block_unknown", message=TEXT, block=TEXT),
    coded_refusal("invalid_numeric_setting", message=TEXT, factor=TEXT),
    coded_refusal("prediction_out_of_bounds", message=TEXT),
)


def _load_effects_snapshot(
    db: Session, actor: Principal, experiment_id: UUID, selection: PreparedSelection
) -> EffectsInputs:
    bind = db.get_bind()
    db.close()  # Authorization leaves a transaction open on the request session.
    with scientific_read_session(bind) as snapshot:
        return load_effects_inputs(snapshot, active_workspace(actor).id, experiment_id, selection)


@router.get(
    "/experiments/{experiment_id}/effects",
    response_model=StudyEffectsRead,
    operation_id="get_experiment_effects",
    dependencies=[Depends(require_workspace_viewer)],
    responses={
        **refusal_responses(
            404,
            "The study or a selected response is not in the active workspace",
            coded_refusal("not_found"),
        ),
        **refusal_responses(
            409,
            "The study's cohort cannot be read whole",
            coded_refusal("prepared_cohort_incomplete"),
            coded_refusal("prepared_cohort_over_capacity"),
        ),
        **refusal_responses(
            413,
            "The effects are over the prepared-payload bound",
            coded_refusal("prepared_payload_too_large"),
        ),
        **coded_validation_responses("invalid_effects_selection", message=TEXT),
    },
)
@limiter.limit(DATA_LIMIT)
def get_experiment_effects(
    request: Request,
    response: Response,
    experiment_id: UUID,
    response_ids: list[UUID] | None = Query(None, min_length=1, max_length=12),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> StudyEffectsRead:
    """Fit the study effects model to each selected response, every active one by default."""
    response.headers.update(NO_STORE)
    try:
        selection = PreparedSelection(response_ids=response_ids)
    except ValidationError as exc:
        raise Refusal(
            RefusalKind.INVALID,
            "invalid_effects_selection",
            message="The selection is invalid for this effects read.",
            headers=NO_STORE,
        ) from exc
    with private_refusals():
        inputs = _load_effects_snapshot(db, actor, experiment_id, selection)
        return fit_effects(inputs).effects


@_prediction_router.get(
    "/experiments/{experiment_id}/effects/prediction",
    response_model=EffectsPredictionRead,
    operation_id="get_experiment_effects_prediction",
    dependencies=[Depends(require_workspace_viewer)],
    responses={
        **refusal_responses(
            404, "The experiment or response is not visible", coded_refusal("not_found")
        ),
        **refusal_responses(
            409,
            "The study's cohort cannot be read whole",
            coded_refusal("prepared_cohort_incomplete"),
            coded_refusal("prepared_cohort_over_capacity"),
        ),
        **refusal_responses(
            413,
            "The effects are over the prepared-payload bound",
            coded_refusal("prepared_payload_too_large"),
        ),
        **_SETTING_VALIDATION,
    },
)
@limiter.limit(DATA_LIMIT)
def get_experiment_effects_prediction(
    request: Request,
    response: Response,
    experiment_id: UUID,
    response_id: UUID,
    setting: list[str] = Query(
        default=[], description="One factor UUID and natural value per item, separated by a colon."
    ),
    block: str | None = None,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> EffectsPredictionRead:
    """Predict one response at the supplied factor values."""
    response.headers.update(NO_STORE)
    with private_refusals():
        inputs = _load_effects_snapshot(
            db, actor, experiment_id, PreparedSelection(response_ids=[response_id])
        )
        response.headers["ETag"] = versioned_etag(
            "experiment", experiment_id, int(inputs.study.record_revision)
        )
        return predict_effects(inputs, response_id, setting, block)


@_equipment_router.post(
    "/experiments/{experiment_id}/effects/equipment",
    operation_id="check_experiment_effects_equipment",
    dependencies=[Depends(require_workspace_viewer)],
    responses={
        **refusal_responses(
            404, "The experiment or response is not visible", coded_refusal("not_found")
        ),
        **refusal_responses(
            409,
            "The cohort is incomplete or participating inputs have changed",
            coded_refusal("prepared_cohort_incomplete"),
            coded_refusal("prepared_cohort_over_capacity"),
            coded_refusal("effects_equipment_stale", message=TEXT),
        ),
        **refusal_responses(
            413,
            "The request or prepared study is too large",
            coded_refusal("equipment_request_too_large"),
            coded_refusal("prepared_payload_too_large"),
        ),
        **validation_responses(
            coded_refusal("effects_equipment_unavailable", message=TEXT),
        ),
    },
)
@limiter.limit(DATA_LIMIT)
def check_experiment_effects_equipment(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: EquipmentSettingRequest | EquipmentGridRequest,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> EffectsEquipmentRead:
    """Check physical tolerances at one setting or across equipment increments."""
    inputs = _load_effects_snapshot(
        db, actor, experiment_id, PreparedSelection(response_ids=[body.response_id])
    )
    return check_effects_equipment(inputs, body)


@_confirmation_router.get("", operation_id="list_experiment_confirmations")
@limiter.limit(DATA_LIMIT)
def list_confirmations(
    request: Request,
    response: Response,
    experiment_id: UUID,
    limit: int = Query(10, ge=1, le=10),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> ConfirmationPage:
    """Read saved predictions and compare each with its own bound run."""
    workspace_id = experiment_read_headers(db, actor, experiment_id, response)
    return confirmation_history(db, workspace_id, experiment_id, limit, offset)


@_confirmation_router.post(
    "",
    operation_id="commit_experiment_confirmation",
    responses={
        **refusal_responses(404, "Experiment or response not visible", coded_refusal("not_found")),
        **refusal_responses(
            409,
            "The experiment or prediction is unavailable or has changed",
            coded_refusal("prepared_cohort_incomplete"),
            coded_refusal("prepared_cohort_over_capacity"),
            coded_refusal("experiment_not_editable"),
            coded_refusal("experiment_capacity_exceeded", limit=INTEGER),
            coded_refusal("scientific_catalogue_changed"),
            coded_refusal("inputs_changed"),
            coded_refusal("confirmation_unavailable", reason=TEXT),
        ),
        **refusal_responses(
            412,
            "Stale experiment revision",
            coded_refusal("precondition_failed", current_record_revision=TEXT, etag=TEXT),
        ),
        **refusal_responses(
            413,
            "Request or study too large",
            coded_refusal("confirmation_request_too_large"),
            coded_refusal("prepared_payload_too_large"),
        ),
        **refusal_responses(
            428, "Missing experiment revision", coded_refusal("precondition_required")
        ),
        **_SETTING_VALIDATION,
    },
)
@limiter.limit(DATA_LIMIT)
def post_confirmation(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: CommitConfirmation,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
    slot: PreparationSlot = Depends(deferred_preparation_slot),
) -> CommandReceiptRead:
    """Commit a reviewed named prediction with a new, unbound validation unit."""
    workspace_id = active_workspace(actor).id
    outcome = run_prepared_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="experiment.confirmation.commit",
            idempotency_key=key,
            path={"experiment_id": str(experiment_id)},
            body=command_body(body),
            precondition=if_match,
        ),
        slot,
        prepare=lambda: prepare_confirmation(
            db.get_bind(), workspace_id, experiment_id, body, if_match, slot.acquire
        ),
        handler=lambda context, prepared: commit_confirmation(
            db, context, experiment_id, body, prepared
        ),
        check_visibility=lambda: check_confirmation_visibility(
            db, workspace_id, experiment_id, body
        ),
        minimum_role="scientist",
        capability=None,
    )
    return experiment_receipt_response(response, outcome)


router.include_router(_confirmation_router)
router.include_router(_prediction_router)
router.include_router(_equipment_router)
