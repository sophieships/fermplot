"""Endpoints that create and edit metric catalog definitions."""

import logging
import re
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.command_routes import run_platform_command
from app.api.endpoints.metric_reads import (
    METRIC_MISSING,
    build_metric_response,
    get_metric_by_id_or_404,
    get_metric_or_404,
)
from app.api.refusals import INTEGER, TEXT, coded_refusal, refusal_responses, validation_responses
from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.quantity_kinds import GAS_FLOW_KINDS, SPECIES_KINDS
from app.core.rate_limit import WRITE_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    AuditAction,
    MeasurementType,
    MetricHierarchy,
    Species,
    TargetType,
    Unit,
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
from app.services.command_receipts import advisory_lock_key
from app.services.gas_flow_check import canonical_unit_problem
from app.services.metric_revisions import metric_snapshot, stage_metric_revision
from app.services.scientific_catalog import METRIC_ROLE_IN_USE, require_unused_harvest_titer_metric

logger = logging.getLogger(__name__)
router = APIRouter()

_CATALOG_LOCK = advisory_lock_key("metric_catalog")
_CATALOG_CONFLICT = "metric_catalog_conflict"
_CODE_TAKEN = "metric_code_taken"
_CONCURRENT_UPDATE = (_CATALOG_CONFLICT, "Concurrent metric update detected; please retry")


def _slugify_code_part(value: str) -> str:
    """Normalize one code fragment."""
    code = re.sub(r"[^a-z0-9_]+", "_", value.strip().lower())
    return re.sub(r"_+", "_", code).strip("_")


CODE_LENGTH = MeasurementType.__table__.c.code.type.length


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

    if method not in (None, ""):
        method_slug = _slugify_code_part(method)
        if method_slug:
            code_parts.append(f"method_{method_slug}")
    if basis not in (None, ""):
        basis_slug = _slugify_code_part(basis)
        if basis_slug:
            code_parts.append(f"basis_{basis_slug}")
    if wavelength is not None:
        wavelength_slug = _slugify_code_part(format(wavelength, "g"))
        if wavelength_slug:
            code_parts.append(f"wavelength_{wavelength_slug}")
    if assay_type not in (None, ""):
        assay_type_slug = _slugify_code_part(assay_type)
        if assay_type_slug:
            code_parts.append(f"assay_type_{assay_type_slug}")

    code = "_".join(part for part in code_parts if part)
    if not code:
        raise Refusal(RefusalKind.INVALID, "metric_code_empty")
    if len(code) > CODE_LENGTH:
        raise Refusal(RefusalKind.INVALID, "metric_code_too_long", limit=CODE_LENGTH)
    return code


_SPECIES_REFUSALS = tuple(
    coded_refusal(
        code,
        field={"type": "string", "const": "species"},
        quantity_kind={"type": ["string", "null"]},
    )
    for code in ("metric_species_required", "metric_species_not_allowed")
) + (
    coded_refusal(
        "metric_species_unknown",
        field={"type": "string", "enum": ["species", "reported_as"]},
        species=TEXT,
    ),
    coded_refusal(
        "metric_reported_as_not_allowed", field={"type": "string", "const": "reported_as"}
    ),
)
_UNIT_UNKNOWN = "metric_default_unit_unknown"
_CATALOGUE_REFUSALS = (
    *_SPECIES_REFUSALS,
    coded_refusal(_UNIT_UNKNOWN, field={"type": "string", "const": "default_unit_id"}),
    coded_refusal(
        "metric_gas_flow_unit_not_molar", field={"type": "string", "const": "default_unit_id"}
    ),
)


def _require_species_pairing(quantity_kind: str | None, species: str | None) -> None:
    if quantity_kind in SPECIES_KINDS and species is None:
        raise Refusal(
            RefusalKind.INVALID,
            "metric_species_required",
            field="species",
            quantity_kind=quantity_kind,
        )
    if quantity_kind not in SPECIES_KINDS and species is not None:
        raise Refusal(
            RefusalKind.INVALID,
            "metric_species_not_allowed",
            field="species",
            quantity_kind=quantity_kind,
        )


