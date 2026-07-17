"""Endpoints for metric resolution and management."""

import logging
import re
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.core.rate_limit import DATA_LIMIT, QUERY_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import (
    AuditAction,
    MeasurementType,
    MetricHierarchy,
    MetricRevision,
    TargetType,
)
from app.schemas.auth import Principal
from app.schemas.metrics import (
    AmbiguousMetricResolution,
    MetricCreate,
    MetricListItem,
    MetricListResponse,
    QualityRuleConfigList,
    MetricRevisionRead,
    MetricResolveRequest,
    MetricResolveResponse,
    MetricResponse,
    MetricUpdate,
    SubMetricInput,
    SubMetricResponse,
)
from app.services.audit import log_event, resolve_audit_actor_name
from app.services.audit_context import AuditContext
from app.services.metric_resolver import MetricResolver

logger = logging.getLogger(__name__)
router = APIRouter()
SNAPSHOT_FIELDS = (
    "code",
    "name",
    "description",
    "default_unit_id",
    "data_type",
    "valid_range_min",
    "valid_range_max",
    "quality_rules",
    "molar_mass",
    "is_timeseries",
    "alternative_names",
    "measurement_category",
    "is_active",
    "is_reviewed",
    "analysis_role",
)


def _slugify_code_part(value: str) -> str:
    """Normalize one code fragment."""
    code = re.sub(r"[^a-z0-9_]+", "_", value.strip().lower())
    return re.sub(r"_+", "_", code).strip("_")


def _generate_code(
    display_name: str,
    *,
    method: Optional[str] = None,
    basis: Optional[str] = None,
    wavelength: Optional[float] = None,
    assay_type: Optional[str] = None,
) -> str:
    """Generate a stable metric code from display_name and qualifier fields."""
    code_parts = [_slugify_code_part(display_name)]

    if method:
        method_slug = _slugify_code_part(method)
        if method_slug:
            code_parts.append(f"method_{method_slug}")
    if basis:
        basis_slug = _slugify_code_part(basis)
        if basis_slug:
            code_parts.append(f"basis_{basis_slug}")
    if wavelength is not None:
        wavelength_slug = _slugify_code_part(format(wavelength, "g"))
        if wavelength_slug:
            code_parts.append(f"wavelength_{wavelength_slug}")
    if assay_type:
        assay_type_slug = _slugify_code_part(assay_type)
        if assay_type_slug:
            code_parts.append(f"assay_type_{assay_type_slug}")

    code = "_".join(part for part in code_parts if part)
    if not code:
        raise ValueError("Cannot generate metric code: display_name produced an empty slug")
    return code


def _get_metric_or_404(code: str, db: Session) -> MeasurementType:
    """Retrieve metric by code or raise 404."""
    metric = db.query(MeasurementType).filter(MeasurementType.code == code).first()
    if not metric:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Metric with code '{code}' not found",
        )
    return metric


def _get_metric_by_id_or_404(metric_id: UUID, db: Session) -> MeasurementType:
    """Retrieve metric by UUID or raise 404."""
    metric = db.query(MeasurementType).filter(MeasurementType.id == metric_id).first()
    if not metric:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Metric type with id '{metric_id}' not found",
        )
    return metric


def _build_metric_snapshot(metric: MeasurementType) -> dict[str, object]:
    """Serialize the mutable metric fields captured for revision history."""
    return jsonable_encoder({field: getattr(metric, field) for field in SNAPSHOT_FIELDS})


def _create_revision_snapshot(
    db: Session,
    metric: MeasurementType,
    actor: object,
    change_note: str | None = None,
) -> MetricRevision:
    """Stage a pre-change metric snapshot and bump the version counter.

    Uses a flush to detect unique-constraint violations from concurrent
    updates early, before the caller applies mutations.
    """
    revision = MetricRevision(
        measurement_type_id=metric.id,
        version=metric.current_version,
        changed_by=resolve_audit_actor_name(actor, context="metric revision", strict=True),
        snapshot=_build_metric_snapshot(metric),
        change_note=change_note,
    )
    db.add(revision)
    metric.current_version += 1
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Concurrent metric update detected; please retry",
        )
    return revision


