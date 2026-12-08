"""Read a prediction from an experiment's current Effects fit."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import private_refusals
from app.api.refusals import TEXT, coded_refusal, refusal_responses, validation_responses
from app.core.authorization import active_workspace, require_workspace_viewer
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_scientific_db
from app.kernel.wire import NO_STORE
from app.schemas.auth import Principal
from app.schemas.prepared_study import PreparedSelection
from app.schemas.study_effects_prediction import EffectsPredictionRead
from app.services.study_effects_inputs import fit_effects, load_effects_inputs, predict_effects

router = APIRouter()


@router.get(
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
        **validation_responses(
            coded_refusal("setting_incomplete", message=TEXT),
            coded_refusal("level_not_designed", message=TEXT, factor=TEXT, level=TEXT),
            coded_refusal("block_unknown", message=TEXT, block=TEXT),
            coded_refusal("invalid_numeric_setting", message=TEXT, factor=TEXT),
            coded_refusal("prediction_out_of_bounds", message=TEXT),
        ),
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
    db: Session = Depends(get_scientific_db),
) -> EffectsPredictionRead:
    """Predict one response at the supplied factor values."""
    response.headers.update(NO_STORE)
    with private_refusals():
        inputs = load_effects_inputs(
            db,
            active_workspace(actor).id,
            experiment_id,
            PreparedSelection(response_ids=[response_id]),
        )
        return predict_effects(fit_effects(inputs), inputs, response_id, setting, block)
