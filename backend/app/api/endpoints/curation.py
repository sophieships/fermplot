"""Curation endpoints backed by the canonical correction service."""

from __future__ import annotations

from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.command_routes import command_receipt, run_scoped_command
from app.api.endpoints.data import curation_rows_query
from app.api.ingestion_queue import refuse_active_generation, run_queue_command
from app.api.refusals import coded_validation_responses
from app.core.authorization import (
    active_workspace,
    require_workspace_scientist,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.commands import apply_receipt_headers, require_idempotency_key
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import (
    AuditAction,
    CurationAction,
    IngestionJob,
    Measurement,
    MeasurementType,
    MetricMapping,
    Run,
    TargetType,
)
from app.services.audit import log_event
from app.schemas.auth import Principal
from app.schemas.curation import (
    CurationActionListResponse,
    CurationActionResponse,
    CurationJobReceiptRead,
    CurationJobResultRead,
    CurationMetric,
    CurationMetricListResponse,
    CurationMutationResponse,
    DataSourceColumnMetricRemapRequest,
    DeviationNoteRequest,
    EditValueRequest,
    MeasurementSelectionRequest,
    MetricRemapRequest,
    ReverseActionRequest,
)
from app.services.command_receipts import (
    CommandContext,
    CommandOutcome,
    CommandRequest,
    CommandResult,
)
from app.services.correction_service import CorrectionService
from app.services.curation.remap_handler import RemapTarget
from app.services.run_data_revisions import RunDataRevision, bump_run_data_revisions
from app.services.run_temporal_boundaries import refresh_run_temporal_boundaries

router = APIRouter()


def _correction_service(
    db: Session,
    actor: Principal,
) -> CorrectionService:
    return CorrectionService(db, workspace_id=active_workspace(actor).id)


def _action_response(action: CurationAction) -> CurationActionResponse:
    """Build the public response shape for one curation action."""
    affected_ids = [
        UUID(str(measurement_id)) for measurement_id in (action.affected_measurement_ids or [])
    ]
    return CurationActionResponse(
        id=action.id,
        action_type=action.action_type,
        status=action.status,
        actor=action.actor,
        reason=action.reason,
        note=action.note,
        affected_count=len(affected_ids),
        affected_measurement_ids=affected_ids,
        target_identity=action.target_identity,
        selection_query=action.selection_query,
        before_state=action.before_state,
        after_state=action.after_state,
        audit_target_metadata=action.audit_target_metadata,
        reversed_action_id=action.reversed_action_id,
        reversed_by_action_id=action.reversed_by_action_id,
        created_at=action.created_at,
        updated_at=action.updated_at,
    )


def _changed_run_ids(action: CurationAction) -> list[UUID]:
    metadata = action.audit_target_metadata or {}
    raw_run_ids = metadata.get("changed_run_ids")
    if raw_run_ids is None:
        raw_run_ids = metadata.get("run_ids", [])
    return [UUID(str(run_id)) for run_id in raw_run_ids]


def _mutation_response(db: Session, action: CurationAction) -> CurationMutationResponse:
    """Pair a correction with only the runs whose scientific state changed."""
    run_ids = _changed_run_ids(action)
    revisions = bump_run_data_revisions(
        db,
        workspace_id=action.workspace_id,
        run_ids=run_ids,
    )
    for run in db.query(Run).filter(Run.id.in_(run_ids)):
        refresh_run_temporal_boundaries(db, run)
    return CurationMutationResponse(
        **_action_response(action).model_dump(),
        run_data_revisions=list(revisions),
    )


def _replayed_response(db: Session, action_id: UUID) -> CurationMutationResponse:
    """Answer a replayed correction as it now stands, with its runs' current revisions."""
    action = db.get(CurationAction, action_id)
    run_ids = _changed_run_ids(action)
    rows = db.query(Run.id, Run.data_revision).filter(Run.id.in_(run_ids)).all()
    return CurationMutationResponse(
        **_action_response(action).model_dump(),
        run_data_revisions=[
            RunDataRevision(run_id=run_id, data_revision=revision)
            for run_id, revision in sorted(rows, key=lambda row: row[0].int)
        ],
    )


def _run_curation_command(
    request: Request,
    response: Response,
    db: Session,
    actor: Principal,
    key: str,
    operation: str,
    payload: BaseModel,
    write: Callable[[CommandContext], CurationActionResponse],
    *,
    path: dict[str, str] | None = None,
) -> CurationActionResponse:
    """Stage one correction under the scoped command's lock, live authority and receipt."""
    written: list[CurationActionResponse] = []

    def handler(context: CommandContext) -> CommandResult:
        written.append(write(context))
        return CommandResult(200, "curation_action", written[0].id, None, None)

    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation=operation,
            idempotency_key=key,
            path=path or {},
            body=payload.model_dump(mode="json"),
        ),
        handler=handler,
        check_visibility=lambda: None,
        minimum_role="scientist",
        capability=None,
    )
    return _curation_answer(db, response, outcome, written)


