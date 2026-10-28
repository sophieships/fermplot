"""Endpoints that create and edit metric catalog definitions."""

import logging
import re
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.endpoints.metric_reads import (
    build_metric_response,
    get_metric_by_id_or_404,
    get_metric_or_404,
)
from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.core.rate_limit import WRITE_LIMIT, limiter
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
    MetricCreate,
    MetricResponse,
    MetricUpdate,
    QualityRuleConfigList,
    SubMetricInput,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.metric_revisions import metric_snapshot, stage_metric_revision

logger = logging.getLogger(__name__)
router = APIRouter()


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


def _create_revision_from_snapshot(
    db: Session,
    metric: MeasurementType,
    actor: object,
    snapshot: dict[str, object],
    change_note: str | None = None,
) -> MetricRevision:
    """Persist a pre-captured snapshot as a revision and bump the version counter."""
    try:
        revision = stage_metric_revision(db, metric, actor, snapshot, change_note=change_note)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Concurrent metric update detected; please retry",
        )
    return revision


def _apply_sub_metrics(
    db: Session,
    parent_metric: MeasurementType,
    sub_metrics: list[SubMetricInput],
) -> None:
    parent_code = parent_metric.code
    codes = [sub_metric.code for sub_metric in sub_metrics]
    if len(codes) != len(set(codes)):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Sub-metric codes must be unique.",
        )

    if parent_code in codes:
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
            parent_code,
            e,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Failed to update sub-metrics. Please refresh and try again.",
        )


@router.put(
    "/metric-types/{metric_id}/quality-rules",
    response_model=QualityRuleConfigList,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def update_metric_quality_rules(
    request: Request,
    metric_id: UUID,
    payload: QualityRuleConfigList,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Replace quality-rule configuration for a metric type."""
    metric = get_metric_by_id_or_404(metric_id, db)
    before = metric_snapshot(metric)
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
def create_metric(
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
        after=metric_snapshot(metric),
    )
    db.commit()
    db.refresh(metric)

    return build_metric_response(db, metric)


@router.put(
    "/metrics/{code}",
    response_model=MetricResponse,
    response_model_by_alias=False,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def update_metric(
    request: Request,
    code: str,
    metric_data: MetricUpdate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Update an existing metric."""
    metric = get_metric_or_404(code, db)
    pre_change_snapshot = metric_snapshot(metric)

    update_data = metric_data.model_dump(exclude_unset=True)
    update_data.pop("sub_metrics", None)
    sub_metrics = metric_data.sub_metrics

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
            after=metric_snapshot(metric),
        )

    db.commit()
    db.refresh(metric)

    return build_metric_response(db, metric)


@router.delete(
    "/metrics/{code}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def delete_metric(
    request: Request,
    code: str,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Soft delete a metric by setting is_active=False."""
    metric = get_metric_or_404(code, db)
    pre_change_snapshot = metric_snapshot(metric)
    _create_revision_from_snapshot(
        db, metric, actor, pre_change_snapshot, change_note="Soft-deleted (is_active=False)"
    )
    metric.is_active = False
    ctx = AuditContext.from_request(request, actor)
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.DELETE,
        target_type=TargetType.METRIC,
        target_id=str(metric.id),
        before=pre_change_snapshot,
        after=metric_snapshot(metric),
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
def review_metric(
    request: Request,
    code: str,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Mark an auto-created metric as reviewed."""
    metric = get_metric_or_404(code, db)
    pre_change_snapshot = metric_snapshot(metric)
    _create_revision_from_snapshot(
        db, metric, actor, pre_change_snapshot, change_note="Marked as reviewed"
    )
    metric.is_reviewed = True
    ctx = AuditContext.from_request(request, actor)
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.REVIEW,
        target_type=TargetType.METRIC,
        target_id=str(metric.id),
        before=pre_change_snapshot,
        after=metric_snapshot(metric),
    )
    db.commit()
    db.refresh(metric)
    return build_metric_response(db, metric)

