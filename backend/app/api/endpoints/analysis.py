"""Endpoints for persisted analysis runs."""

from typing import NamedTuple, overload
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.engine import Row
from sqlalchemy.orm import Query as DbQuery
from sqlalchemy.orm import Session

from app.core.authorization import (
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    Experiment,
    ExperimentResponseDefinition,
    ResponseJob,
    ScientificInputManifest,
)
from app.schemas.analysis_results import (
    AnalysisResultRead,
    AnalysisRunListResponse,
    AnalysisRunRead,
    AnalysisStudyResponseRead,
)
from app.schemas.auth import Principal

router = APIRouter()

_EXECUTION_ORDER = (AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
_RESPONSE_EXECUTION = and_(
    ResponseJob.analysis_run_id == AnalysisRun.id,
    ResponseJob.workspace_id == AnalysisRun.workspace_id,
    ResponseJob.run_id == AnalysisRun.run_id,
)


class _RetainedLabels(NamedTuple):
    metric_code: str | None
    metric_name: str | None
    output_unit: str | None
    study_response: AnalysisStudyResponseRead | None


def _retained_labels(db: Session, runs: list[AnalysisRun]) -> dict[UUID, _RetainedLabels]:
    ids = [run.id for run in runs if run.input_manifest_id is not None]
    if not ids:
        return {}
    context = ScientificInputManifest.context
    rows = db.execute(
        select(
            AnalysisRun.id,
            context["metric"]["code"].astext,
            context["metric"]["name"].astext,
            context["spec"]["output"]["unit_id"].astext,
            context["units"],
            Experiment.id,
            Experiment.name,
            ExperimentResponseDefinition.id,
            ExperimentResponseDefinition.label,
        )
        .select_from(AnalysisRun)
        .join(
            ScientificInputManifest,
            and_(
                ScientificInputManifest.id == AnalysisRun.input_manifest_id,
                ScientificInputManifest.workspace_id == AnalysisRun.workspace_id,
            ),
        )
        .outerjoin(ResponseJob, _RESPONSE_EXECUTION)
        .outerjoin(
            Experiment,
            and_(
                Experiment.id == ResponseJob.experiment_id,
                Experiment.workspace_id == ResponseJob.workspace_id,
            ),
        )
        .outerjoin(
            ExperimentResponseDefinition,
            and_(
                ExperimentResponseDefinition.id == ResponseJob.response_id,
                ExperimentResponseDefinition.experiment_id == Experiment.id,
                ExperimentResponseDefinition.workspace_id == Experiment.workspace_id,
            ),
        )
        .where(AnalysisRun.id.in_(ids))
    )
    labels = {}
    for run_id, code, name, unit_id, units, experiment_id, study, response_id, response in rows:
        unit = next((unit["symbol"] for unit in units or () if unit["id"] == unit_id), None)
        study_response = (
            AnalysisStudyResponseRead(
                experiment_id=experiment_id,
                experiment_name=study,
                response_id=response_id,
                response_label=response,
            )
            if response_id is not None
            else None
        )
        labels[run_id] = _RetainedLabels(code, name, unit, study_response)
    return labels


def _analysis_result_read(
    result: AnalysisResult, labels: _RetainedLabels | None
) -> AnalysisResultRead:
    scalar_outputs = result.scalar_outputs
    if labels is not None and labels.output_unit not in (None, "") and scalar_outputs is not None:
        scalar_outputs = {**scalar_outputs, "unit": labels.output_unit}
    return AnalysisResultRead(
        id=result.id,
        analysis_run_id=result.analysis_run_id,
        result_type=result.result_type,
        measurement_type_id=result.measurement_type_id,
        variable_code=result.variable_code or (labels.metric_code if labels else None),
        variable_display_name=result.variable_display_name
        or (labels.metric_name if labels else None),
        scalar_outputs=scalar_outputs,
        series_outputs=result.series_outputs,
        window_outputs=result.window_outputs,
        warnings=result.warnings,
        created_at=result.created_at,
    )


def _analysis_run_read(
    analysis_run: AnalysisRun, labels: _RetainedLabels | None, older_count: int = 0
) -> AnalysisRunRead:
    return AnalysisRunRead(
        id=analysis_run.id,
        run_id=analysis_run.run_id,
        analysis_type=analysis_run.analysis_type,
        method_version=analysis_run.method_version,
        parameters=analysis_run.parameters,
        input_query=analysis_run.input_query,
        quality_filter=analysis_run.quality_filter,
        warnings=analysis_run.warnings,
        status=analysis_run.status,
        created_at=analysis_run.created_at,
        created_by=analysis_run.created_by,
        study_response=labels.study_response if labels else None,
        older_execution_count=older_count,
        results=[_analysis_result_read(result, labels) for result in analysis_run.results],
    )


@overload
def _response_history_query(
    query: DbQuery[AnalysisRun], older_than: UUID
) -> DbQuery[AnalysisRun]: ...


@overload
def _response_history_query(
    query: DbQuery[AnalysisRun], older_than: None
) -> DbQuery[Row[tuple[AnalysisRun, int]]]: ...


def _response_history_query(
    query: DbQuery[AnalysisRun], older_than: UUID | None
) -> DbQuery[AnalysisRun] | DbQuery[Row[tuple[AnalysisRun, int]]]:
    partition = (AnalysisRun.run_id, ResponseJob.response_id)
    ranked = (
        query.outerjoin(ResponseJob, _RESPONSE_EXECUTION)
        .with_entities(
            AnalysisRun.id,
            AnalysisRun.run_id,
            ResponseJob.response_id,
            func.row_number().over(partition_by=partition, order_by=_EXECUTION_ORDER).label("rank"),
            func.count().over(partition_by=partition).label("execution_count"),
        )
        .cte()
    )
    query = query.join(ranked, ranked.c.id == AnalysisRun.id)
    if older_than is not None:
        anchor = ranked.alias()
        return query.join(
            anchor,
            and_(
                anchor.c.id == older_than,
                anchor.c.run_id == ranked.c.run_id,
                anchor.c.response_id == ranked.c.response_id,
                ranked.c.rank > anchor.c.rank,
            ),
        )
    return query.filter(or_(ranked.c.response_id.is_(None), ranked.c.rank == 1)).add_columns(
        case((ranked.c.response_id.is_not(None), ranked.c.execution_count - 1), else_=0)
    )


@router.get(
    "/analysis-runs",
    response_model=AnalysisRunListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_analysis_runs(
    request: Request,
    run_id: UUID | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    group_responses: bool = False,
    older_than: UUID | None = None,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> AnalysisRunListResponse:
    """List persisted analysis runs, optionally filtered by run."""
    query = scope_workspace_query(
        db.query(AnalysisRun),
        AnalysisRun.workspace_id,
        actor,
    )
    if run_id is not None:
        query = query.filter(AnalysisRun.run_id == run_id)
    if group_responses and older_than is None:
        grouped = _response_history_query(query, None)
        total = grouped.count()
        page = grouped.order_by(*_EXECUTION_ORDER).offset(offset).limit(limit).all()
        runs = [run for run, _count in page]
        counts = {run.id: count for run, count in page}
    else:
        if older_than is not None:
            query = _response_history_query(query, older_than)
        total = query.count()
        runs = query.order_by(*_EXECUTION_ORDER).offset(offset).limit(limit).all()
        counts = {}
    labels = _retained_labels(db, runs)
    return AnalysisRunListResponse(
        analysis_runs=[
            _analysis_run_read(run, labels.get(run.id), counts.get(run.id, 0)) for run in runs
        ],
        total=total,
        limit=limit,
        offset=offset,
        has_more=offset + len(runs) < total,
    )


@router.get(
    "/analysis-runs/{analysis_run_id}",
    response_model=AnalysisRunRead,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_analysis_run(
    request: Request,
    analysis_run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> AnalysisRunRead:
    """Get one persisted analysis run."""
    analysis_run = (
        scope_workspace_query(
            db.query(AnalysisRun),
            AnalysisRun.workspace_id,
            actor,
        )
        .filter(AnalysisRun.id == analysis_run_id)
        .first()
    )
    if analysis_run is None:
        raise workspace_not_found()
    return _analysis_run_read(
        analysis_run, _retained_labels(db, [analysis_run]).get(analysis_run.id)
    )
