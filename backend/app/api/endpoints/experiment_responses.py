"""Response definition authoring, explicit recompute admission and durable job control."""

import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.command_routes import (
    batch_validation_route,
    command_receipt,
    private_refusals,
    run_scoped_command,
)
from app.api.experiment_commands import experiment_command_response, experiment_read_headers
from app.api.refusals import coded_refusal, coded_validation_responses, refusal_responses
from app.core.authorization import (
    active_workspace,
    get_authorization_context,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.commands import apply_receipt_headers, require_idempotency_key
from app.kernel.wire import NO_STORE
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.core.response_job_status import ResponseJobState
from app.db.database import get_db, get_scientific_db
from app.models.domain import (
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
    Job,
    ResponseJob,
)
from app.schemas.auth import Principal
from app.schemas.experiment_responses import (
    JobCommandReceiptRead,
    JobCommandResultRead,
    RecomputeRequest,
    RefreshRequest,
    ResponseBatch,
    ResponseDefinitionRead,
    ResponseJobListResponse,
    ResponseJobRead,
    ResponseJobResultRead,
    ResponseListResponse,
    SpecVersionRead,
)
from app.schemas.experiments import CommandReceiptRead
from app.schemas.prepared_study import matrix_query_controls, PreparedSelection, PreparedStudy
from app.schemas.response_history import ResponseHistoryPage, ResponseHistoryDiff
from app.services.response_history import (
    check_history_visibility, read_response_history, read_response_diff,
)
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.command_receipts import CommandOutcome, CommandRequest


from app.schemas.study_effects import StudyEffectsRead
from app.schemas.study_summary import PreparedSummary, SummaryOptions
from app.schemas.experiment_design import ConditionKindInput
from app.services.experiment_responses import (
    check_response_visibility, edit_responses, latest_spec_versions,
)
from app.services.experiments import visible_experiment
from app.services.prepared_study import read_study_matrix
from app.services.study_effects_read import read_study_effects
from app.services.study_summary import read_study_summary
from app.services.response_jobs import (
    admit_recompute,
    admit_refresh,
    cancel_job,
    check_recompute_visibility,
    job_etag,
    visible_job,
)


router = APIRouter(route_class=batch_validation_route(
    "response_validation_failed",
    union_members=frozenset({"ResponseUpsert", "RetireDesignItem"}),
))


def _response_visibility(
    experiment_id: UUID,
    body: ResponseBatch,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    check_response_visibility(
        db,
        active_workspace(actor).id,
        experiment_id,
        body.model_dump(mode="json", exclude_unset=True),
    )


def _recompute_visibility(
    experiment_id: UUID,
    body: RecomputeRequest,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    check_recompute_visibility(
        db, active_workspace(actor).id, experiment_id, body.model_dump(mode="json")
    )



def _refresh_visibility(
    experiment_id: UUID,
    body: RefreshRequest,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    check_recompute_visibility(
        db, active_workspace(actor).id, experiment_id, body.model_dump(mode="json"),
    )


def _job_visibility(
    job_id: UUID,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    visible_job(db, active_workspace(actor).id, job_id)


def _response_read(
    row: ExperimentResponseDefinition, version: ExperimentResponseSpecVersion
) -> ResponseDefinitionRead:
    decimal = lambda value: None if value is None else format(value, "f")  # noqa: E731
    return ResponseDefinitionRead(
        id=row.id,
        label=row.label,
        position=row.position,
        objective=row.objective,
        target_value=decimal(row.target_value),
        range_low=decimal(row.range_low),
        range_high=decimal(row.range_high),
        is_primary=row.is_primary,
        analysis_scale=row.analysis_scale,
        retired_at=row.retired_at,
        active_spec=SpecVersionRead(
            id=version.id,
            version=version.version,
            spec=ScientificSpecV1.model_validate_json(json.dumps(version.spec)),
            spec_digest=version.spec_digest,
            method=version.method,
            metric_id=version.metric_id,
            output_unit_id=version.output_unit_id,
            output_dimensionless=version.output_dimensionless,
            created_at=version.created_at,
        ),
    )


@router.get(
    "/experiments/{experiment_id}/responses",
    response_model=ResponseListResponse,
    operation_id="list_experiment_responses",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_responses(
    request: Request,
    response: Response,
    experiment_id: UUID,
    include_retired: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
):
    """Read a bounded snapshot of responses with their active immutable spec versions."""
    workspace_id = experiment_read_headers(db, actor, experiment_id, response)
    query = db.query(ExperimentResponseDefinition).filter(
        ExperimentResponseDefinition.workspace_id == workspace_id,
        ExperimentResponseDefinition.experiment_id == experiment_id,
    )
    if not include_retired:
        query = query.filter(ExperimentResponseDefinition.retired_at.is_(None))
    total = query.count()
    rows = (
        query.order_by(ExperimentResponseDefinition.position, ExperimentResponseDefinition.id)
        .offset(offset)
        .limit(limit)
        .all()
    )
    versions = {
        version.response_id: version
        for version in db.scalars(latest_spec_versions([row.id for row in rows]))
    }
    return ResponseListResponse(
        responses=[_response_read(row, versions[row.id]) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.put(
    "/experiments/{experiment_id}/responses",
    response_model=CommandReceiptRead,
    operation_id="edit_experiment_responses",
    dependencies=[Depends(_response_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def put_responses(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: ResponseBatch,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Upsert or retire responses atomically; a changed spec creates an immutable version."""
    values = body.model_dump(mode="json", exclude_unset=True)
    return experiment_command_response(
        request,
        response,
        db,
        actor,
        CommandRequest(
            operation="experiment.responses.write",
            idempotency_key=key,
            path={"experiment_id": str(experiment_id)},
            body=values,
            precondition=if_match,
        ),
        experiment_id,
        handler=lambda context: edit_responses(db, context, experiment_id),
        design_visibility=lambda: check_response_visibility(
            db, active_workspace(actor).id, experiment_id, values
        ),
        capability="responses",
    )


def _job_receipt(response: Response, outcome: CommandOutcome) -> JobCommandReceiptRead:
    receipt = outcome.receipt
    apply_receipt_headers(response, receipt, replayed=outcome.replayed)
    revision = receipt.result_record_revision
    revision = None if revision is None else str(revision)
    if receipt.result_kind == "response_job":
        result = JobCommandResultRead(
            kind="response_job", id=receipt.result_id, control_revision=revision
        )
    else:
        result = JobCommandResultRead(
            kind="response_job_batch",
            id=receipt.result_id,
            record_revision=revision,
            context_revision=str(receipt.result_context_revision),
        )
    return command_receipt(receipt, JobCommandReceiptRead, result=result)


@router.post(
    "/experiments/{experiment_id}/responses/recompute",
    response_model=JobCommandReceiptRead,
    operation_id="recompute_experiment_responses",
    status_code=202,
    dependencies=[Depends(_recompute_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def post_recompute(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: RecomputeRequest,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Queue one job per selected pair without a live matching job, or refuse the whole request."""
    values = body.model_dump(mode="json")
    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="experiment.responses.recompute",
            idempotency_key=key,
            path={"experiment_id": str(experiment_id)},
            body=values,
            precondition=if_match,
        ),
        handler=lambda context: admit_recompute(db, context, experiment_id),
        check_visibility=lambda: check_recompute_visibility(
            db, active_workspace(actor).id, experiment_id, values
        ),
        minimum_role="scientist",
        capability="responses",
    )
    return _job_receipt(response, outcome)



@router.post(
    "/experiments/{experiment_id}/responses/refresh",
    response_model=JobCommandReceiptRead,
    operation_id="refresh_experiment_responses",
    status_code=202,
    dependencies=[Depends(_refresh_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def post_refresh(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: RefreshRequest,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Queue only needed selected dependencies, without replacing authority or failed evidence."""
    values = body.model_dump(mode="json")
    outcome = run_scoped_command(
        request, db, actor,
        CommandRequest(
            operation="experiment.responses.refresh", idempotency_key=key,
            path={"experiment_id": str(experiment_id)}, body=values, precondition=if_match,
        ),
        handler=lambda context: admit_refresh(db, context, experiment_id),
        check_visibility=lambda: check_recompute_visibility(
            db, active_workspace(actor).id, experiment_id, values,
        ),
        minimum_role="scientist", capability="responses",
    )
    return _job_receipt(response, outcome)

def _job_read(subject: ResponseJob, job: Job) -> ResponseJobRead:
    return ResponseJobRead(
        id=subject.id,
        experiment_id=subject.experiment_id,
        batch_id=subject.batch_id,
        run_id=subject.run_id,
        response_id=subject.response_id,
        spec_version_id=subject.spec_version_id,
        state=job.state,
        failure_code=job.error_code,
        failure_detail=job.error_detail,
        attempt_count=job.attempt_count,
        control_revision=str(job.control_revision),
        etag=job_etag(job),
        cancel_requested_at=job.cancel_requested_at,
        created_at=subject.created_at,
        finished_at=job.finished_at,
        result=(
            ResponseJobResultRead(
                analysis_run_id=subject.analysis_run_id,
                analysis_result_id=subject.analysis_result_id,
            )
            if subject.analysis_run_id is not None and subject.analysis_result_id is not None
            else None
        ),
    )


@router.get(
    "/experiments/{experiment_id}/response-jobs",
    response_model=ResponseJobListResponse,
    operation_id="list_experiment_response_jobs",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_response_jobs(
    request: Request,
    response: Response,
    experiment_id: UUID,
    batch_id: UUID | None = None,
    state: ResponseJobState | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
):
    """Rediscover durable job state for a study, newest first, with a complete total."""
    workspace_id = active_workspace(actor).id
    visible_experiment(db, workspace_id, experiment_id)
    response.headers.update(NO_STORE)
    query = select(ResponseJob, Job).join(Job, Job.id == ResponseJob.id).where(
        ResponseJob.workspace_id == workspace_id, ResponseJob.experiment_id == experiment_id
    )
    if batch_id is not None:
        query = query.where(ResponseJob.batch_id == batch_id)
    if state is not None:
        query = query.where(Job.state == state)
    total = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()
    rows = db.execute(
        query.order_by(ResponseJob.created_at.desc(), ResponseJob.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return ResponseJobListResponse(
        jobs=[_job_read(subject, job) for subject, job in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/response-jobs/{job_id}",
    response_model=ResponseJobRead,
    operation_id="get_response_job",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_response_job(
    request: Request,
    response: Response,
    job_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
):
    """Read one job's safe durable state and its control ETag."""
    subject, job = visible_job(db, active_workspace(actor).id, job_id)
    response.headers.update(NO_STORE)
    response.headers["ETag"] = job_etag(job)
    return _job_read(subject, job)


@router.post(
    "/response-jobs/{job_id}/cancel",
    response_model=JobCommandReceiptRead,
    operation_id="cancel_response_job",
    dependencies=[Depends(_job_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def post_cancel(
    request: Request,
    response: Response,
    job_id: UUID,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Cancel a job at its expected control revision; a terminal job is a successful no-op."""
    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="response_job.cancel",
            idempotency_key=key,
            path={"job_id": str(job_id)},
            body={},
            precondition=if_match,
        ),
        handler=lambda context: cancel_job(db, context, job_id),
        check_visibility=lambda: visible_job(db, active_workspace(actor).id, job_id),
        minimum_role="scientist",
        capability=None,
    )
    return _job_receipt(response, outcome)


@router.get(
    "/experiments/{experiment_id}/matrix",
    response_model=PreparedStudy,
    operation_id="get_experiment_matrix",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_experiment_matrix(
    request: Request,
    response: Response,
    experiment_id: UUID,
    run_ids: list[UUID] | None = Query(None, min_length=1, max_length=512),
    reference_run_ids: list[UUID] | None = Query(None, max_length=12),
    response_ids: list[UUID] | None = Query(None, min_length=1, max_length=12),
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    sort_response_id: UUID | None = None,
    direction: Literal["asc", "desc"] = "asc",
    factor_version_ids: str | None = Query(None, max_length=65536),
    condition_kind: Literal["planned", "recorded"] | None = Query(None),
    sort: str | None = Query(None, max_length=512),
    group_by: Literal["treatment"] | None = Query(None),
    value_filter: str | None = Query(None, max_length=512),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
):
    """Read current study context and retained scalars without implicit computation."""
    response.headers.update(NO_STORE)
    try:
        selection = PreparedSelection(
            run_ids=run_ids,
            reference_run_ids=reference_run_ids or [],
            response_ids=response_ids,
            limit=limit,
            offset=offset,
            sort_response_id=sort_response_id,
            direction=direction,
            **matrix_query_controls(factor_version_ids=factor_version_ids,
                                    condition_kind=condition_kind, sort=sort,
                                    group_by=group_by, value_filter=value_filter),
        )
    except ValidationError as exc:
        raise HTTPException(
            422,
            detail={"code": "invalid_matrix_selection"},
            headers=NO_STORE,
        ) from exc
    with private_refusals():
        return read_study_matrix(db, active_workspace(actor).id, experiment_id, selection)


@router.get(
    "/experiments/{experiment_id}/summary",
    response_model=PreparedSummary,
    operation_id="get_experiment_summary",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_experiment_summary(
    request: Request,
    response: Response,
    experiment_id: UUID,
    run_ids: list[UUID] | None = Query(None, min_length=1, max_length=512),
    reference_run_ids: list[UUID] | None = Query(None, max_length=12),
    response_ids: list[UUID] | None = Query(None, min_length=1, max_length=12),
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    factor_id: UUID | None = None,
    second_factor_id: UUID | None = None,
    condition_kind: ConditionKindInput | None = None,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
):
    """Describe complete retained cohorts by block, with explicit objective and factor semantics."""
    response.headers.update(NO_STORE)
    try:
        selection = PreparedSelection(
            run_ids=run_ids, reference_run_ids=reference_run_ids or [],
            response_ids=response_ids, limit=limit, offset=offset,
        )
        options = SummaryOptions(
            factor_id=factor_id, condition_kind=condition_kind, second_factor_id=second_factor_id,
        )
    except ValidationError as exc:
        raise HTTPException(
            422, detail={"code": "invalid_summary_selection"},
            headers=NO_STORE,
        ) from exc
    with private_refusals():
        return read_study_summary(db, active_workspace(actor).id, experiment_id, selection, options)


@router.get(
    "/experiments/{experiment_id}/effects",
    response_model=StudyEffectsRead,
    operation_id="get_experiment_effects",
    dependencies=[Depends(require_workspace_viewer)],
    responses={
        **refusal_responses(
            404, "The study or a selected response is not in the active workspace",
            coded_refusal("not_found"),
        ),
        **refusal_responses(
            409, "The study's cohort cannot be read whole",
            coded_refusal("prepared_cohort_incomplete"),
            coded_refusal("prepared_cohort_over_capacity"),
        ),
        **refusal_responses(
            413, "The effects are over the prepared-payload bound",
            coded_refusal("prepared_payload_too_large"),
        ),
        **coded_validation_responses("invalid_effects_selection"),
    },
)
@limiter.limit(DATA_LIMIT)
def get_experiment_effects(
    request: Request,
    response: Response,
    experiment_id: UUID,
    response_ids: list[UUID] | None = Query(None, min_length=1, max_length=12),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
):
    """Fit the study effects model to each selected response, every active one by default."""
    response.headers.update(NO_STORE)
    try:
        selection = PreparedSelection(response_ids=response_ids)
    except ValidationError as exc:
        raise HTTPException(
            422, detail={"code": "invalid_effects_selection"}, headers=NO_STORE,
        ) from exc
    with private_refusals():
        return read_study_effects(db, active_workspace(actor).id, experiment_id, selection)


def _history_visibility(
    experiment_id: UUID,
    response_id: UUID,
    run_id: UUID,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_scientific_db),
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
    db: Session = Depends(get_scientific_db),
):
    """Read exact retained outcomes without touching input files or current scientific data."""
    response.headers.update(NO_STORE)
    return read_response_history(
        db, active_workspace(actor).id, experiment_id, response_id, run_id,
        limit=limit, offset=offset,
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
    db: Session = Depends(get_scientific_db),
):
    """Compare two exact scoped executions with scientific fields and runtime metadata separate."""
    response.headers.update(NO_STORE)
    try:
        return read_response_diff(
            db, active_workspace(actor).id, experiment_id, response_id, run_id,
            from_execution_id=from_execution_id, to_execution_id=to_execution_id,
        )
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **NO_STORE}
        raise
