"""The unstored growth suggestion of one run."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.admission import get_scientific_db
from app.api.command_routes import no_store_route
from app.api.refusals import coded_refusal, coded_validation_responses, refusal_responses
from app.auth import require_workspace_viewer
from app.core.quality import SelectableQuality
from app.core.rate_limit import DATA_LIMIT, limiter
from app.schemas.auth import Principal
from app.schemas.growth_suggestion import GrowthSuggestionRead
from app.services.growth_suggestion_read import read_growth_suggestion

_QUALITIES: dict[str, tuple[SelectableQuality, ...]] = {
    "good": ("good",),
    "good,suspect": ("good", "suspect"),
}

router = APIRouter(route_class=no_store_route("invalid_growth_suggestion_request"))


@router.get(
    "/runs/{run_id}/growth-suggestion",
    response_model=GrowthSuggestionRead,
    operation_id="get_run_growth_suggestion",
    dependencies=[Depends(require_workspace_viewer)],
    responses={
        **refusal_responses(
            404,
            "No such run in the active workspace, or the named metric holds no usable number on it",
            coded_refusal("not_found"),
            coded_refusal("metric_not_found"),
        ),
        **coded_validation_responses("invalid_growth_suggestion_request"),
    },
)
@limiter.limit(DATA_LIMIT)
def get_growth_suggestion(
    request: Request,
    run_id: UUID,
    metric_id: UUID | None = None,
    quality: Literal["good", "good,suspect"] = "good",
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> GrowthSuggestionRead:
    """Suggest an exponential growth window and its ``rate:v1`` rate; nothing is stored."""
    return read_growth_suggestion(
        db, actor, run_id, metric_id=metric_id, qualities=_QUALITIES[quality]
    )
