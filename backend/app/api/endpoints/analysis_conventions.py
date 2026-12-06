"""Signed-in reads of the organization's analysis conventions."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.refusals import coded_refusal, refusal_responses
from app.core.auth import require_auth
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import NotVisible
from app.models.analysis_conventions import AnalysisConventionVersion
from app.schemas.analysis_conventions import AnalysisConventionVersionRead

router = APIRouter(prefix="/analysis-conventions", dependencies=[Depends(require_auth)])


@router.get("")
@limiter.limit(DATA_LIMIT)
def get_current_analysis_conventions(
    request: Request, db: Session = Depends(get_db)
) -> AnalysisConventionVersionRead:
    """Get the highest analysis convention version."""
    row = db.scalars(
        select(AnalysisConventionVersion)
        .order_by(AnalysisConventionVersion.version.desc())
        .limit(1)
    ).one()
    return AnalysisConventionVersionRead.model_validate(row, from_attributes=True)


@router.get(
    "/{version}",
    responses=refusal_responses(
        404, "No such analysis convention version", coded_refusal("not_found")
    ),
)
@limiter.limit(DATA_LIMIT)
def get_analysis_convention_version(
    request: Request, version: int, db: Session = Depends(get_db)
) -> AnalysisConventionVersionRead:
    """Get an analysis convention version by number."""
    row = db.scalar(
        select(AnalysisConventionVersion).where(AnalysisConventionVersion.version == version)
    )
    if row is None:
        raise NotVisible()
    return AnalysisConventionVersionRead.model_validate(row, from_attributes=True)
