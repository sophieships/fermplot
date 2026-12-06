"""Authenticated reads of the global analysis choice register."""

from fastapi import APIRouter, Depends, Request

from app.core.analysis_choices import ANALYSIS_CHOICES, FACTS
from app.core.auth import require_auth
from app.core.rate_limit import DATA_LIMIT, limiter
from app.schemas.analysis_choices import CHOICE_LABELS, AnalysisChoicesRead

router = APIRouter()


@router.get(
    "/analysis-choices",
    response_model=AnalysisChoicesRead,
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def list_analysis_choices(request: Request) -> AnalysisChoicesRead:
    """Return the global analysis choice register and its fact vocabulary."""
    return AnalysisChoicesRead.model_validate(
        {"choices": ANALYSIS_CHOICES, "facts": FACTS, "labels": CHOICE_LABELS}
    )