def _curation_answer(
    db: Session,
    response: Response,
    outcome: CommandOutcome,
    written: list[CurationActionResponse],
) -> CurationActionResponse:
    """Answer a committed correction, or a replayed one as it now stands."""
    apply_receipt_headers(response, outcome.receipt, replayed=outcome.replayed)
    if outcome.replayed:
        return _replayed_response(db, outcome.receipt.result_id)
    return written[0]


def _queued_job(
    db: Session, context: CommandContext, job: IngestionJob, kind: str
) -> CommandResult:
    """Stage the strict audit row of a queued remap job and name it on the receipt."""
    log_event(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.INGESTION_JOB,
        target_id=str(job.id),
        after={"data_source_id": str(job.data_source_id), "kind": kind, "status": job.status},
        workspace_id=context.workspace_id,
        strict=True,
    )
    return CommandResult(202, "ingestion_job", job.id, None, None)


def _job_receipt(response: Response, outcome: CommandOutcome) -> CurationJobReceiptRead:
    """Answer the receipt of a queued remap job, which its ingestion resource reports on."""
    receipt = outcome.receipt
    apply_receipt_headers(
        response,
        receipt,
        replayed=outcome.replayed,
        location=f"/api/ingestions/{receipt.result_id}",
    )
    return command_receipt(
        receipt,
        CurationJobReceiptRead,
        result=CurationJobResultRead(kind=receipt.result_kind, id=receipt.result_id),
    )


def _remap_command(
    request: Request,
    response: Response,
    db: Session,
    actor: Principal,
    key: str,
    operation: str,
    payload: MetricRemapRequest,
    *,
    path: dict[str, str],
    load: Callable[[], MetricMapping],
    selection_query: dict[str, str],
) -> CurationJobReceiptRead:
    """Admit one remap on the scoped runner and queue the job that applies it."""
    target = RemapTarget(
        measurement_type_code=payload.measurement_type_code,
        unit_id=payload.unit_id,
        unit_symbol=payload.unit_symbol,
        clear_unit=payload.clear_unit,
        confirm_mapping=payload.confirm_mapping,
        selection_query=selection_query,
    )

    def handler(context: CommandContext) -> CommandResult:
        mapping = load()
        refuse_active_generation(db, mapping.data_source_id)
        job = _correction_service(db, actor).queue_remap(
            mapping, ctx=context.audit, reason=payload.reason, target=target
        )
        return _queued_job(db, context, job, "remap_metric")

    outcome = run_queue_command(
        request,
        db,
        actor,
        CommandRequest(operation, key, path=path, body=payload.model_dump(mode="json")),
        handler=handler,
        check_visibility=load,
        source_of=lambda: load().data_source_id,
        minimum_role="scientist",
    )
    return _job_receipt(response, outcome)


