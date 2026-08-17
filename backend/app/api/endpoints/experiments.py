"""Read-only endpoints for the experiments runs are grouped under."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.authorization import (
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import Experiment, Run
from app.schemas.auth import Principal
from app.schemas.experiments import (
    ExperimentListResponse,
    ExperimentRead,
    ExperimentStatusFilter,
)
from app.schemas.runs import ARCHIVED_RUN_STATUS

router = APIRouter()


def _run_count_column():
    """Count each experiment's runs as one correlated subquery.

    Matched on both halves of the composite FK (`runs_experiment_id_fkey`) even though the
    id half alone is sufficient today: `experiments.id` is the primary key, so the FK
    already pins a run's workspace to its experiment's. Writing the constraint's full shape
    keeps the count workspace-local if that FK is ever narrowed to one column.

    Archived runs are left out for the same reason run discovery leaves them out
    (`_apply_run_discovery_filters`, #473): this count is rendered next to a link to
    ``/runs?experiment_id=``, so counting a row that list will not show would put a number
    on screen that disagrees with the page it leads to.
    """
    return (
        select(func.count(Run.id))
        .where(
            Run.experiment_id == Experiment.id,
            Run.workspace_id == Experiment.workspace_id,
            Run.status != ARCHIVED_RUN_STATUS,
        )
        .correlate(Experiment)
        .scalar_subquery()
        .label("run_count")
    )


def _experiment_read(experiment: Experiment, run_count: int) -> ExperimentRead:
    return ExperimentRead(
        id=experiment.id,
        name=experiment.name,
        description=experiment.description,
        status=experiment.status,
        run_count=run_count,
        created_at=experiment.created_at,
        updated_at=experiment.updated_at,
    )


@router.get(
    "/experiments",
    response_model=ExperimentListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
async def list_experiments(
    request: Request,
    status: ExperimentStatusFilter | None = Query(None),
    search: str | None = Query(None, min_length=1),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List workspace experiments, newest first, with their run counts."""
    query = scope_workspace_query(db.query(Experiment), Experiment.workspace_id, actor)
    if status is not None:
        query = query.filter(Experiment.status == status)
    if search is not None:
        # Same escaping and same two searched columns as run discovery
        # (`_apply_run_discovery_filters` in `app/api/endpoints/runs.py`): a literal `%` or
        # `_` in a name is a character, not a wildcard.
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        query = query.filter(
            or_(
                Experiment.name.ilike(pattern, escape="\\"),
                Experiment.description.ilike(pattern, escape="\\"),
            )
        )

    # Taken before the per-experiment subquery column is added, so the COUNT never has to
    # carry it. The two queries stay separate for that reason.
    total = query.count()
    rows = (
        query.add_columns(_run_count_column())
        .order_by(Experiment.created_at.desc(), Experiment.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    return ExperimentListResponse(
        experiments=[
            _experiment_read(experiment, run_count) for experiment, run_count in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/experiments/{experiment_id}",
    response_model=ExperimentRead,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
async def get_experiment(
    request: Request,
    experiment_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Get one workspace experiment and its run count."""
    row = (
        scope_workspace_query(db.query(Experiment), Experiment.workspace_id, actor)
        .add_columns(_run_count_column())
        .filter(Experiment.id == experiment_id)
        .first()
    )
    if row is None:
        raise workspace_not_found("Experiment not found")
    experiment, run_count = row
    return _experiment_read(experiment, run_count)