def _require_catalogue_species(db: Session, species: str | None, reported_as: str | None) -> None:
    if reported_as is not None and (species is None or reported_as == species):
        raise Refusal(RefusalKind.INVALID, "metric_reported_as_not_allowed", field="reported_as")
    with db.no_autoflush:
        for field, code in (("species", species), ("reported_as", reported_as)):
            if code is not None and db.get(Species, code) is None:
                raise Refusal(
                    RefusalKind.INVALID, "metric_species_unknown", field=field, species=code
                )


def _require_catalogue_unit(db: Session, unit_id: UUID | None) -> None:
    with db.no_autoflush:
        if unit_id is not None and db.get(Unit, unit_id) is None:
            raise Refusal(RefusalKind.INVALID, _UNIT_UNKNOWN, field="default_unit_id")


def _require_gas_canonical_unit(
    db: Session, quantity_kind: str | None, default_unit_id: UUID | None
) -> None:
    if quantity_kind not in GAS_FLOW_KINDS:
        return
    with db.no_autoflush:
        unit = db.get(Unit, default_unit_id) if default_unit_id is not None else None
        if (problem := canonical_unit_problem(quantity_kind, unit)) is not None:
            raise Refusal(RefusalKind.INVALID, problem, field="default_unit_id")


@contextmanager
def _integrity_conflict(code: str, message: str) -> Generator[None]:
    try:
        yield
    except IntegrityError as exc:
        logger.warning("Integrity error in a metric catalog write: %s", exc)
        raise Refusal(RefusalKind.CONFLICT, code, message=message) from exc


