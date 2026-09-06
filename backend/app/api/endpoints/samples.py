"""Read and single-record write endpoints for run samples and offline assays."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.core.auth import require_auth, workspace_enforcement_enabled
from app.core.authorization import (
    require_workspace_technician,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.quality import parse_quality_filter
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import (
    AssayResult,
    MeasurementType,
    Run,
    Sample,
    Unit,
)
from app.schemas.auth import Principal
from app.schemas.samples import (
    AssayResultCreateRequest,
    CanonicalStatus,
    AssayResultListResponse,
    AssayResultMutationResponse,
    AssayResultRead,
    SampleCreateRequest,
    SampleListResponse,
    SampleMutationResponse,
    SampleRead,
)
from app.services.audit_context import AuditContext
from app.services.sample_writes import (
    create_assay_result as create_assay_result_record,
    create_sample as create_sample_record,
)
from app.services.scientific_catalog import (
    CatalogueEpochChanged,
    read_catalog_epoch,
    scientific_catalog_fingerprint,
)
from app.services.unit_resolution import (
    AssayUnitIncompatibleError,
    UnitResolver,
    load_unit_resolver,
)
from app.services.run_data_revisions import bump_run_data_revisions

router = APIRouter(dependencies=[Depends(require_auth)])


def _ensure_sample_exists(db: Session, sample_id: UUID) -> Sample:
    sample = db.get(Sample, sample_id)
    if sample is None:
        raise HTTPException(status_code=404, detail="Sample not found")
    return sample


def _get_scoped_run_or_404(
    db: Session,
    run_id: UUID,
    principal: Principal,
) -> Run:
    if not workspace_enforcement_enabled():
        run = db.get(Run, run_id)
        if run is None:
            raise workspace_not_found("Run not found")
        return run
    run = (
        scope_workspace_query(db.query(Run), Run.workspace_id, principal)
        .filter(Run.id == run_id)
        .first()
    )
    if run is None:
        raise workspace_not_found("Run not found")
    return run


def _get_scoped_sample_or_404(
    db: Session,
    sample_id: UUID,
    principal: Principal,
) -> Sample:
    if not workspace_enforcement_enabled():
        return _ensure_sample_exists(db, sample_id)
    sample = (
        scope_workspace_query(
            db.query(Sample).join(Run, Sample.run_id == Run.id),
            Run.workspace_id,
            principal,
        )
        .filter(Sample.id == sample_id)
        .first()
    )
    if sample is None:
        raise workspace_not_found("Sample not found")
    return sample


def _resolve_measurement_type(db: Session, code: str) -> MeasurementType:
    metric = db.query(MeasurementType).filter(MeasurementType.code == code).first()
    if metric is None:
        raise HTTPException(status_code=422, detail=f"Unknown measurement type code: {code}")
    return metric


def _resolve_unit(db: Session, payload: AssayResultCreateRequest, resolver: UnitResolver) -> Unit:
    if payload.unit_id is not None:
        unit = db.get(Unit, payload.unit_id)
    else:
        unit = resolver.resolve(payload.unit_symbol).unit
    if unit is None:
        raise HTTPException(status_code=422, detail="Unknown unit")
    return unit


def _assay_result_query(db: Session):
    """Read assay results with their metric, reported unit, and canonical unit."""
    CanonicalUnit = aliased(Unit)
    return (
        db.query(AssayResult, MeasurementType, Unit, CanonicalUnit)
        .join(MeasurementType, AssayResult.measurement_type_id == MeasurementType.id)
        .outerjoin(Unit, AssayResult.unit_id == Unit.id)
        .outerjoin(CanonicalUnit, AssayResult.canonical_unit_id == CanonicalUnit.id)
    )


def _sample_read(sample: Sample) -> SampleRead:
    return SampleRead(
        id=sample.id,
        run_id=sample.run_id,
        data_source_id=sample.data_source_id,
        sample_code=sample.sample_code,
        sample_name=sample.sample_name,
        sample_time_hours=sample.sample_time_hours,
        sample_ts_utc=sample.sample_ts_utc,
        sample_ts_raw=sample.sample_ts_raw,
        timezone=sample.timezone,
        time_source=sample.time_source,
        source_type=sample.source_type,
        run_event_id=sample.run_event_id,
        phase_label=sample.phase_label,
        metadata=sample.sample_metadata,
        created_at=sample.created_at,
        updated_at=sample.updated_at,
    )


def _canonical_status(result: AssayResult, metric: MeasurementType) -> CanonicalStatus:
    """Say why a result does or does not carry a canonical value.

    An analyte with no ``default_unit_id`` defines no canonical unit and a result with no
    numeric value has nothing to convert, so nothing was expected of either row; the
    reader must not read those as a failed conversion.
    """
    if result.value_numeric is None:
        return "no_value"
    if result.canonical_value_numeric is not None:
        return "converted"
    return "no_canonical_unit" if metric.default_unit_id is None else "unconvertible"


def _assay_result_read(
    result: AssayResult,
    metric: MeasurementType,
    unit: Unit | None,
    canonical_unit: Unit | None,
) -> AssayResultRead:
    return AssayResultRead(
        id=result.id,
        sample_id=result.sample_id,
        run_id=result.run_id,
        data_source_id=result.data_source_id,
        measurement_type_id=result.measurement_type_id,
        metric_code=metric.code,
        metric_display_name=metric.name,
        measurement_type_version=result.measurement_type_version,
        unit_id=result.unit_id,
        unit_symbol=unit.symbol if unit else None,
        canonical_unit_id=result.canonical_unit_id,
        canonical_unit_symbol=canonical_unit.symbol if canonical_unit else None,
        canonical_status=_canonical_status(result, metric),
        measurement_id=result.measurement_id,
        acquisition_id=result.acquisition_id,
        acquisition_source_segment_id=result.acquisition_source_segment_id,
        observation_origin=result.observation_origin,
        value_numeric=result.value_numeric,
        canonical_value_numeric=result.canonical_value_numeric,
        value_text=result.value_text,
        value_json=result.value_json,
        method=result.method,
        preparation=result.preparation,
        dilution_factor=result.dilution_factor,
        quality=result.quality,
        validation_flags=result.validation_flags,
        metadata=result.result_metadata,
        created_at=result.created_at,
        updated_at=result.updated_at,
    )


def _assay_results_response(
    query,
    *,
    limit: int,
    offset: int,
) -> AssayResultListResponse:
    total = query.count()
    rows = query.offset(offset).limit(limit).all()
    return AssayResultListResponse(
        assay_results=[_assay_result_read(*row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
        has_more=offset + len(rows) < total,
    )


@router.get(
    "/runs/{run_id}/samples",
    response_model=SampleListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_samples(
    request: Request,
    run_id: UUID,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    cursor: bool = Query(False),
    after_id: UUID | None = Query(None),
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List samples collected for a run."""
    _get_scoped_run_or_404(db, run_id, principal)
    query = db.query(Sample).filter(Sample.run_id == run_id)
    total = query.count()
    if after_id is not None and not cursor:
        raise HTTPException(status_code=422, detail="after_id requires cursor pagination")
    if cursor:
        cursor_query = query
        if after_id is not None:
            cursor_query = cursor_query.filter(Sample.id > after_id)
        page = cursor_query.order_by(Sample.id).limit(limit + 1).all()
        has_more = len(page) > limit
        samples = page[:limit]
        return SampleListResponse(
            samples=[_sample_read(sample) for sample in samples],
            total=total,
            limit=limit,
            offset=0,
            has_more=has_more,
            next_cursor=samples[-1].id if has_more and samples else None,
        )

    samples = (
        query.order_by(
            Sample.sample_time_hours.is_(None),
            Sample.sample_time_hours,
            Sample.sample_code,
        )
        .offset(offset)
        .limit(limit)
        .all()
    )
    return SampleListResponse(
        samples=[_sample_read(sample) for sample in samples],
        total=total,
        limit=limit,
        offset=offset,
        has_more=offset + len(samples) < total,
    )


