"""Curation endpoints backed by the canonical correction service."""

from __future__ import annotations

from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.api.command_routes import run_scoped_command
from app.api.endpoints.data import curation_rows_query
from app.core.authorization import (
    active_workspace,
    require_workspace_scientist,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.commands import apply_receipt_headers, require_idempotency_key
from app.core.digests import ASCII_SPACED, canonical_digest, sha256_hex, signed_lock_key
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import (
    AuditAction,
    AuditLog,
    CurationAction,
    IngestionJob,
    Measurement,
    MeasurementType,
    Run,
    TargetType,
)
from app.services.audit import log_event
from app.schemas.auth import Principal
from app.schemas.curation import (
    CurationActionListResponse,
    CurationActionResponse,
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
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandContext, CommandRequest, CommandResult
from app.services.correction_service import CorrectionService
from app.services.curation_errors import (
    CurationConflictError, CurationError, RemapMetricError, SynchronousRemapError,
)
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
    apply_receipt_headers(response, outcome.receipt, replayed=outcome.replayed)
    if outcome.replayed:
        return _replayed_response(db, outcome.receipt.result_id)
    return written[0]


def _execute_remap_request(
    db: Session,
    *,
    actor: Principal,
    ctx: AuditContext,
    idempotency_key: str,
    operation: str,
    payload: MetricRemapRequest | ReverseActionRequest,
    perform: Callable[[], CurationAction],
) -> CurationMutationResponse:
    """Replay keyed remap outcomes without reprocessing or advancing revisions."""
    workspace_id = active_workspace(actor).id
    identity = f"{workspace_id}:{actor.principal_type}:{actor.id}:{idempotency_key}"
    digest = sha256_hex(identity.encode())
    key = f"curation-request:{digest}"
    fingerprint = canonical_digest(
        [operation, payload.model_dump(mode="json")], ASCII_SPACED
    )
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {
        "key": signed_lock_key(identity.encode()),
    })
    record = db.query(AuditLog).filter(AuditLog.idempotency_key == key).first()
    if record is not None:
        outcome = record.after_json
        if outcome["fingerprint"] != fingerprint:
            raise CurationConflictError("Idempotency-Key was already used for another request")
        if outcome["status"] == "job_failed":
            raise SynchronousRemapError(UUID(record.target_id))
        action = db.get(CurationAction, UUID(record.target_id))
        if outcome["status"] == "failed":
            raise RemapMetricError("The remap failed and no changes were applied.", action)
        response = CurationMutationResponse(
            **(_action_response(action).model_dump() | outcome["response_state"]),
            run_data_revisions=outcome["run_data_revisions"],
        )
        db.commit()
        return response
    try:
        action = perform()
        response = _mutation_response(db, action)
        _record_remap_request(
            db, ctx=ctx, key=key, workspace_id=action.workspace_id,
            target_type=TargetType.CURATION_ACTION, target_id=str(action.id),
            outcome={
                "fingerprint": fingerprint, "status": "applied",
                "response_state": response.model_dump(mode="json", include={
                    "status", "updated_at", "reversed_by_action_id",
                }),
                "run_data_revisions": [
                    {"run_id": str(item.run_id), "data_revision": item.data_revision}
                    for item in response.run_data_revisions
                ],
            },
        )
        db.commit()
        return response
    except (RemapMetricError, SynchronousRemapError) as exc:
        if isinstance(exc, RemapMetricError):
            target_type, target_id = TargetType.CURATION_ACTION, str(exc.action.id)
            workspace_id, status = exc.action.workspace_id, "failed"
        else:
            job = db.get(IngestionJob, exc.job_id)
            workspace_id = UUID(job.step_details["worker"]["workspace_id"])
            target_type, target_id = TargetType.INGESTION_JOB, str(exc.job_id)
            status = "job_failed"
        _record_remap_request(
            db, ctx=ctx, key=key, workspace_id=workspace_id,
            target_type=target_type, target_id=target_id,
            outcome={"fingerprint": fingerprint, "status": status},
        )
        db.commit()
        raise
    except CurationError:
        db.rollback()
        raise


def _record_remap_request(
    db: Session, *, ctx: AuditContext, key: str, workspace_id: UUID,
    target_type: TargetType, target_id: str, outcome: dict[str, object],
) -> None:
    staged = log_event(
        db, ctx=ctx, action=AuditAction.UPDATE, target_type=target_type,
        target_id=target_id, workspace_id=workspace_id, after=outcome, idempotency_key=key,
    )
    if not staged:
        raise RuntimeError("Remap request outcome was not recorded")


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
    response_model=CurationMutationResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def remap_metric_mapping(
    request: Request,
    mapping_id: UUID,
    payload: MetricRemapRequest,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
):
    """Remap one persisted metric mapping through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    return _execute_remap_request(
        db, actor=actor, ctx=ctx, idempotency_key=idempotency_key,
        operation=f"mapping:{mapping_id}", payload=payload,
        perform=lambda: _correction_service(db, actor).remap_metric(
            mapping_id,
            ctx=ctx,
            reason=payload.reason,
            measurement_type_code=payload.measurement_type_code,
            unit_id=payload.unit_id,
            unit_symbol=payload.unit_symbol,
            clear_unit=payload.clear_unit,
            confirm_mapping=payload.confirm_mapping,
        ),
    )


@router.post(
    "/curation/data-sources/{data_source_id}/columns/remap-metric",
    response_model=CurationMutationResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def remap_data_source_column_metric(
    request: Request,
    data_source_id: UUID,
    payload: DataSourceColumnMetricRemapRequest,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
):
    """Remap the metric mapping for one data-source column."""
    ctx = AuditContext.from_request(request, actor)
    return _execute_remap_request(
        db, actor=actor, ctx=ctx, idempotency_key=idempotency_key,
        operation=f"source:{data_source_id}", payload=payload,
        perform=lambda: _correction_service(db, actor).remap_data_source_column(
            data_source_id,
            payload.column_name,
            ctx=ctx,
            reason=payload.reason,
            measurement_type_code=payload.measurement_type_code,
            unit_id=payload.unit_id,
            unit_symbol=payload.unit_symbol,
            clear_unit=payload.clear_unit,
            confirm_mapping=payload.confirm_mapping,
        ),
    )


@router.post(
    "/curation/actions/{action_id}/reverse",
    response_model=CurationMutationResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def reverse_curation_action(
    request: Request,
    action_id: UUID,
    payload: ReverseActionRequest,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
):
    """Reverse a prior correction through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    return _execute_remap_request(
        db, actor=actor, ctx=ctx, idempotency_key=idempotency_key,
        operation=f"reverse:{action_id}", payload=payload,
        perform=lambda: _correction_service(db, actor).reverse_action(
            action_id,
            ctx=ctx,
            reason=payload.reason,
        ),
    )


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
    offset: int = Query(0, ge=0),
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
