"""Endpoints that create and edit metric catalog definitions."""

import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.command_routes import run_platform_command
from app.api.endpoints.metric_reads import (
    build_metric_response,
    get_metric_by_id_or_404,
    get_metric_or_404,
)
from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.rate_limit import WRITE_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import AuditAction, MeasurementType, MetricHierarchy, TargetType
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
from app.services.command_receipts import advisory_lock_key
from app.services.metric_revisions import metric_snapshot, stage_metric_revision

logger = logging.getLogger(__name__)
router = APIRouter()

_CATALOG_LOCK = advisory_lock_key("metric_catalog")
_CONCURRENT_UPDATE = "Concurrent metric update detected; please retry"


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
    code_parts = [("display_name", _slugify_code_part(display_name))]

    if method:
        method_slug = _slugify_code_part(method)
        if method_slug:
            code_parts.append(("method", f"method_{method_slug}"))
    if basis:
        basis_slug = _slugify_code_part(basis)
        if basis_slug:
            code_parts.append(("basis", f"basis_{basis_slug}"))
    if wavelength is not None:
        wavelength_slug = _slugify_code_part(format(wavelength, "g"))
        if wavelength_slug:
            code_parts.append(("wavelength", f"wavelength_{wavelength_slug}"))
    if assay_type:
        assay_type_slug = _slugify_code_part(assay_type)
        if assay_type_slug:
            code_parts.append(("assay_type", f"assay_type_{assay_type_slug}"))

    code = ""
    for field, part in code_parts:
        if not part:
            continue
        code = f"{code}_{part}" if code else part
        if len(code) > 50:
            raise Refusal(
                RefusalKind.INVALID,
                "metric_code_too_long",
                limit=50,
                loc=["body", field],
            )
    if not code:
        raise ValueError("Cannot generate metric code: display_name produced an empty slug")
    return code


@contextmanager
def _integrity_conflict(detail: str) -> Iterator[None]:
    try:
        yield
    except IntegrityError as exc:
        logger.warning("Integrity error in a metric catalog write: %s", exc)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail) from exc


def _run_catalog_command[ResultT](
    db: Session,
    actor: Principal,
    stage: Callable[[], ResultT],
    *,
    conflict: str = _CONCURRENT_UPDATE,
) -> ResultT:
    return run_platform_command(
        db,
        actor,
        handler=lambda _deadline: stage(),
        serializer=lambda: db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": _CATALOG_LOCK}
        ),
        errors=_integrity_conflict(conflict),
    )


def _record_metric_change(
    db: Session,
    actor: Principal,
    audit: AuditContext,
    metric: MeasurementType,
    before: dict[str, object],
    action: AuditAction,
    change_note: str | None = None,
) -> None:
    stage_metric_revision(db, metric, actor, before, change_note=change_note)
    log_event(
        db,
        ctx=audit,
        action=action,
        target_type=TargetType.METRIC,
        target_id=str(metric.id),
        before=before,
        after=metric_snapshot(metric),
        strict=True,
    )


