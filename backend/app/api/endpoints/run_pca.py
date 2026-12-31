from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.admission import demo_preparation, get_scientific_db
from app.auth import require_workspace_viewer
from app.core.rate_limit import DATA_LIMIT, limiter
from app.schemas.auth import Principal
from app.schemas.comparison_pca import PcaRequest, PcaResponse
from app.services.comparison_pca import compare_pca

router = APIRouter()


@router.post(
    "/runs/compare/pca",
    response_model=PcaResponse,
    dependencies=[Depends(require_workspace_viewer), Depends(demo_preparation)],
)
@limiter.limit(DATA_LIMIT)
def run_pca(
    request: Request,
    selection: PcaRequest,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> PcaResponse:
    """List the cohort's available variables or compare runs by principal components."""
    return compare_pca(db, actor, selection)