@router.post(
    "/curation/measurements/mark-invalid",
    response_model=CurationMutationResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def mark_measurements_invalid(
    request: Request,
    response: Response,
    payload: MeasurementSelectionRequest,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Mark curated measurements as invalid through CorrectionService."""
    return _run_curation_command(
        request, response, db, actor, key, "curation.mark_invalid", payload,
        lambda context: _mutation_response(db, _correction_service(db, actor).mark_invalid(
            payload.measurement_ids,
            ctx=context.audit,
            reason=payload.reason,
            selection_query=payload.selection_query,
        )),
    )


@router.post(
    "/curation/measurements/mark-suspect",
    response_model=CurationMutationResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def mark_measurements_suspect(
    request: Request,
    response: Response,
    payload: MeasurementSelectionRequest,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Mark curated measurements as suspect through CorrectionService."""
    return _run_curation_command(
        request, response, db, actor, key, "curation.mark_suspect", payload,
        lambda context: _mutation_response(db, _correction_service(db, actor).mark_suspect(
            payload.measurement_ids,
            ctx=context.audit,
            reason=payload.reason,
            selection_query=payload.selection_query,
        )),
    )


@router.post(
    "/curation/measurements/restore-quality",
    response_model=CurationMutationResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def restore_measurement_quality(
    request: Request,
    response: Response,
    payload: MeasurementSelectionRequest,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Restore curated measurements to good quality through CorrectionService."""
    return _run_curation_command(
        request, response, db, actor, key, "curation.restore_quality", payload,
        lambda context: _mutation_response(db, _correction_service(db, actor).restore_quality(
            payload.measurement_ids,
            ctx=context.audit,
            reason=payload.reason,
            selection_query=payload.selection_query,
        )),
    )


@router.post(
    "/curation/measurements/deviation-note",
    response_model=CurationActionResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def add_deviation_note(
    request: Request,
    response: Response,
    payload: DeviationNoteRequest,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Record a ledger-only deviation note through CorrectionService."""
    return _run_curation_command(
        request, response, db, actor, key, "curation.deviation_note", payload,
        lambda context: _action_response(_correction_service(db, actor).add_deviation_note(
            payload.measurement_ids,
            ctx=context.audit,
            note=payload.note,
            reason=payload.reason,
            selection_query=payload.selection_query,
        )),
    )


@router.post(
    "/curation/measurements/{measurement_id}/edit-value",
    response_model=CurationMutationResponse,
    responses=coded_validation_responses("value_kind_change"),
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def edit_measurement_value(
    request: Request,
    response: Response,
    measurement_id: UUID,
    payload: EditValueRequest,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Edit one curated measurement value through CorrectionService."""
    return _run_curation_command(
        request, response, db, actor, key, "curation.edit_value", payload,
        lambda context: _mutation_response(db, _correction_service(db, actor).edit_value(
            measurement_id,
            ctx=context.audit,
            reason=payload.reason,
            value_numeric=payload.value_numeric,
            value_text=payload.value_text,
            value_json=payload.value_json,
        )),
        path={"measurement_id": str(measurement_id)},
    )


@router.post(
    "/curation/metric-mappings/{mapping_id}/remap",
    response_model=CurationJobReceiptRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def remap_metric_mapping(
    request: Request,
    response: Response,
    mapping_id: UUID,
    payload: MetricRemapRequest,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Queue the remap of one persisted metric mapping."""
    return _remap_command(
        request, response, db, actor, key, "curation.remap_mapping", payload,
        path={"mapping_id": str(mapping_id)},
        load=lambda: _correction_service(db, actor).load_mapping(mapping_id),
        selection_query={"metric_mapping_id": str(mapping_id)},
    )


@router.post(
    "/curation/data-sources/{data_source_id}/columns/remap-metric",
    response_model=CurationJobReceiptRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def remap_data_source_column_metric(
    request: Request,
    response: Response,
    data_source_id: UUID,
    payload: DataSourceColumnMetricRemapRequest,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Queue the remap of the metric mapping for one data-source column."""
    return _remap_command(
        request, response, db, actor, key, "curation.remap_column", payload,
        path={"data_source_id": str(data_source_id)},
        load=lambda: _correction_service(db, actor).load_column_mapping(
            data_source_id, payload.column_name
        ),
        selection_query={"data_source_id": str(data_source_id), "column_name": payload.column_name},
    )


@router.post(
    "/curation/actions/{action_id}/reverse",
    response_model=CurationMutationResponse | CurationJobReceiptRead,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def reverse_curation_action(
    request: Request,
    response: Response,
    action_id: UUID,
    payload: ReverseActionRequest,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Reverse a prior correction, or queue the job that reverses a remap."""
    service = _correction_service(db, actor)
    written: list[CurationActionResponse] = []

    def handler(context: CommandContext) -> CommandResult:
        action = service.load_action(action_id)
        source_id = (action.audit_target_metadata or {}).get("data_source_id")
        if action.action_type == "remap_metric" and source_id:
            refuse_active_generation(db, source_id)
        result = service.reverse_action(action_id, ctx=context.audit, reason=payload.reason)
        if isinstance(result, IngestionJob):
            return _queued_job(db, context, result, "reverse_remap")
        written.append(_mutation_response(db, result))
        return CommandResult(200, "curation_action", result.id, None, None)

    outcome = run_queue_command(
        request,
        db,
        actor,
        CommandRequest(
            "curation.reverse",
            key,
            path={"action_id": str(action_id)},
            body=payload.model_dump(mode="json"),
        ),
        handler=handler,
        check_visibility=lambda: service.load_action(action_id),
        source_of=lambda: service.load_action(action_id).audit_target_metadata["data_source_id"],
        minimum_role="scientist",
    )
    if outcome.receipt.result_kind == "ingestion_job":
        return _job_receipt(response, outcome)
    return _curation_answer(db, response, outcome, written)


@router.get(
    "/runs/{run_id}/curation-actions",
    response_model=CurationActionListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_curation_actions(
    request: Request,
    run_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List curation actions affecting curated measurements in one run."""
    run = (
        scope_workspace_query(db.query(Run), Run.workspace_id, actor)
        .filter(Run.id == run_id)
        .first()
    )
    if run is None:
        raise workspace_not_found()

    query = scope_workspace_query(
        db.query(CurationAction),
        CurationAction.workspace_id,
        actor,
    ).filter(
        CurationAction.audit_target_metadata.contains({"run_ids": [str(run_id)]})
    )
    total = query.count()
    actions = (
        query.order_by(CurationAction.created_at.desc(), CurationAction.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return CurationActionListResponse(
        run_id=run_id,
        total=total,
        limit=limit,
        offset=offset,
        actions=[_action_response(action) for action in actions],
    )


@router.get(
    "/runs/{run_id}/curation-metrics",
    response_model=CurationMetricListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_curation_metrics(
    request: Request,
    run_id: str,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List the run's metrics that have curatable rows, with each one's row count."""
    rows = (
        curation_rows_query(db, actor, run_id)
        .filter(Measurement.id.isnot(None))
        .with_entities(MeasurementType.id, MeasurementType.name, func.count(Measurement.id))
        .group_by(MeasurementType.id, MeasurementType.name)
        .order_by(MeasurementType.name, MeasurementType.id)
        .all()
    )
    return CurationMetricListResponse(
        metrics=[
            CurationMetric(id=metric_id, label=label, count=count)
            for metric_id, label, count in rows
        ]
    )
