"""Exact retained outcome history of one response and the diff of two executions."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.admission import get_scientific_db
from app.api.command_routes import batch_validation_route
from app.auth import (
    active_workspace,
    get_authorization_context,
    require_workspace_viewer,
)
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.kernel.wire import NO_STORE
from app.schemas.auth import Principal
from app.schemas.response_history import ResponseHistoryDiff, ResponseHistoryPage
from app.services.response_history import (
    check_history_visibility,
    read_response_diff,
    read_response_history,
)

router = APIRouter(route_class=batch_validation_route("response_validation_failed"))


def _history_visibility(
    experiment_id: UUID,
    response_id: UUID,
    run_id: UUID,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> None:
    try:
        check_history_visibility(db, active_workspace(actor).id, experiment_id, response_id, run_id)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **NO_STORE}
        raise


@router.get(
    "/experiments/{experiment_id}/responses/{response_id}/history",
    response_model=ResponseHistoryPage,
    operation_id="get_experiment_response_history",
    dependencies=[Depends(_history_visibility), Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_response_history(
    request: Request,
    response: Response,
    experiment_id: UUID,
    response_id: UUID,
    run_id: UUID,
    limit: int = Query(20, ge=1, le=100),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> ResponseHistoryPage:
    """Read exact retained outcomes without touching input files or current scientific data."""
    response.headers.update(NO_STORE)
    return read_response_history(
        db,
        active_workspace(actor).id,
        experiment_id,
        response_id,
        run_id,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/experiments/{experiment_id}/responses/{response_id}/diff",
    response_model=ResponseHistoryDiff,
    operation_id="get_experiment_response_diff",
    dependencies=[Depends(_history_visibility), Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_response_diff(
    request: Request,
    response: Response,
    experiment_id: UUID,
    response_id: UUID,
    run_id: UUID,
    from_execution_id: UUID,
    to_execution_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> ResponseHistoryDiff:
    """Compare two exact scoped executions with scientific fields and runtime metadata separate."""
    response.headers.update(NO_STORE)
    try:
        return read_response_diff(
            db,
            active_workspace(actor).id,
            experiment_id,
            response_id,
            run_id,
            from_execution_id=from_execution_id,
            to_execution_id=to_execution_id,
        )
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **NO_STORE}
        raise