def _apply_sub_metrics(
    db: Session,
    parent_metric: MeasurementType,
    sub_metrics: list[SubMetricInput],
) -> bool:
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

    links = sorted(
        (child_metric_by_code[sub_metric.code].id, sub_metric.priority)
        for sub_metric in sub_metrics
    )
    stored = db.execute(
        select(MetricHierarchy.child_metric_id, MetricHierarchy.priority).where(
            MetricHierarchy.parent_metric_id == parent_metric.id
        )
    ).all()
    if links == sorted(tuple(row) for row in stored):
        return False

    try:
        with db.begin_nested():
            db.query(MetricHierarchy).filter(
                MetricHierarchy.parent_metric_id == parent_metric.id
            ).delete(synchronize_session=False)
            db.add_all(
                MetricHierarchy(
                    parent_metric_id=parent_metric.id, child_metric_id=child, priority=priority
                )
                for child, priority in links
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
    return True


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
    audit = AuditContext.from_request(request, actor)
    rules = [rule.model_dump() for rule in payload.quality_rules]

    def stage() -> QualityRuleConfigList:
        metric = get_metric_by_id_or_404(metric_id, db)
        if canonical_bytes(metric.quality_rules, UTF8_COMPACT) != canonical_bytes(
            rules, UTF8_COMPACT
        ):
            before = metric_snapshot(metric)
            metric.quality_rules = rules
            stage_metric_revision(db, metric, actor, before)
            log_event(
                db,
                ctx=audit,
                action=AuditAction.UPDATE,
                target_type=TargetType.METRIC_QUALITY_RULES,
                target_id=str(metric.id),
                before={"quality_rules": before.get("quality_rules")},
                after={"quality_rules": rules},
                strict=True,
            )
        return QualityRuleConfigList(quality_rules=metric.quality_rules or [])

    return _run_catalog_command(db, actor, stage)


@router.post(
    "/metrics",
    response_model=MetricResponse,
    response_model_by_alias=False,
    status_code=status.HTTP_201_CREATED,
    responses={
        422: {
            "description": "Validation Error",
            "content": {
                "application/json": {
                    "schema": {
                        "anyOf": [
                            {"$ref": "#/components/schemas/HTTPValidationError"},
                            {
                                "type": "object",
                                "required": ["detail"],
                                "properties": {
                                    "detail": {
                                        "type": "object",
                                        "required": ["code", "limit", "loc"],
                                        "properties": {
                                            "code": {
                                                "type": "string",
                                                "const": "metric_code_too_long",
                                            },
                                            "limit": {"type": "integer", "const": 50},
                                            "loc": {
                                                "type": "array",
                                                "items": {"type": "string"},
                                            },
                                        },
                                    },
                                },
                            },
                        ],
                    },
                },
            },
        },
    },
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
    audit = AuditContext.from_request(request, actor)
    duplicate = f"Metric with code '{code}' already exists"

    def stage() -> MetricResponse:
        if db.query(MeasurementType).filter(MeasurementType.code == code).first():
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=duplicate)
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
        db.flush()
        if metric_data.sub_metrics:
            _apply_sub_metrics(db, metric, metric_data.sub_metrics)
        log_event(
            db,
            ctx=audit,
            action=AuditAction.CREATE,
            target_type=TargetType.METRIC,
            target_id=str(metric.id),
            after=metric_snapshot(metric),
            strict=True,
        )
        db.refresh(metric)
        return build_metric_response(db, metric)

    return _run_catalog_command(db, actor, stage, conflict=duplicate)


_PROTECTED_FIELDS = frozenset({"code", "is_active", "data_type", "created_at", "updated_at"})
_SCHEMA_TO_MODEL_FIELDS = {
    "display_name": "name",
    "validation_min": "valid_range_min",
    "validation_max": "valid_range_max",
}


def _stage_metric_update(
    db: Session, actor: Principal, audit: AuditContext, code: str, metric_data: MetricUpdate
) -> MetricResponse:
    metric = get_metric_or_404(code, db)
    pre_change_snapshot = metric_snapshot(metric)
    update_data = metric_data.model_dump(exclude_unset=True)
    update_data.pop("sub_metrics", None)
    skipped_fields: list[tuple[str, str]] = []

    for field, value in update_data.items():
        if field in _PROTECTED_FIELDS:
            continue
        model_field = _SCHEMA_TO_MODEL_FIELDS.get(field, field)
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

    has_changes = db.is_modified(metric)
    if metric_data.sub_metrics is not None:
        has_changes = _apply_sub_metrics(db, metric, metric_data.sub_metrics) or has_changes
    if has_changes:
        _record_metric_change(db, actor, audit, metric, pre_change_snapshot, AuditAction.UPDATE)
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
    audit = AuditContext.from_request(request, actor)
    return _run_catalog_command(
        db, actor, lambda: _stage_metric_update(db, actor, audit, code, metric_data)
    )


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
    audit = AuditContext.from_request(request, actor)

    def stage() -> None:
        metric = get_metric_or_404(code, db)
        if not metric.is_active:
            return
        before = metric_snapshot(metric)
        metric.is_active = False
        _record_metric_change(
            db, actor, audit, metric, before, AuditAction.DELETE,
            change_note="Soft-deleted (is_active=False)",
        )

    _run_catalog_command(db, actor, stage)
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
    audit = AuditContext.from_request(request, actor)

    def stage() -> MetricResponse:
        metric = get_metric_or_404(code, db)
        if not metric.is_reviewed:
            before = metric_snapshot(metric)
            metric.is_reviewed = True
            _record_metric_change(
                db, actor, audit, metric, before, AuditAction.REVIEW,
                change_note="Marked as reviewed",
            )
            db.refresh(metric)
        return build_metric_response(db, metric)

    return _run_catalog_command(db, actor, stage)