def _create_revision_from_snapshot(
    db: Session,
    metric: MeasurementType,
    actor: object,
    snapshot: dict[str, object],
    change_note: str | None = None,
) -> MetricRevision:
    """Persist a pre-captured snapshot as a revision and bump the version counter."""
    revision = MetricRevision(
        measurement_type_id=metric.id,
        version=metric.current_version,
        changed_by=resolve_audit_actor_name(actor, context="metric revision", strict=True),
        snapshot=snapshot,
        change_note=change_note,
    )
    db.add(revision)
    metric.current_version += 1
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Concurrent metric update detected; please retry",
        )
    return revision


def _fetch_sub_metrics(db: Session, parent_metric_id: UUID) -> list[SubMetricResponse]:
    try:
        rows = (
            db.query(MetricHierarchy, MeasurementType)
            .join(MeasurementType, MetricHierarchy.child_metric_id == MeasurementType.id)
            .filter(MetricHierarchy.parent_metric_id == parent_metric_id)
            .filter(MeasurementType.is_active.is_(True))
            .order_by(MetricHierarchy.priority)
            .all()
        )
    except OperationalError as e:
        logger.error("Database error fetching sub-metrics for %s: %s", parent_metric_id, e)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database temporarily unavailable. Please try again.",
        )

    return [
        SubMetricResponse(
            code=child_metric.code,
            display_name=child_metric.name,
            priority=link.priority,
        )
        for link, child_metric in rows
    ]


def _apply_sub_metrics(
    db: Session,
    parent_metric: MeasurementType,
    sub_metrics: list[SubMetricInput],
) -> None:
    codes = [sub_metric.code for sub_metric in sub_metrics]
    if len(codes) != len(set(codes)):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Sub-metric codes must be unique.",
        )

    if parent_metric.code in codes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A metric cannot be its own sub-metric.",
        )

    if not codes:
        db.query(MetricHierarchy).filter(
            MetricHierarchy.parent_metric_id == parent_metric.id
        ).delete(synchronize_session=False)
        return

    child_metrics = (
        db.query(MeasurementType)
        .filter(
            MeasurementType.code.in_(codes),
            MeasurementType.is_active.is_(True),
        )
        .all()
    )
    child_metric_by_code = {metric.code: metric for metric in child_metrics}
    missing = [code for code in codes if code not in child_metric_by_code]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown or inactive sub-metric codes: {', '.join(sorted(set(missing)))}",
        )

    try:
        with db.begin_nested():
            db.query(MetricHierarchy).filter(
                MetricHierarchy.parent_metric_id == parent_metric.id
            ).delete(synchronize_session=False)

            for sub_metric in sub_metrics:
                child_metric = child_metric_by_code[sub_metric.code]
                db.add(
                    MetricHierarchy(
                        parent_metric_id=parent_metric.id,
                        child_metric_id=child_metric.id,
                        priority=sub_metric.priority,
                    )
                )
    except IntegrityError as e:
        logger.error(
            "Integrity error updating sub-metrics for %s: %s",
            parent_metric.code,
            e,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Failed to update sub-metrics. Please refresh and try again.",
        )


def _build_metric_response(db: Session, metric: MeasurementType) -> MetricResponse:
    try:
        response = MetricResponse.model_validate(metric)
    except ValidationError as e:
        logger.error("Validation error building response for metric %s: %s", metric.code, e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to load metric '{metric.code}'. Please contact support.",
        )
    response.sub_metrics = _fetch_sub_metrics(db, metric.id)
    return response


