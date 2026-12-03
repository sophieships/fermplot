"""A run's declared solutions and the species they hold."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.authorization import active_workspace, require_workspace_viewer
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.run_solutions import RunSolutionsResponse
from app.services.run_solutions import read_solutions

router = APIRouter(dependencies=[Depends(require_auth)])

_NOT_FOUND: dict[int | str, dict[str, object]] = {
    404: {"description": "No run in the active workspace has this id"}
}


@router.get(
    "/runs/{run_id}/solutions",
    response_model=RunSolutionsResponse,
    responses=_NOT_FOUND,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_solutions(
    request: Request,
    run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> RunSolutionsResponse:
    """Return the run's declared solutions and the strengths each holds."""
    return read_solutions(db, active_workspace(actor).id, run_id)
