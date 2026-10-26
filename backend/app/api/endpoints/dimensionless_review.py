"""Workspace-admin review of source observations reported without units."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.authorization import (
    require_workspace_admin,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import Refusal
from app.models.domain import Run
from app.schemas.auth import Principal
from app.schemas.metric_mappings import (
    DimensionlessReviewAvailability,
    DimensionlessReviewConfirm,
    DimensionlessReviewPreview,
    DimensionlessReviewResult,
)
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandBusyError
from app.services.dimensionless_review import (
    UnitlessReviewRefused,
    confirm_dimensionless_review,
    prepare_dimensionless_review,
    unitless_reviewable_metric_ids,
)

router = APIRouter(dependencies=[Depends(require_auth)])


def _unit_review_run(db: Session, run_id: UUID, principal: Principal) -> Run:
    run = (scope_workspace_query(db.query(Run), Run.workspace_id, principal)
           .filter(Run.id == run_id).first())
    if run is None:
        raise workspace_not_found()
    db.execute(text("SET LOCAL statement_timeout = '20s'"))
    db.execute(text("SET LOCAL lock_timeout = '3s'"))
    return run


def _review_refusal(exc: ValueError | TimeoutError) -> Refusal:
    if isinstance(exc, TimeoutError):
        return CommandBusyError(str(exc))
    return UnitlessReviewRefused("unitless_review_refused", str(exc))


@router.get(
    "/runs/{run_id}/dimensionless-review", response_model=DimensionlessReviewAvailability,
)
@limiter.limit(DATA_LIMIT)
def list_dimensionless_review_metrics(
    request: Request, run_id: UUID,
    principal: Principal = Depends(require_workspace_viewer), db: Session = Depends(get_db),
):
    """List the metrics whose missing source units an admin may confirm on this run."""
    _unit_review_run(db, run_id, principal)
    return DimensionlessReviewAvailability(metric_ids=unitless_reviewable_metric_ids(db))


@router.get(
    "/runs/{run_id}/dimensionless-review/{metric_id}", response_model=DimensionlessReviewPreview,
)
@limiter.limit(DATA_LIMIT)
def preview_dimensionless_review(
    request: Request, run_id: UUID, metric_id: UUID,
    principal: Principal = Depends(require_workspace_admin), db: Session = Depends(get_db),
):
    """Show the bounded source evidence that an admin may explicitly confirm as unitless."""
    run = _unit_review_run(db, run_id, principal)
    try:
        _, batch, digest, _, sources = prepare_dimensionless_review(db, run, metric_id)
    except (ValueError, TimeoutError) as exc:
        raise _review_refusal(exc) from exc
    return DimensionlessReviewPreview(
        manifest_digest=digest, observation_count=len(batch.observations), sources=sources,
    )


@router.post(
    "/runs/{run_id}/dimensionless-review/{metric_id}", response_model=DimensionlessReviewResult,
)
@limiter.limit(WRITE_LIMIT)
def post_dimensionless_review(
    request: Request, run_id: UUID, metric_id: UUID, payload: DimensionlessReviewConfirm,
    principal: Principal = Depends(require_workspace_admin), db: Session = Depends(get_db),
):
    """Confirm only the displayed generation, preserving values and quality decisions."""
    run = _unit_review_run(db, run_id, principal)
    try:
        result = confirm_dimensionless_review(
            db, run, metric_id, digest=payload.manifest_digest,
            ctx=AuditContext.from_request(request, principal),
        )
    except (ValueError, TimeoutError) as exc:
        db.rollback()
        raise _review_refusal(exc) from exc
    db.commit()
    return DimensionlessReviewResult(**{
        key: result[key] for key in ("data_revision", "changed_observations")
    })