@router.get(
    "/metrics",
    response_model=MetricListResponse,
    response_model_by_alias=False,
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
async def list_metrics(
    request: Request,
    category: Optional[str] = Query(None, alias="measurement_category"),
    search: Optional[str] = Query(None),
    include_inactive: bool = Query(False),
    include_unreviewed: bool = Query(True),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    """List active metrics with filtering and pagination."""
    query = db.query(MeasurementType)

    if not include_inactive:
        query = query.filter(MeasurementType.is_active.is_(True))
    if not include_unreviewed:
        query = query.filter(MeasurementType.is_reviewed.is_(True))

    if category:
        query = query.filter(MeasurementType.measurement_category == category)

    if search:
        escaped = search.replace("%", r"\%").replace("_", r"\_")
        search_pattern = f"%{escaped}%"
        query = query.filter(
            (MeasurementType.name.ilike(search_pattern, escape="\\"))
            | (MeasurementType.code.ilike(search_pattern, escape="\\"))
            | (MeasurementType.description.ilike(search_pattern, escape="\\"))
        )

    total = query.count()
    items = query.order_by(MeasurementType.name).offset(offset).limit(limit).all()

    return MetricListResponse(
        metrics=[MetricListItem.model_validate(item) for item in items],
        total=total,
    )


@router.get(
    "/metrics/{code}",
    response_model=MetricResponse,
    response_model_by_alias=False,
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
async def get_metric(
    request: Request,
    code: str,
    db: Session = Depends(get_db),
):
    """Get a single metric by its code."""
    metric = _get_metric_or_404(code, db)
    return _build_metric_response(db, metric)


@router.get(
    "/metrics/{code}/history",
    response_model=list[MetricRevisionRead],
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
async def get_metric_history(
    request: Request,
    code: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """List revision snapshots for a metric in descending version order."""
    metric = _get_metric_or_404(code, db)
    offset = (page - 1) * page_size
    revisions = (
        db.query(MetricRevision)
        .filter(MetricRevision.measurement_type_id == metric.id)
        .order_by(MetricRevision.version.desc())
        .offset(offset)
        .limit(page_size)
        .all()
    )
    return [MetricRevisionRead.model_validate(revision) for revision in revisions]


@router.get("/metric-types/{metric_id}/quality-rules", response_model=QualityRuleConfigList)
@limiter.limit(DATA_LIMIT)
async def get_metric_quality_rules(
    request: Request,
    metric_id: UUID,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Get quality-rule configuration for a metric type."""
    metric = _get_metric_by_id_or_404(metric_id, db)
    return QualityRuleConfigList(quality_rules=metric.quality_rules or [])


@router.put(
    "/metric-types/{metric_id}/quality-rules",
    response_model=QualityRuleConfigList,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
async def update_metric_quality_rules(
    request: Request,
    metric_id: UUID,
    payload: QualityRuleConfigList,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Replace quality-rule configuration for a metric type."""
    metric = _get_metric_by_id_or_404(metric_id, db)
    before = _build_metric_snapshot(metric)
    metric.quality_rules = [rule.model_dump() for rule in payload.quality_rules]
    if db.is_modified(metric):
        _create_revision_from_snapshot(db, metric, actor, before)
        ctx = AuditContext.from_request(request, actor)
        log_event(
            db,
            ctx=ctx,
            action=AuditAction.UPDATE,
            target_type=TargetType.METRIC_QUALITY_RULES,
            target_id=str(metric.id),
            before={"quality_rules": before.get("quality_rules")},
            after={"quality_rules": metric.quality_rules},
        )
    db.commit()
    db.refresh(metric)
    return QualityRuleConfigList(quality_rules=metric.quality_rules or [])


@router.post(
    "/metrics",
    response_model=MetricResponse,
    response_model_by_alias=False,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
async def create_metric(
    request: Request,
    metric_data: MetricCreate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Create a new metric with auto-generated code from display_name and qualifier fields."""
    try:
        code = _generate_code(
            metric_data.display_name,
            method=metric_data.method,
            basis=metric_data.basis,
            wavelength=metric_data.wavelength,
            assay_type=metric_data.assay_type,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    existing = db.query(MeasurementType).filter(MeasurementType.code == code).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Metric with code '{code}' already exists",
        )

    metric = MeasurementType(
        code=code,
        name=metric_data.display_name,
        description=metric_data.description,
        measurement_category=metric_data.measurement_category,
        default_unit_id=metric_data.default_unit_id,
        molar_mass=metric_data.molar_mass,
        method=metric_data.method,
        basis=metric_data.basis,
        wavelength=metric_data.wavelength,
        assay_type=metric_data.assay_type,
        is_timeseries=metric_data.is_timeseries,
        alternative_names=metric_data.alternative_names,
        valid_range_min=metric_data.validation_min,
        valid_range_max=metric_data.validation_max,
        is_active=True,
        is_reviewed=True,
        current_version=1,
    )

    db.add(metric)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Metric with code '{code}' already exists",
        )

    if metric_data.sub_metrics:
        _apply_sub_metrics(db, metric, metric_data.sub_metrics)

    ctx = AuditContext.from_request(request, actor)
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.CREATE,
        target_type=TargetType.METRIC,
        target_id=str(metric.id),
        after=_build_metric_snapshot(metric),
    )
    db.commit()
    db.refresh(metric)

    return _build_metric_response(db, metric)


@router.put(
    "/metrics/{code}",
    response_model=MetricResponse,
    response_model_by_alias=False,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
async def update_metric(
    request: Request,
    code: str,
    metric_data: MetricUpdate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Update an existing metric."""
    metric = _get_metric_or_404(code, db)
    pre_change_snapshot = _build_metric_snapshot(metric)

    update_data = metric_data.model_dump(exclude_unset=True)
    sub_metrics = update_data.pop("sub_metrics", None)

    PROTECTED_FIELDS = frozenset({"code", "is_active", "data_type", "created_at", "updated_at"})
    # is_reviewed is excluded from MetricUpdate — managed via the /review endpoint
    schema_to_model_fields = {
        "display_name": "name",
        "validation_min": "valid_range_min",
        "validation_max": "valid_range_max",
    }
    skipped_fields: list[tuple[str, str]] = []

    for field, value in update_data.items():
        if field in PROTECTED_FIELDS:
            continue

        model_field = schema_to_model_fields.get(field, field)
        if hasattr(metric, model_field):
            setattr(metric, model_field, value)
        else:
            skipped_fields.append((field, model_field))

    if skipped_fields:
        unmapped = ", ".join(f"{s}->{m}" for s, m in skipped_fields)
        logger.error(
            "Metric update schema/model drift for %s: unmapped fields %s",
            metric.code,
            unmapped,
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Schema/model field mapping error: {unmapped}",
        )

    if sub_metrics is not None:
        _apply_sub_metrics(db, metric, sub_metrics)

    has_changes = db.is_modified(metric) or sub_metrics is not None
    if has_changes:
        _create_revision_from_snapshot(db, metric, actor, pre_change_snapshot)
        ctx = AuditContext.from_request(request, actor)
        log_event(
            db,
            ctx=ctx,
            action=AuditAction.UPDATE,
            target_type=TargetType.METRIC,
            target_id=str(metric.id),
            before=pre_change_snapshot,
            after=_build_metric_snapshot(metric),
        )

    db.commit()
    db.refresh(metric)

    return _build_metric_response(db, metric)


@router.delete(
    "/metrics/{code}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
async def delete_metric(
    request: Request,
    code: str,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Soft delete a metric by setting is_active=False."""
    metric = _get_metric_or_404(code, db)
    pre_change_snapshot = _build_metric_snapshot(metric)
    _create_revision_snapshot(db, metric, actor, change_note="Soft-deleted (is_active=False)")
    metric.is_active = False
    ctx = AuditContext.from_request(request, actor)
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.DELETE,
        target_type=TargetType.METRIC,
        target_id=str(metric.id),
        before=pre_change_snapshot,
        after=_build_metric_snapshot(metric),
    )
    db.commit()
    return None


@router.post(
    "/metrics/{code}/review",
    response_model=MetricResponse,
    response_model_by_alias=False,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
async def review_metric(
    request: Request,
    code: str,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Mark an auto-created metric as reviewed."""
    metric = _get_metric_or_404(code, db)
    pre_change_snapshot = _build_metric_snapshot(metric)
    _create_revision_snapshot(db, metric, actor, change_note="Marked as reviewed")
    metric.is_reviewed = True
    ctx = AuditContext.from_request(request, actor)
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.REVIEW,
        target_type=TargetType.METRIC,
        target_id=str(metric.id),
        before=pre_change_snapshot,
        after=_build_metric_snapshot(metric),
    )
    db.commit()
    db.refresh(metric)
    return _build_metric_response(db, metric)


@router.post(
    "/metrics/resolve",
    response_model=MetricResolveResponse,
    response_model_by_alias=False,
    dependencies=[Depends(require_auth)],
)
@limiter.limit(QUERY_LIMIT)
async def resolve_metrics(
    request: Request,
    resolve_request: MetricResolveRequest,
    db: Session = Depends(get_db),
):
    """Resolve CSV column names to canonical metric definitions.

    Returns:
        resolved: Successfully matched columns with unambiguous metric.
        unresolved: Columns with no match above threshold.
        ambiguous: Columns with multiple matches, includes selected and candidates.
    """
    resolver = MetricResolver(db)

    resolved = {}
    unresolved = []
    ambiguous = {}

    for column_name in resolve_request.column_names:
        result = resolver.resolve(column_name)

        if result.metric is not None:
            resolved[column_name] = MetricResponse.model_validate(result.metric)
        elif len(result.candidates) > 1:
            ambiguous[column_name] = AmbiguousMetricResolution(
                selected=None,
                candidates=[MetricResponse.model_validate(c[0]) for c in result.candidates],
            )
        else:
            unresolved.append(column_name)

    return MetricResolveResponse(
        resolved=resolved,
        unresolved=unresolved,
        ambiguous=ambiguous,
    )