def _run_catalog_command[ResultT](
    db: Session,
    actor: Principal,
    stage: Callable[[], ResultT],
    *,
    operation: str,
    conflict: tuple[str, str] = _CONCURRENT_UPDATE,
) -> ResultT:
    def lock_catalogue() -> None:
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _CATALOG_LOCK})

    return run_platform_command(
        db,
        actor,
        operation=operation,
        handler=lambda _deadline: stage(),
        serializer=lock_catalogue,
        errors=_integrity_conflict(*conflict),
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
        after=metric_snapshot(db, metric),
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
        raise Refusal(
            RefusalKind.INVALID,
            "sub_metric_codes_not_unique",
            message="Sub-metric codes must be unique.",
        )

    if parent_code in codes:
        raise Refusal(
            RefusalKind.INVALID,
            "sub_metric_self_reference",
            message="A metric cannot be its own sub-metric.",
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
        raise Refusal(
            RefusalKind.INVALID,
            "sub_metric_unknown",
            message=f"Unknown or inactive sub-metric codes: {', '.join(sorted(set(missing)))}",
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
        raise Refusal(
            RefusalKind.CONFLICT,
            _CATALOG_CONFLICT,
            message="Failed to update sub-metrics. Please refresh and try again.",
        ) from e
    return True


@router.put(
    "/metric-types/{metric_id}/quality-rules",
    response_model=QualityRuleConfigList,
    responses=METRIC_MISSING,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def update_metric_quality_rules(
    request: Request,
    metric_id: UUID,
    payload: QualityRuleConfigList,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> QualityRuleConfigList:
    """Replace quality-rule configuration for a metric type."""
    audit = AuditContext.from_request(request, actor)
    rules = [rule.model_dump() for rule in payload.quality_rules]

    def stage() -> QualityRuleConfigList:
        metric = get_metric_by_id_or_404(metric_id, db)
        if canonical_bytes(metric.quality_rules, UTF8_COMPACT) != canonical_bytes(
            rules, UTF8_COMPACT
        ):
            before = metric_snapshot(db, metric)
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

    return _run_catalog_command(db, actor, stage, operation="metric.quality_rules.update")


@router.post(
    "/metrics",
    response_model=MetricResponse,
    response_model_by_alias=False,
    status_code=status.HTTP_201_CREATED,
    responses=validation_responses(
        coded_refusal("metric_code_empty"),
        coded_refusal("metric_code_too_long", limit={"type": "integer", "const": CODE_LENGTH}),
        *_CATALOGUE_REFUSALS,
    ),
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def create_metric(
    request: Request,
    metric_data: MetricCreate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> MetricResponse:
    """Create a new metric with auto-generated code from display_name and qualifier fields."""
    code = _generate_code(
        metric_data.display_name,
        method=metric_data.method,
        basis=metric_data.basis,
        wavelength=metric_data.wavelength,
        assay_type=metric_data.assay_type,
    )
    _require_species_pairing(metric_data.quantity_kind, metric_data.species)
    audit = AuditContext.from_request(request, actor)
    duplicate = f"Metric with code '{code}' already exists"

    def stage() -> MetricResponse:
        if db.query(MeasurementType).filter(MeasurementType.code == code).first() is not None:
            raise Refusal(RefusalKind.CONFLICT, _CODE_TAKEN, message=duplicate)
        _require_catalogue_species(db, metric_data.species, metric_data.reported_as)
        _require_catalogue_unit(db, metric_data.default_unit_id)
        _require_gas_canonical_unit(db, metric_data.quantity_kind, metric_data.default_unit_id)
        metric = MeasurementType(
            code=code,
            name=metric_data.display_name,
            description=metric_data.description,
            measurement_category=metric_data.measurement_category,
            default_unit_id=metric_data.default_unit_id,
            method=metric_data.method,
            basis=metric_data.basis,
            wavelength=metric_data.wavelength,
            assay_type=metric_data.assay_type,
            quantity_kind=metric_data.quantity_kind,
            analysis_role=metric_data.analysis_role,
            species=metric_data.species,
            reported_as=metric_data.reported_as,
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
            after=metric_snapshot(db, metric),
            strict=True,
        )
        db.refresh(metric)
        return build_metric_response(db, metric)

    return _run_catalog_command(
        db, actor, stage, operation="metric.create", conflict=(_CODE_TAKEN, duplicate)
    )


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
    update_data = metric_data.model_dump(exclude_unset=True)
    if (
        "analysis_role" in update_data
        and metric.analysis_role == "product"
        and metric_data.analysis_role != "product"
    ):
        require_unused_harvest_titer_metric(db, metric.id)
    pre_change_snapshot = metric_snapshot(db, metric)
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
        message = f"Schema/model field mapping error: {unmapped}"
        raise Refusal(RefusalKind.INVALID, "metric_field_unmapped", message=message)

    _require_species_pairing(metric.quantity_kind, metric.species)
    _require_catalogue_species(db, metric.species, metric.reported_as)
    _require_catalogue_unit(db, metric.default_unit_id)
    _require_gas_canonical_unit(db, metric.quantity_kind, metric.default_unit_id)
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
    responses={
        **validation_responses(*_CATALOGUE_REFUSALS),
        **METRIC_MISSING,
        **refusal_responses(
            409,
            "Metric update conflict",
            coded_refusal(METRIC_ROLE_IN_USE, message=TEXT, response_count=INTEGER),
        ),
    },
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def update_metric(
    request: Request,
    code: str,
    metric_data: MetricUpdate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> MetricResponse:
    """Update an existing metric."""
    audit = AuditContext.from_request(request, actor)
    return _run_catalog_command(
        db,
        actor,
        lambda: _stage_metric_update(db, actor, audit, code, metric_data),
        operation="metric.update",
    )


@router.delete(
    "/metrics/{code}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=METRIC_MISSING,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def delete_metric(
    request: Request,
    code: str,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> None:
    """Soft delete a metric by setting is_active=False."""
    audit = AuditContext.from_request(request, actor)

    def stage() -> None:
        metric = get_metric_or_404(code, db)
        if not metric.is_active:
            return
        before = metric_snapshot(db, metric)
        metric.is_active = False
        _record_metric_change(
            db,
            actor,
            audit,
            metric,
            before,
            AuditAction.DELETE,
            change_note="Soft-deleted (is_active=False)",
        )

    _run_catalog_command(db, actor, stage, operation="metric.delete")
    return None


@router.post(
    "/metrics/{code}/review",
    response_model=MetricResponse,
    response_model_by_alias=False,
    responses=METRIC_MISSING,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def review_metric(
    request: Request,
    code: str,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> MetricResponse:
    """Mark a metric as reviewed."""
    audit = AuditContext.from_request(request, actor)

    def stage() -> MetricResponse:
        metric = get_metric_or_404(code, db)
        if not metric.is_reviewed:
            before = metric_snapshot(db, metric)
            metric.is_reviewed = True
            _record_metric_change(
                db,
                actor,
                audit,
                metric,
                before,
                AuditAction.REVIEW,
                change_note="Marked as reviewed",
            )
            db.refresh(metric)
        return build_metric_response(db, metric)

    return _run_catalog_command(db, actor, stage, operation="metric.review")
