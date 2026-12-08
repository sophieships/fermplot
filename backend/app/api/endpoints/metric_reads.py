"""Endpoints that read and resolve metric catalog definitions."""

import logging
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import ValidationError
from sqlalchemy import Exists, case, cast, exists, func, literal, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.api.refusals import coded_refusal, refusal_responses
from app.core.auth import require_auth
from app.core.listing import Offset, Page, escape_like
from app.core.quantity_kinds import QuantityKind
from app.core.rate_limit import DATA_LIMIT, QUERY_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import MeasurementType, MetricHierarchy, MetricRevision
from app.schemas.auth import Principal
from app.schemas.metrics import (
    AmbiguousMetricResolution,
    MetricListItem,
    MetricListResponse,
    MetricResolveRequest,
    MetricResolveResponse,
    MetricResponse,
    MetricRevisionRead,
    QualityRuleConfigList,
    SubMetricResponse,
)
from app.schemas.species import SpeciesCode
from app.services.command_transactions import is_command_busy_error
from app.services.metric_resolver import MetricResolver

logger = logging.getLogger(__name__)
router = APIRouter()
METRIC_NOT_FOUND = "metric_not_found"
METRIC_MISSING = refusal_responses(404, "No such metric", coded_refusal(METRIC_NOT_FOUND))


def get_metric_or_404(code: str, db: Session) -> MeasurementType:
    """Retrieve metric by code or raise 404."""
    metric = db.query(MeasurementType).filter(MeasurementType.code == code).first()
    if metric is None:
        raise Refusal(RefusalKind.NOT_FOUND, METRIC_NOT_FOUND)
    return metric


def get_metric_by_id_or_404(metric_id: UUID, db: Session) -> MeasurementType:
    """Retrieve metric by UUID or raise 404."""
    metric = db.query(MeasurementType).filter(MeasurementType.id == metric_id).first()
    if metric is None:
        raise Refusal(RefusalKind.NOT_FOUND, METRIC_NOT_FOUND)
    return metric


def fetch_sub_metrics(db: Session, parent_metric_id: UUID) -> list[SubMetricResponse]:
    """Return the active children of a metric in priority order."""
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
        if is_command_busy_error(e):
            raise
        logger.error("Database error fetching sub-metrics for %s: %s", parent_metric_id, e)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database temporarily unavailable. Please try again.",
        ) from e

    return [
        SubMetricResponse(
            code=child_metric.code,
            display_name=child_metric.name,
            priority=link.priority,
        )
        for link, child_metric in rows
    ]


def build_metric_response(db: Session, metric: MeasurementType) -> MetricResponse:
    """Serialize a metric with its active sub-metrics."""
    try:
        response = MetricResponse.model_validate(metric)
    except ValidationError as e:
        logger.error("Validation error building response for metric %s: %s", metric.code, e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to load metric '{metric.code}'. Please contact support.",
        ) from e
    response.sub_metrics = fetch_sub_metrics(db, metric.id)
    return response


def _alternative_name_matches(pattern: str) -> Exists:
    """Match a metric whose alternative names include the escaped ILIKE pattern."""
    names = MeasurementType.alternative_names
    alternative_names = (
        func.jsonb_array_elements_text(
            case(
                (func.jsonb_typeof(names) == "array", names),
                else_=cast(literal("[]"), JSONB),
            )
        )
        .table_valued("value")
        .alias("alternative_name")
    )
    return exists(
        select(1)
        .select_from(alternative_names)
        .where(alternative_names.c.value.ilike(pattern, escape="\\"))
    )


@router.get(
    "/metrics",
    response_model=MetricListResponse,
    response_model_by_alias=False,
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def list_metrics(
    request: Request,
    category: Optional[str] = Query(None, alias="measurement_category"),
    search: Optional[str] = Query(None),
    quantity_kind: Annotated[list[QuantityKind] | None, Query()] = None,
    species: Annotated[SpeciesCode | None, Query()] = None,
    include_inactive: bool = Query(False),
    include_unreviewed: bool = Query(True),
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    db: Session = Depends(get_db),
) -> MetricListResponse:
    """List active metrics with filtering and pagination."""
    query = db.query(MeasurementType)

    if not include_inactive:
        query = query.filter(MeasurementType.is_active.is_(True))
    if not include_unreviewed:
        query = query.filter(MeasurementType.is_reviewed.is_(True))

    if category not in (None, ""):
        query = query.filter(MeasurementType.measurement_category == category)

    if quantity_kind is not None:
        query = query.filter(MeasurementType.quantity_kind.in_(quantity_kind))
    if species is not None:
        query = query.filter(MeasurementType.species == species)

    if search not in (None, ""):
        search_pattern = f"%{escape_like(search)}%"
        query = query.filter(
            (MeasurementType.name.ilike(search_pattern, escape="\\"))
            | (MeasurementType.code.ilike(search_pattern, escape="\\"))
            | (MeasurementType.description.ilike(search_pattern, escape="\\"))
            | _alternative_name_matches(search_pattern)
        )

    total = query.count()
    items = (
        query.order_by(MeasurementType.name, MeasurementType.code).offset(offset).limit(limit).all()
    )

    return MetricListResponse(
        metrics=[MetricListItem.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/metrics/{code}",
    response_model=MetricResponse,
    response_model_by_alias=False,
    responses=METRIC_MISSING,
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def get_metric(
    request: Request,
    code: str,
    db: Session = Depends(get_db),
) -> MetricResponse:
    """Get a single metric by its code."""
    metric = get_metric_or_404(code, db)
    return build_metric_response(db, metric)


@router.get(
    "/metrics/{code}/history",
    response_model=list[MetricRevisionRead],
    responses=METRIC_MISSING,
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def get_metric_history(
    request: Request,
    code: str,
    page: Page = 1,
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> list[MetricRevisionRead]:
    """List revision snapshots for a metric in descending version order."""
    metric = get_metric_or_404(code, db)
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


@router.get(
    "/metric-types/{metric_id}/quality-rules",
    response_model=QualityRuleConfigList,
    responses=METRIC_MISSING,
)
@limiter.limit(DATA_LIMIT)
def get_metric_quality_rules(
    request: Request,
    metric_id: UUID,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> QualityRuleConfigList:
    """Get quality-rule configuration for a metric type."""
    metric = get_metric_by_id_or_404(metric_id, db)
    return QualityRuleConfigList(quality_rules=metric.quality_rules or [])


@router.post(
    "/metrics/resolve",
    response_model=MetricResolveResponse,
    response_model_by_alias=False,
    dependencies=[Depends(require_auth)],
)
@limiter.limit(QUERY_LIMIT)
def resolve_metrics(
    request: Request,
    resolve_request: MetricResolveRequest,
    db: Session = Depends(get_db),
) -> MetricResolveResponse:
    """Resolve CSV column names to canonical metric definitions."""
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