@router.post(
    "/runs/{run_id}/samples",
    response_model=SampleMutationResponse,
    status_code=201,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def create_run_sample(
    request: Request,
    run_id: UUID,
    payload: SampleCreateRequest,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Create one sample for a run and record an audit event."""
    run = _get_scoped_run_or_404(db, run_id, actor)

    ctx = AuditContext.from_request(request, actor)
    try:
        sample = create_sample_record(
            db,
            ctx=ctx,
            workspace_id=run.workspace_id,
            run_id=run_id,
            sample_code=payload.sample_code,
            sample_name=payload.sample_name,
            sample_time_hours=payload.sample_time_hours,
            sample_ts_utc=payload.sample_ts_utc,
            sample_ts_raw=payload.sample_ts_raw,
            timezone=payload.timezone,
            time_source=payload.time_source,
            source_type=payload.source_type,
            phase_label=payload.phase_label,
            metadata=payload.metadata,
            operation="create_run_sample",
        )
        (revision,) = bump_run_data_revisions(
            db,
            workspace_id=run.workspace_id,
            run_ids=[run.id],
        )
        response = SampleMutationResponse(
            **_sample_read(sample).model_dump(by_alias=True),
            data_revision=revision.data_revision,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"Sample code '{payload.sample_code}' already exists for this run",
        ) from exc
    except Exception:
        db.rollback()
        raise

    return response


@router.get(
    "/samples/{sample_id}",
    response_model=SampleRead,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_sample(
    request: Request,
    sample_id: UUID,
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Return one sample by id."""
    return _sample_read(_get_scoped_sample_or_404(db, sample_id, principal))


@router.get(
    "/runs/{run_id}/assay-results",
    response_model=AssayResultListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_assay_results(
    request: Request,
    run_id: UUID,
    sample_id: UUID | None = Query(None),
    metric_code: str | None = Query(None),
    quality: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    cursor: bool = Query(False),
    after_id: UUID | None = Query(None),
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List assay results for a run, optionally filtered by sample, metric, or quality."""
    _get_scoped_run_or_404(db, run_id, principal)
    try:
        allowed_qualities = parse_quality_filter(quality)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    query = _assay_result_query(db).filter(AssayResult.run_id == run_id)
    if sample_id is not None:
        query = query.filter(AssayResult.sample_id == sample_id)
    if metric_code:
        query = query.filter(MeasurementType.code == metric_code)
    if allowed_qualities is not None:
        query = query.filter(AssayResult.quality.in_(allowed_qualities))

    if after_id is not None and not cursor:
        raise HTTPException(status_code=422, detail="after_id requires cursor pagination")
    if cursor:
        total = query.count()
        if after_id is not None:
            query = query.filter(AssayResult.id > after_id)
        page = query.order_by(AssayResult.id).limit(limit + 1).all()
        has_more = len(page) > limit
        rows = page[:limit]
        return AssayResultListResponse(
            assay_results=[_assay_result_read(*row) for row in rows],
            total=total,
            limit=limit,
            offset=0,
            has_more=has_more,
            next_cursor=rows[-1][0].id if has_more and rows else None,
        )

    return _assay_results_response(
        query.order_by(AssayResult.created_at, AssayResult.id),
        limit=limit,
        offset=offset,
    )


@router.get(
    "/samples/{sample_id}/assay-results",
    response_model=AssayResultListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_sample_assay_results(
    request: Request,
    sample_id: UUID,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List assay results for a single sample."""
    _get_scoped_sample_or_404(db, sample_id, principal)
    query = (
        _assay_result_query(db)
        .filter(AssayResult.sample_id == sample_id)
        .order_by(AssayResult.created_at, AssayResult.id)
    )
    return _assay_results_response(query, limit=limit, offset=offset)


@router.post(
    "/samples/{sample_id}/assay-results",
    response_model=AssayResultMutationResponse,
    status_code=201,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def create_assay_result(
    request: Request,
    sample_id: UUID,
    payload: AssayResultCreateRequest,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Create one offline assay result for a sample and record an audit event."""
    sample = _get_scoped_sample_or_404(db, sample_id, actor)
    run = _get_scoped_run_or_404(db, sample.run_id, actor)
    catalogue_epoch = read_catalog_epoch(db)
    metric = _resolve_measurement_type(db, payload.measurement_type_code)
    resolver = load_unit_resolver(db)
    unit = _resolve_unit(db, payload, resolver)

    result_metadata = dict(payload.metadata) if payload.metadata else {}
    if payload.note:
        result_metadata["note"] = payload.note

    ctx = AuditContext.from_request(request, actor)
    try:
        result = create_assay_result_record(
            db,
            ctx=ctx,
            workspace_id=run.workspace_id,
            sample=sample,
            metric=metric,
            unit=unit,
            resolver=resolver,
            catalogue_fingerprint=scientific_catalog_fingerprint(db),
            measurement_type_version=payload.measurement_type_version,
            value_numeric=payload.value_numeric,
            value_text=payload.value_text,
            value_json=payload.value_json,
            method=payload.method,
            preparation=payload.preparation,
            dilution_factor=payload.dilution_factor,
            quality=payload.quality,
            result_metadata=result_metadata or None,
            operation="create_assay_result",
        )
        if read_catalog_epoch(db) != catalogue_epoch:
            raise CatalogueEpochChanged("Scientific catalogue changed during assay conversion")
        (revision,) = bump_run_data_revisions(
            db,
            workspace_id=run.workspace_id,
            run_ids=[run.id],
        )
        canonical_unit = (
            db.get(Unit, result.canonical_unit_id) if result.canonical_unit_id is not None else None
        )
        response = AssayResultMutationResponse(
            **_assay_result_read(result, metric, unit, canonical_unit).model_dump(by_alias=True),
            data_revision=revision.data_revision,
        )
        db.commit()
    except CatalogueEpochChanged as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "scientific_catalogue_changed", "message": str(exc)},
        ) from exc
    except AssayUnitIncompatibleError as exc:
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": str(exc), **exc.context},
        ) from exc
    except Exception:
        db.rollback()
        raise

    return response
