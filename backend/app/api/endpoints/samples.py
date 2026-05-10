"""Read endpoints for run samples and offline assay results."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.quality import parse_quality_filter
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import AssayResult, MeasurementType, Run, Sample, Unit
from app.schemas.samples import (
    AssayResultListResponse,
    AssayResultRead,
    SampleListResponse,
    SampleRead,
)

router = APIRouter(dependencies=[Depends(require_auth)])


def _ensure_run_exists(db: Session, run_id: UUID) -> None:
    if db.get(Run, run_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")


def _ensure_sample_exists(db: Session, sample_id: UUID) -> Sample:
    sample = db.get(Sample, sample_id)
    if sample is None:
        raise HTTPException(status_code=404, detail="Sample not found")
    return sample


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


def _assay_result_read(
    result: AssayResult,
    metric: MeasurementType,
    unit: Unit | None,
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
        measurement_id=result.measurement_id,
        value_numeric=result.value_numeric,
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
        assay_results=[
            _assay_result_read(result, metric, unit) for result, metric, unit in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
        has_more=offset + len(rows) < total,
    )


@router.get("/runs/{run_id}/samples", response_model=SampleListResponse)
@limiter.limit(DATA_LIMIT)
async def list_run_samples(
    request: Request,
    run_id: UUID,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    """List samples collected for a run."""
    _ensure_run_exists(db, run_id)
    query = db.query(Sample).filter(Sample.run_id == run_id)
    total = query.count()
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


@router.get("/samples/{sample_id}", response_model=SampleRead)
@limiter.limit(DATA_LIMIT)
async def get_sample(
    request: Request,
    sample_id: UUID,
    db: Session = Depends(get_db),
):
    """Return one sample by id."""
    return _sample_read(_ensure_sample_exists(db, sample_id))


@router.get("/runs/{run_id}/assay-results", response_model=AssayResultListResponse)
@limiter.limit(DATA_LIMIT)
async def list_run_assay_results(
    request: Request,
    run_id: UUID,
    sample_id: UUID | None = Query(None),
    metric_code: str | None = Query(None),
    quality: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    """List assay results for a run, optionally filtered by sample, metric, or quality."""
    _ensure_run_exists(db, run_id)
    try:
        allowed_qualities = parse_quality_filter(quality)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    query = (
        db.query(AssayResult, MeasurementType, Unit)
        .join(MeasurementType, AssayResult.measurement_type_id == MeasurementType.id)
        .outerjoin(Unit, AssayResult.unit_id == Unit.id)
        .filter(AssayResult.run_id == run_id)
    )
    if sample_id is not None:
        query = query.filter(AssayResult.sample_id == sample_id)
    if metric_code:
        query = query.filter(MeasurementType.code == metric_code)
    if allowed_qualities is not None:
        query = query.filter(AssayResult.quality.in_(allowed_qualities))

    return _assay_results_response(
        query.order_by(AssayResult.created_at, AssayResult.id),
        limit=limit,
        offset=offset,
    )


@router.get("/samples/{sample_id}/assay-results", response_model=AssayResultListResponse)
@limiter.limit(DATA_LIMIT)
async def list_sample_assay_results(
    request: Request,
    sample_id: UUID,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    """List assay results for a single sample."""
    _ensure_sample_exists(db, sample_id)
    query = (
        db.query(AssayResult, MeasurementType, Unit)
        .join(MeasurementType, AssayResult.measurement_type_id == MeasurementType.id)
        .outerjoin(Unit, AssayResult.unit_id == Unit.id)
        .filter(AssayResult.sample_id == sample_id)
        .order_by(AssayResult.created_at, AssayResult.id)
    )
    return _assay_results_response(query, limit=limit, offset=offset)
