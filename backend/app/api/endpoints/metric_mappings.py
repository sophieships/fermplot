"""Metric mapping review endpoints."""

from dataclasses import dataclass
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.core.auth import require_auth, workspace_enforcement_enabled
from app.core.authorization import (
    require_workspace_admin,
    require_workspace_technician,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import (
    AuditAction,
    DataSource,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Run,
    TargetType,
    Unit,
    UnitResolutionState,
    UploadedFile,
)
from app.schemas.auth import Principal
from app.schemas.metric_mappings import (
    DimensionlessReviewAvailability,
    DimensionlessReviewConfirm,
    DimensionlessReviewPreview,
    DimensionlessReviewResult,
    MappingConfirmationState,
    MappingResolutionMethod,
    MetricMappingCandidate,
    MetricMappingConfirmRequest,
    MetricMappingDataSourceSummary,
    MetricMappingListResponse,
    MetricMappingMetricSummary,
    MetricMappingRead,
    MetricMappingSampleValue,
    MetricMappingSourceContext,
    MetricMappingUnitSummary,
    MetricMappingUpdate,
)
from app.services.dimensionless_review import (
    confirm_dimensionless_review,
    prepare_dimensionless_review,
    unitless_reviewable_metric_ids,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import mapping_snapshot
from app.services.unit_resolution import load_unit_resolver

router = APIRouter(dependencies=[Depends(require_auth)])


@dataclass(frozen=True)
class RawSourceAggregate:
    """Aggregated raw source context for one data-source column."""

    raw_count: int
    time_hours_min: float | None
    time_hours_max: float | None
    value_numeric_min: float | None
    value_numeric_max: float | None


def _metric_summary(metric: MeasurementType) -> MetricMappingMetricSummary:
    return MetricMappingMetricSummary(
        id=metric.id,
        code=metric.code,
        display_name=metric.name,
        version=metric.current_version,
        is_reviewed=metric.is_reviewed,
    )


def _unit_summary(unit: Unit | None) -> MetricMappingUnitSummary | None:
    if unit is None:
        return None
    return MetricMappingUnitSummary(
        id=unit.id,
        symbol=unit.symbol,
        name=unit.name,
        unit_type=unit.unit_type,
    )


def _data_source_summary(
    data_source: DataSource,
    uploaded_file: UploadedFile | None,
) -> MetricMappingDataSourceSummary:
    return MetricMappingDataSourceSummary(
        id=data_source.id,
        run_id=data_source.run_id,
        source_type=data_source.source_type,
        source_name=data_source.source_name,
        uploaded_file_id=data_source.uploaded_file_id,
        uploaded_filename=uploaded_file.filename if uploaded_file else None,
        checksum=data_source.checksum,
        ingested_at=data_source.ingested_at,
    )


def _candidate_codes(mapping: MetricMapping) -> list[str]:
    raw_candidates = mapping.candidates_json or []
    codes: list[str] = []
    for candidate in raw_candidates:
        if isinstance(candidate, str) and candidate:
            codes.append(candidate)
        elif isinstance(candidate, dict) and candidate.get("code"):
            codes.append(str(candidate["code"]))
    return codes


def _candidate_summaries(
    mapping: MetricMapping,
    metrics_by_code: dict[str, MeasurementType],
) -> list[MetricMappingCandidate]:
    return [
        MetricMappingCandidate(
            code=code,
            measurement_type_id=metric.id if (metric := metrics_by_code.get(code)) else None,
            display_name=metric.name if metric else None,
            is_reviewed=metric.is_reviewed if metric else None,
        )
        for code in _candidate_codes(mapping)
    ]


def _source_context(
    aggregate: RawSourceAggregate,
    *,
    unit_values: list[str],
    sample_rows: list[MeasurementRaw],
) -> MetricMappingSourceContext:
    samples = [
        MetricMappingSampleValue(
            row_index=raw.row_index,
            time_hours=raw.time_hours,
            value_raw=raw.value_raw,
            value_numeric=raw.value_numeric,
            unit_raw=raw.unit_raw,
        )
        for raw in sample_rows
    ]
    return MetricMappingSourceContext(
        raw_count=aggregate.raw_count,
        unit_raw_values=unit_values,
        time_hours_min=aggregate.time_hours_min,
        time_hours_max=aggregate.time_hours_max,
        value_numeric_min=aggregate.value_numeric_min,
        value_numeric_max=aggregate.value_numeric_max,
        sample_values=samples,
    )


def _load_raw_source_contexts(
    db: Session,
    mapping_keys: set[tuple[UUID, str]],
) -> dict[tuple[UUID, str], MetricMappingSourceContext]:
    """Load bounded raw source context without materializing all raw rows."""
    if not mapping_keys:
        return {}

    data_source_ids = {data_source_id for data_source_id, _ in mapping_keys}
    column_names = {column_name for _, column_name in mapping_keys}
    filters = (
        MeasurementRaw.data_source_id.in_(data_source_ids),
        MeasurementRaw.column_name.in_(column_names),
    )

    aggregate_rows = (
        db.query(
            MeasurementRaw.data_source_id,
            MeasurementRaw.column_name,
            func.count(MeasurementRaw.id).label("raw_count"),
            func.min(MeasurementRaw.time_hours).label("time_hours_min"),
            func.max(MeasurementRaw.time_hours).label("time_hours_max"),
            func.min(MeasurementRaw.value_numeric).label("value_numeric_min"),
            func.max(MeasurementRaw.value_numeric).label("value_numeric_max"),
        )
        .filter(*filters)
        .group_by(MeasurementRaw.data_source_id, MeasurementRaw.column_name)
        .all()
    )
    aggregates_by_key = {
        (row.data_source_id, row.column_name): RawSourceAggregate(
            raw_count=row.raw_count,
            time_hours_min=row.time_hours_min,
            time_hours_max=row.time_hours_max,
            value_numeric_min=row.value_numeric_min,
            value_numeric_max=row.value_numeric_max,
        )
        for row in aggregate_rows
    }

    unit_rows = (
        db.query(
            MeasurementRaw.data_source_id,
            MeasurementRaw.column_name,
            MeasurementRaw.unit_raw,
        )
        .filter(
            *filters,
            MeasurementRaw.unit_raw.isnot(None),
            MeasurementRaw.unit_raw != "",
        )
        .distinct()
        .all()
    )
    units_by_key: dict[tuple[UUID, str], set[str]] = {}
    for row in unit_rows:
        units_by_key.setdefault((row.data_source_id, row.column_name), set()).add(row.unit_raw)

    sample_rows_by_key: dict[tuple[UUID, str], list[MeasurementRaw]] = {}
    for data_source_id, column_name in sorted(
        mapping_keys,
        key=lambda key: (str(key[0]), key[1]),
    ):
        sample_rows_by_key[(data_source_id, column_name)] = (
            db.query(MeasurementRaw)
            .filter(
                MeasurementRaw.data_source_id == data_source_id,
                MeasurementRaw.column_name == column_name,
            )
            .order_by(MeasurementRaw.row_index)
            .limit(5)
            .all()
        )

    return {
        key: _source_context(
            aggregate,
            unit_values=sorted(units_by_key.get(key, set())),
            sample_rows=sample_rows_by_key.get(key, []),
        )
        for key, aggregate in aggregates_by_key.items()
        if key in mapping_keys
    }


def _load_related(
    db: Session,
    mappings: list[MetricMapping],
) -> tuple[
    dict[UUID, DataSource],
    dict[UUID, MeasurementType],
    dict[UUID, Unit],
    dict[UUID, UploadedFile],
    dict[str, MeasurementType],
    dict[tuple[UUID, str], MetricMappingSourceContext],
]:
    data_source_ids = {mapping.data_source_id for mapping in mappings}
    metric_ids = {
        mapping.measurement_type_id
        for mapping in mappings
        if mapping.measurement_type_id is not None
    }
    unit_ids = {mapping.unit_id for mapping in mappings if mapping.unit_id is not None}
    candidate_codes = {code for mapping in mappings for code in _candidate_codes(mapping)}
    mapping_keys = {(mapping.data_source_id, mapping.column_name) for mapping in mappings}

    data_sources = (
        db.query(DataSource).filter(DataSource.id.in_(data_source_ids)).all()
        if data_source_ids
        else []
    )
    data_sources_by_id = {data_source.id: data_source for data_source in data_sources}
    uploaded_file_ids = {
        data_source.uploaded_file_id
        for data_source in data_sources
        if data_source.uploaded_file_id is not None
    }

    metrics = (
        db.query(MeasurementType).filter(MeasurementType.id.in_(metric_ids)).all()
        if metric_ids
        else []
    )
    units = db.query(Unit).filter(Unit.id.in_(unit_ids)).all() if unit_ids else []
    uploaded_files = (
        db.query(UploadedFile).filter(UploadedFile.id.in_(uploaded_file_ids)).all()
        if uploaded_file_ids
        else []
    )
    candidate_metrics = (
        db.query(MeasurementType).filter(MeasurementType.code.in_(candidate_codes)).all()
        if candidate_codes
        else []
    )
    return (
        data_sources_by_id,
        {metric.id: metric for metric in metrics},
        {unit.id: unit for unit in units},
        {uploaded_file.id: uploaded_file for uploaded_file in uploaded_files},
        {metric.code: metric for metric in candidate_metrics},
        _load_raw_source_contexts(db, mapping_keys),
    )


def _build_mapping_response(
    mapping: MetricMapping,
    *,
    data_sources_by_id: dict[UUID, DataSource],
    metrics_by_id: dict[UUID, MeasurementType],
    units_by_id: dict[UUID, Unit],
    uploaded_files_by_id: dict[UUID, UploadedFile],
    candidate_metrics_by_code: dict[str, MeasurementType],
    contexts_by_mapping: dict[tuple[UUID, str], MetricMappingSourceContext],
) -> MetricMappingRead:
    data_source = data_sources_by_id.get(mapping.data_source_id)
    metric = metrics_by_id.get(mapping.measurement_type_id)
    if data_source is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Metric mapping references missing source data",
        )
    uploaded_file = (
        uploaded_files_by_id.get(data_source.uploaded_file_id)
        if data_source.uploaded_file_id is not None
        else None
    )
    context = contexts_by_mapping.get(
        (mapping.data_source_id, mapping.column_name),
        MetricMappingSourceContext(raw_count=0),
    )
    return MetricMappingRead(
        id=mapping.id,
        data_source_id=mapping.data_source_id,
        run_id=data_source.run_id,
        original_column=mapping.column_name,
        current_metric=_metric_summary(metric) if metric is not None else None,
        unit=_unit_summary(units_by_id.get(mapping.unit_id)),
        unit_resolution=UnitResolutionState(mapping.unit_resolution),
        unit_symbol_raw=mapping.unit_symbol_raw,
        resolution_method=mapping.resolution_method,
        confidence=mapping.confidence,
        candidates=_candidate_summaries(mapping, candidate_metrics_by_code),
        is_confirmed=mapping.is_confirmed,
        data_source=_data_source_summary(data_source, uploaded_file),
        source_data_context=context,
        created_at=mapping.created_at,
        updated_at=mapping.updated_at,
    )


def _list_mappings_for_data_sources(
    *,
    db: Session,
    data_source_ids: list[UUID],
    confirmation_state: MappingConfirmationState,
    resolution_method: MappingResolutionMethod | None,
    limit: int,
    offset: int,
) -> MetricMappingListResponse:
    if not data_source_ids:
        return MetricMappingListResponse(
            mappings=[],
            total=0,
            limit=limit,
            offset=offset,
            has_more=False,
        )

    query = db.query(MetricMapping).filter(MetricMapping.data_source_id.in_(data_source_ids))
    if confirmation_state == "confirmed":
        query = query.filter(MetricMapping.is_confirmed.is_(True))
    elif confirmation_state == "unconfirmed":
        query = query.filter(MetricMapping.is_confirmed.is_(False))
    if resolution_method is not None:
        query = query.filter(MetricMapping.resolution_method == resolution_method)

    total = query.count()
    mappings = (
        query.order_by(MetricMapping.data_source_id, MetricMapping.column_name)
        .offset(offset)
        .limit(limit)
        .all()
    )
    related = _load_related(db, mappings)
    responses = [
        _build_mapping_response(
            mapping,
            data_sources_by_id=related[0],
            metrics_by_id=related[1],
            units_by_id=related[2],
            uploaded_files_by_id=related[3],
            candidate_metrics_by_code=related[4],
            contexts_by_mapping=related[5],
        )
        for mapping in mappings
    ]
    return MetricMappingListResponse(
        mappings=responses,
        total=total,
        limit=limit,
        offset=offset,
        has_more=offset + len(responses) < total,
    )


def _get_mapping_or_404(
    db: Session,
    mapping_id: UUID,
    principal: Principal,
) -> MetricMapping:
    mapping = (
        db.get(MetricMapping, mapping_id)
        if not workspace_enforcement_enabled()
        else (
            scope_workspace_query(
                db.query(MetricMapping).join(
                    DataSource,
                    MetricMapping.data_source_id == DataSource.id,
                ),
                DataSource.workspace_id,
                principal,
            )
            .filter(MetricMapping.id == mapping_id)
            .first()
        )
    )
    if mapping is None:
        raise workspace_not_found(f"MetricMapping {mapping_id} not found")
    return mapping


def _build_single_mapping_response(db: Session, mapping: MetricMapping) -> MetricMappingRead:
    related = _load_related(db, [mapping])
    return _build_mapping_response(
        mapping,
        data_sources_by_id=related[0],
        metrics_by_id=related[1],
        units_by_id=related[2],
        uploaded_files_by_id=related[3],
        candidate_metrics_by_code=related[4],
        contexts_by_mapping=related[5],
    )


@router.get(
    "/runs/{run_id}/metric-mappings",
    response_model=MetricMappingListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_metric_mappings(
    request: Request,
    run_id: UUID,
    confirmation_state: MappingConfirmationState = Query("all"),
    resolution_method: MappingResolutionMethod | None = Query(None),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List reviewable metric mappings for every data source in a run."""
    run = (
        db.get(Run, run_id)
        if not workspace_enforcement_enabled()
        else (
            scope_workspace_query(db.query(Run), Run.workspace_id, principal)
            .filter(Run.id == run_id)
            .first()
        )
    )
    if run is None:
        raise workspace_not_found(f"Run {run_id} not found")
    data_sources = (
        scope_workspace_query(db.query(DataSource), DataSource.workspace_id, principal)
        .filter(DataSource.run_id == run_id)
        .all()
    )
    return _list_mappings_for_data_sources(
        db=db,
        data_source_ids=[data_source.id for data_source in data_sources],
        confirmation_state=confirmation_state,
        resolution_method=resolution_method,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/data-sources/{data_source_id}/metric-mappings",
    response_model=MetricMappingListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_data_source_metric_mappings(
    request: Request,
    data_source_id: UUID,
    confirmation_state: MappingConfirmationState = Query("all"),
    resolution_method: MappingResolutionMethod | None = Query(None),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List reviewable metric mappings for one data source."""
    data_source = (
        db.get(DataSource, data_source_id)
        if not workspace_enforcement_enabled()
        else (
            scope_workspace_query(db.query(DataSource), DataSource.workspace_id, principal)
            .filter(DataSource.id == data_source_id)
            .first()
        )
    )
    if data_source is None:
        raise workspace_not_found(f"DataSource {data_source_id} not found")
    return _list_mappings_for_data_sources(
        db=db,
        data_source_ids=[data_source.id],
        confirmation_state=confirmation_state,
        resolution_method=resolution_method,
        limit=limit,
        offset=offset,
    )


def _adopt_operator_unit(mapping: MetricMapping, unit: Unit) -> bool:
    """Record an operator's chosen unit on a mapping, and say whether anything changed.

    The state is rewritten even when the unit is the one already assumed, so confirming
    an `absent_default` guess stops the rows claiming a metric-default assumption.
    """
    resolved = UnitResolutionState.RESOLVED.value
    if mapping.unit_id == unit.id and mapping.unit_resolution == resolved:
        return False
    mapping.unit_id = unit.id
    mapping.unit_resolution = resolved
    return True


@router.patch(
    "/metric-mappings/{mapping_id}",
    response_model=MetricMappingRead,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def update_metric_mapping(
    request: Request,
    mapping_id: UUID,
    payload: MetricMappingUpdate,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Update a persisted mapping to existing metric/unit identities."""
    mapping = _get_mapping_or_404(db, mapping_id, actor)
    before = mapping_snapshot(
        mapping,
        metric=db.get(MeasurementType, mapping.measurement_type_id),
        unit=db.get(Unit, mapping.unit_id) if mapping.unit_id else None,
    )
    changed = False
    identity_changed = False

    if payload.measurement_type_code is not None:
        metric = (
            db.query(MeasurementType)
            .filter(
                MeasurementType.code == payload.measurement_type_code,
                MeasurementType.is_active.is_(True),
            )
            .first()
        )
        if metric is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Active metric '{payload.measurement_type_code}' not found",
            )
        if mapping.measurement_type_id != metric.id:
            mapping.measurement_type_id = metric.id
            changed = True
            identity_changed = True

    if payload.unit_id is not None:
        unit = db.get(Unit, payload.unit_id)
        if unit is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unit {payload.unit_id} not found",
            )
        unit_changed = _adopt_operator_unit(mapping, unit)
        changed = changed or unit_changed
        identity_changed = identity_changed or unit_changed
    elif payload.unit_symbol is not None:
        unit = load_unit_resolver(db).resolve(payload.unit_symbol).unit
        if unit is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unit '{payload.unit_symbol}' not found",
            )
        unit_changed = _adopt_operator_unit(mapping, unit)
        changed = changed or unit_changed
        identity_changed = identity_changed or unit_changed
    elif payload.clear_unit and (
        mapping.unit_id is not None
        or mapping.unit_resolution != UnitResolutionState.ABSENT.value
    ):
        mapping.unit_id = None
        mapping.unit_resolution = UnitResolutionState.ABSENT.value
        changed = True
        identity_changed = True

    if (
        payload.resolution_method is not None
        and mapping.resolution_method != payload.resolution_method
    ):
        mapping.resolution_method = payload.resolution_method
        changed = True
    elif identity_changed and mapping.resolution_method != "manual":
        mapping.resolution_method = "manual"
        changed = True

    if payload.confidence is not None and mapping.confidence != payload.confidence:
        mapping.confidence = payload.confidence
        changed = True
    if payload.candidates is not None and payload.candidates != _candidate_codes(mapping):
        mapping.candidates_json = payload.candidates
        changed = True
    if payload.confirm and mapping.measurement_type_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unresolved mappings must be assigned a metric before confirmation",
        )
    if payload.confirm and not mapping.is_confirmed:
        mapping.is_confirmed = True
        changed = True

    if changed:
        ctx = AuditContext.from_request(request, actor)
        source = db.get(DataSource, mapping.data_source_id)
        log_event(
            db,
            ctx=ctx,
            action=AuditAction.UPDATE,
            target_type=TargetType.METRIC_MAPPING,
            target_id=str(mapping.id),
            before=before,
            after=mapping_snapshot(
                mapping,
                metric=db.get(MeasurementType, mapping.measurement_type_id),
                unit=db.get(Unit, mapping.unit_id) if mapping.unit_id else None,
            ),
            workspace_id=source.workspace_id if source is not None else None,
        )
        db.commit()
        db.refresh(mapping)

    return _build_single_mapping_response(db, mapping)


@router.post(
    "/metric-mappings/{mapping_id}/confirm",
    response_model=MetricMappingRead,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def confirm_metric_mapping(
    request: Request,
    mapping_id: UUID,
    payload: MetricMappingConfirmRequest | None = None,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Confirm a mapping so data-source reprocess preserves it."""
    mapping = _get_mapping_or_404(db, mapping_id, actor)
    if mapping.measurement_type_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unresolved mappings must be assigned a metric before confirmation",
        )
    before = mapping_snapshot(
        mapping,
        metric=db.get(MeasurementType, mapping.measurement_type_id),
        unit=db.get(Unit, mapping.unit_id) if mapping.unit_id else None,
    )
    if not mapping.is_confirmed:
        ctx = AuditContext.from_request(request, actor)
        source = db.get(DataSource, mapping.data_source_id)
        mapping.is_confirmed = True
        after: dict[str, object] = dict(
            mapping_snapshot(
                mapping,
                metric=db.get(MeasurementType, mapping.measurement_type_id),
                unit=db.get(Unit, mapping.unit_id) if mapping.unit_id else None,
            )
        )
        if payload and payload.note:
            after["note"] = payload.note
        log_event(
            db,
            ctx=ctx,
            action=AuditAction.REVIEW,
            target_type=TargetType.METRIC_MAPPING,
            target_id=str(mapping.id),
            before=before,
            after=after,
            workspace_id=source.workspace_id if source is not None else None,
        )
        db.commit()
        db.refresh(mapping)
    return _build_single_mapping_response(db, mapping)


def _unit_review_run(db: Session, run_id: UUID, principal: Principal) -> Run:
    run = (scope_workspace_query(db.query(Run), Run.workspace_id, principal)
           .filter(Run.id == run_id).first())
    if run is None:
        raise workspace_not_found(f"Run {run_id} not found")
    db.execute(text("SET LOCAL statement_timeout = '20s'"))
    db.execute(text("SET LOCAL lock_timeout = '3s'"))
    return run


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
        raise HTTPException(status_code=409, detail=str(exc)) from exc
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
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    db.commit()
    return DimensionlessReviewResult(**{
        key: result[key] for key in ("data_revision", "changed_observations")
    })
