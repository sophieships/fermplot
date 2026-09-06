"""Endpoints for run-centric data access."""

import logging
import math
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from collections.abc import Iterable, Sequence
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import (
    BigInteger,
    Float,
    Numeric,
    String,
    and_,
    case,
    cast,
    func,
    false,
    literal,
    null,
    not_,
    nullslast,
    or_,
    select,
    true,
    union_all,
)
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH, aggregate_order_by
from sqlalchemy.orm import Session

from app.api.endpoints.samples import _assay_result_query, _assay_result_read, _sample_read
from app.services.scientific_catalog import (
    scientific_catalog_fingerprint,
    scientific_metric_definitions,
)
from app.core.auth import workspace_enforcement_enabled
from app.core.duplicate_timestamps import DUPLICATE_TIME_DETAIL_LIMIT
from app.core.authorization import (
    require_workspace_admin,
    require_workspace_scientist,
    require_workspace_technician,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.measurement_identity import (
    metric_filter,
)
from app.core.performance import performance_phase
from app.core.quality import (
    DEFAULT_QUALITY_FILTER,
    normalize_quality_filter,
    parse_quality_filter,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import (
    get_db,
    get_scientific_db,
    scientific_read_session,
    ScientificReadUnavailable,
)
from app.models.domain import (
    Acquisition,
    AssayResult,
    Unit,
    Sample,
    AuditAction,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementType,
    MetricMapping,
    ProcessPhase,
    Run,
    RunEvent,
    TargetType,
)
from app.schemas.auth import Principal
from app.schemas.series import (
    SERIES_REPRESENTATION,
    AcquisitionRead,
    SeriesDescriptor,
    SeriesRepresentation,
    SeriesView,
)
from app.services.scientific_eligibility import assay_ineligibility_reason
from app.schemas.runs import (
    ARCHIVED_RUN_STATUS,
    MAX_SEED,
    MAX_SUMMARY_COLUMNS,
    MAX_SUMMARY_RUNS,
    MIN_SEED,
    SPARKLINE_MAX_POINTS,
    RunComparisonAlignment,
    RunComparisonMetric,
    RunComparisonMissingReason,
    RunComparisonMissingSeries,
    RunComparisonRequest,
    RunComparisonResponse,
    RunComparisonSeries,
    RunComparisonWarning,
    RunDataDuplicateTime,
    RunDataResponse,
    RunDataVariable,
    RunDataUnresolvedUnit,
    RunDataWarning,
    RunDetail,
    RunEventCreate,
    RunEventMutationResponse,
    RunEventsResponse,
    RunFacetBucket,
    RunFacetField,
    RunFacets,
    RunFacetsResponse,
    RunEventSummary,
    RunListResponse,
    RunSortField,
    RunSortOrder,
    RunSummary,
    RunSummaryAggregation,
    RunSummaryColumn,
    RunSummaryEntry,
    RunSummaryMetric,
    RunSummaryMetricValue,
    RunSummaryQuality,
    RunSummaryResponse,
    RunSummarySparkline,
    RunUpdate,
    ProcessPhaseCreate,
    ProcessPhaseListResponse,
    ProcessPhaseMutationResponse,
    ProcessPhaseRead,
    ProcessPhaseUpdate,
)
from app.services.audit_snapshots import (
    AnalysisWarningCode,
    JsonValue,
    analysis_warning_snapshot,
)
from app.services.audit import log_event, warn_if_audit_not_staged
from app.services.audit_context import AuditContext
from app.services.event_anchors import resolve_event_anchor_alignment_inputs
from app.services.retained_measurements import (
    RetainedMeasurementRow,
    retained_cte,
    measurement_series_statement,
    SERIES_COLUMNS,
    ORIGIN_COLUMNS,
    select_retained_measurements,
)
from app.services.run_data_revisions import (
    RunDataRevision,
    bump_run_data_revisions,
    parse_data_revision_wire,
)
from app.services.run_export import (
    BUNDLE_COMPONENTS,
    DEFAULT_COMPONENTS,
    bundle_filename,
    prepare_run_bundle,
    BundleTooLarge,
    SourceChecksumMismatch,
    parse_bundle_components,
)
from app.services.run_temporal_boundaries import declare_run_origin

logger = logging.getLogger(__name__)
router = APIRouter()
RUN_DATA_PRIVATE_VARY = "Authorization, Cookie, X-Workspace-ID"
RUN_DATA_IMMUTABLE_CACHE_CONTROL = "private, max-age=31536000, immutable"
RUN_DATA_REVALIDATE_CACHE_CONTROL = "private, no-store"
RUN_DETAIL_CACHE_CONTROL = "private, no-cache"
# Postgres orders NaN as a value, so a NOT NULL check alone would let NaN into min/max/avg.
SUMMARY_USABLE_NUMERIC_VALUE = and_(
    Measurement.value_numeric.isnot(None),
    Measurement.value_numeric != cast(literal("NaN"), Float),
)
STRICT_COMPATIBILITY_WARNING_CODES = {
    AnalysisWarningCode.UNIT_MISMATCH.value,
    AnalysisWarningCode.BASIS_MISMATCH.value,
    AnalysisWarningCode.METHOD_MISMATCH.value,
    AnalysisWarningCode.MISSING_ANCHOR.value,
    AnalysisWarningCode.MISSING_PHASE.value,
    AnalysisWarningCode.MISSING_ABSOLUTE_TIMESTAMPS.value,
    AnalysisWarningCode.UNSAFE_CONVERSION.value,
}
DISCOVERY_STRING_FIELDS = (
    "program",
    "site",
    "organism",
    "product",
    "model_key",
    "operation_mode",
    "anomaly_profile",
    "campaign",
)
DISCOVERY_FACET_FIELDS = (
    *DISCOVERY_STRING_FIELDS[:2],
    "scale_l",
    *DISCOVERY_STRING_FIELDS[2:],
    "seed",
    "tags",
)
INTEGER_JSON_PATTERN = r"^-?[0-9]+$"
MAX_DOUBLE_PRECISION = "1.7976931348623157e308"


@dataclass(frozen=True)
class RunDiscoveryFilters:
    """Validated filters shared by run lists and facets."""

    statuses: tuple[str, ...]
    experiment_id: UUID | None
    search: str | None
    program: str | None
    site: str | None
    organism: str | None
    product: str | None
    model_key: str | None
    operation_mode: str | None
    anomaly_profile: str | None
    campaign: str | None
    seed: int | None
    scale_l_min: float | None
    scale_l_max: float | None
    tags: tuple[str, ...]
    # `started_after` is inclusive, `started_before` exclusive; a date-only upper bound is
    # the following midnight. A run with no absolute start is outside every window.
    started_after: datetime | None = None
    started_before: datetime | None = None
    unassigned: bool = False
    ids: tuple[UUID, ...] = ()


def _parse_started_bound(
    value: str | None,
    field: str,
    *,
    end_of_day: bool = False,
) -> datetime | None:
    """Parse a `started_*` bound as UTC, treating a date-only value as a whole day.

    `run_start_ts_utc` is timestamptz, so a naive bound would be read in the session's
    zone. A date-only upper bound advances to the following midnight (applied exclusively).
    """
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"{field} must be an ISO 8601 date or datetime",
        ) from exc
    date_only = len(value.strip()) == 10
    if date_only and end_of_day:
        parsed += timedelta(days=1)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _run_discovery_filters(
    status: list[str] | None = Query(None),
    # `str`, not `datetime`: FastAPI's datetime coercion reads a date-only value as midnight
    # and erases the whole-day meaning `_parse_started_bound` gives it.
    started_after: str | None = Query(None),
    started_before: str | None = Query(None),
    experiment_id: UUID | None = Query(None),
    unassigned: bool = False,
    ids: Annotated[list[UUID] | None, Query(max_length=200)] = None,
    search: str | None = Query(None, min_length=1),
    program: str | None = Query(None, min_length=1),
    site: str | None = Query(None, min_length=1),
    organism: str | None = Query(None, min_length=1),
    product: str | None = Query(None, min_length=1),
    model_key: str | None = Query(None, min_length=1),
    operation_mode: str | None = Query(None, min_length=1),
    anomaly_profile: str | None = Query(None, min_length=1),
    campaign: str | None = Query(None, min_length=1),
    seed: int | None = Query(None, ge=MIN_SEED, le=MAX_SEED),
    scale_l_min: float | None = Query(None),
    scale_l_max: float | None = Query(None),
    tag: list[str] | None = Query(None),
) -> RunDiscoveryFilters:
    if unassigned and experiment_id is not None:
        raise HTTPException(
            status_code=422, detail="unassigned cannot be combined with experiment_id"
        )
    normalized_statuses: list[str] = []
    for raw_status in status or []:
        normalized_status = raw_status.strip()
        if not normalized_status:
            raise HTTPException(status_code=422, detail="status values cannot be empty")
        if normalized_status not in normalized_statuses:
            normalized_statuses.append(normalized_status)
    after_bound = _parse_started_bound(started_after, "started_after")
    before_bound = _parse_started_bound(started_before, "started_before", end_of_day=True)
    # `>=`, not `>`: the upper bound is exclusive, so equal bounds are an empty window and
    # must be refused. `after=X&before=X` is still X's whole day: its upper bound is X+1.
    if after_bound is not None and before_bound is not None and after_bound >= before_bound:
        raise HTTPException(
            status_code=422,
            detail="started_after must be earlier than started_before",
        )
    normalized_tags: list[str] = []
    for raw_tag in tag or []:
        normalized = raw_tag.strip()
        if not normalized:
            raise HTTPException(status_code=422, detail="tag values cannot be empty")
        if normalized not in normalized_tags:
            normalized_tags.append(normalized)
    if any(value is not None and not math.isfinite(value) for value in (scale_l_min, scale_l_max)):
        raise HTTPException(status_code=422, detail="scale_l bounds must be finite")
    if scale_l_min is not None and scale_l_max is not None and scale_l_min > scale_l_max:
        raise HTTPException(
            status_code=422,
            detail="scale_l_min must be less than or equal to scale_l_max",
        )
    return RunDiscoveryFilters(
        statuses=tuple(normalized_statuses),
        experiment_id=experiment_id,
        unassigned=unassigned,
        ids=tuple(ids or ()),
        search=search,
        program=program,
        site=site,
        organism=organism,
        product=product,
        model_key=model_key,
        operation_mode=operation_mode,
        anomaly_profile=anomaly_profile,
        campaign=campaign,
        seed=seed,
        scale_l_min=scale_l_min,
        scale_l_max=scale_l_max,
        tags=tuple(normalized_tags),
        started_after=after_bound,
        started_before=before_bound,
    )


def _metadata_text_expression(metadata, field: str):
    text_value = metadata[field].astext
    return case(
        (
            and_(
                func.jsonb_typeof(metadata[field]) == "string",
                func.length(text_value) > 0,
            ),
            text_value,
        ),
        else_=None,
    )


def _metadata_text(field: str):
    return _metadata_text_expression(Run.run_metadata, field)


def _metadata_number_expression(metadata, field: str, numeric_type):
    text_value = metadata[field].astext
    valid = func.jsonb_typeof(metadata[field]) == "number"
    if field == "scale_l":
        numeric_value = cast(text_value, Numeric)
        max_double = cast(literal(MAX_DOUBLE_PRECISION), Numeric)
        valid = and_(
            valid,
            numeric_value >= -max_double,
            numeric_value <= max_double,
        )
    elif numeric_type is BigInteger:
        numeric_value = cast(text_value, Numeric)
        valid = and_(
            valid,
            text_value.op("~")(INTEGER_JSON_PATTERN),
            numeric_value >= MIN_SEED,
            numeric_value <= MAX_SEED,
        )
    return case(
        (valid, cast(text_value, numeric_type)),
        else_=None,
    )


def _metadata_number(field: str, numeric_type):
    return _metadata_number_expression(Run.run_metadata, field, numeric_type)


def _valid_string_array(value):
    return and_(
        func.jsonb_typeof(value) == "array",
        not_(
            func.jsonb_path_exists(
                value,
                cast(
                    literal('$[*] ? (@.type() != "string" || @ == "")'),
                    JSONPATH,
                ),
            )
        ),
    )


def _metadata_tags_expression(metadata):
    tags = metadata["tags"]
    return case(
        (_valid_string_array(tags), tags),
        else_=None,
    )


def _metadata_tags():
    return _metadata_tags_expression(Run.run_metadata)


def _apply_run_discovery_filters(query, filters: RunDiscoveryFilters):
    if filters.ids:
        query = query.filter(Run.id.in_(filters.ids))
    if filters.statuses:
        query = query.filter(Run.status.in_(filters.statuses))
    else:
        # Archived runs are hidden from the list and facets unless a caller names the status.
        query = query.filter(Run.status != ARCHIVED_RUN_STATUS)
    if filters.experiment_id is not None:
        query = query.filter(Run.experiment_id == filters.experiment_id)
    if filters.unassigned:
        query = query.filter(Run.experiment_id.is_(None))
    if filters.search is not None:
        escaped = filters.search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        query = query.filter(
            or_(
                Run.name.ilike(pattern, escape="\\"),
                Run.description.ilike(pattern, escape="\\"),
            )
        )
    for field in DISCOVERY_STRING_FIELDS:
        value = getattr(filters, field)
        if value is not None:
            query = query.filter(_metadata_text(field) == value)
    if filters.seed is not None:
        query = query.filter(_metadata_number("seed", BigInteger) == filters.seed)
    if filters.scale_l_min is not None:
        query = query.filter(_metadata_number("scale_l", Float) >= filters.scale_l_min)
    if filters.scale_l_max is not None:
        query = query.filter(_metadata_number("scale_l", Float) <= filters.scale_l_max)
    if filters.started_after is not None:
        query = query.filter(Run.run_start_ts_utc >= filters.started_after)
    if filters.started_before is not None:
        query = query.filter(Run.run_start_ts_utc < filters.started_before)
    raw_tags = Run.run_metadata["tags"]
    for tag in filters.tags:
        query = query.filter(
            _valid_string_array(raw_tags),
            raw_tags.contains([tag]),
        )
    return query


# `program`, `site` and `scale_l` sort by the same JSONB extraction the filters and summary
# columns use. `duration_hours` has no measurement-extent fallback (`_measured_durations`):
# that is a grouped scan of measurements, and ORDER BY would run it over the whole corpus.
_RUN_SORT_EXPRESSIONS = {
    "name": Run.name,
    "status": Run.status,
    "start_time": Run.run_start_ts_utc,
    "end_time": Run.run_end_ts_utc,
    "duration_hours": Run.run_end_ts_utc - Run.run_start_ts_utc,
    "created_at": Run.created_at,
    "program": _metadata_text("program"),
    "site": _metadata_text("site"),
    "scale_l": _metadata_number("scale_l", Float),
}
DEFAULT_RUN_SORT: RunSortField = "created_at"
DEFAULT_RUN_SORT_ORDER: RunSortOrder = "desc"


def _run_sort_criteria(sort: RunSortField, order: RunSortOrder) -> list:
    """ORDER BY for the run list: the requested field, then `id DESC` as the tiebreaker.

    The tiebreaker is required: paging is offset-based, so ties must keep a stable order
    between requests. `nullslast` is required: Postgres puts NULLs first in a DESC sort.
    """
    expression = _RUN_SORT_EXPRESSIONS[sort]
    directed = expression.desc() if order == "desc" else expression.asc()
    return [nullslast(directed), Run.id.desc()]


def _run_summary_columns():
    return (
        Run.id.label("id"),
        Run.name.label("name"),
        Run.status.label("status"),
        Run.data_revision.label("data_revision"),
        Run.timezone.label("timezone"),
        Run.origin_ts_utc.label("origin_ts_utc"),
        Run.origin_kind.label("origin_kind"),
        Run.run_start_ts_utc.label("run_start_ts_utc"),
        Run.run_end_ts_utc.label("run_end_ts_utc"),
        Run.created_at.label("created_at"),
        Run.experiment_id.label("experiment_id"),
        *(_metadata_text(field).label(field) for field in DISCOVERY_STRING_FIELDS),
        _metadata_number("scale_l", Float).label("scale_l"),
        _metadata_number("seed", BigInteger).label("seed"),
        _metadata_tags().label("tags"),
    )


SECONDS_PER_HOUR = 3600.0


def _duration_from_timestamps(start: datetime | None, end: datetime | None) -> float | None:
    """Hours between a run's absolute start and end, or None when either is missing.

    A negative span means the two columns disagree and is returned as None.
    """
    if start is None or end is None:
        return None
    hours = (end - start).total_seconds() / SECONDS_PER_HOUR
    return hours if hours >= 0 else None


def _measured_durations(db: Session, actor: Principal, run_ids: list) -> dict[str, float]:
    """Elapsed hours per run, from the extent of its curated `time_hours` axis."""
    if not run_ids:
        return {}
    rows = (
        scope_workspace_query(
            db.query(
                Measurement.run_id,
                func.min(Measurement.time_hours),
                func.max(Measurement.time_hours),
            ),
            Measurement.workspace_id,
            actor,
        )
        .filter(
            Measurement.run_id.in_(run_ids),
            Measurement.quality.in_(DEFAULT_QUALITY_FILTER),
        )
        .group_by(Measurement.run_id)
        .all()
    )
    durations: dict[str, float] = {}
    for run_id, lowest, highest in rows:
        if lowest is None or highest is None:
            continue
        span = float(highest) - float(lowest)
        # `>`, not `>=`: a single reading has extent zero, which is not a duration.
        if span > 0:
            durations[str(run_id)] = span
    return durations


def _run_summary_from_row(row) -> RunSummary:
    return RunSummary(
        id=str(row.id),
        name=row.name,
        status=row.status,
        data_revision=row.data_revision,
        timezone=row.timezone,
        origin_ts_utc=row.origin_ts_utc,
        origin_kind=row.origin_kind,
        run_start_ts_utc=row.run_start_ts_utc,
        run_end_ts_utc=row.run_end_ts_utc,
        created_at=row.created_at,
        experiment_id=str(row.experiment_id) if row.experiment_id else None,
        program=row.program,
        site=row.site,
        scale_l=row.scale_l,
        organism=row.organism,
        product=row.product,
        model_key=row.model_key,
        operation_mode=row.operation_mode,
        anomaly_profile=row.anomaly_profile,
        campaign=row.campaign,
        seed=row.seed,
        tags=row.tags,
        duration_hours=_duration_from_timestamps(row.run_start_ts_utc, row.run_end_ts_utc),
    )


def _run_summary_from_model(run: Run) -> RunSummary:
    metadata = run.run_metadata or {}
    tags = metadata.get("tags")
    return RunSummary(
        id=str(run.id),
        name=run.name,
        status=run.status,
        data_revision=run.data_revision,
        timezone=run.timezone,
        origin_ts_utc=run.origin_ts_utc,
        origin_kind=run.origin_kind,
        run_start_ts_utc=run.run_start_ts_utc,
        run_end_ts_utc=run.run_end_ts_utc,
        created_at=run.created_at,
        experiment_id=str(run.experiment_id) if run.experiment_id else None,
        **{
            field: value
            if isinstance((value := metadata.get(field)), str) and len(value) > 0
            else None
            for field in DISCOVERY_STRING_FIELDS
        },
        scale_l=(
            value
            if isinstance((value := metadata.get("scale_l")), int | float)
            and not isinstance(value, bool)
            and -float(MAX_DOUBLE_PRECISION) <= value <= float(MAX_DOUBLE_PRECISION)
            else None
        ),
        seed=(
            value
            if isinstance((value := metadata.get("seed")), int)
            and not isinstance(value, bool)
            and MIN_SEED <= value <= MAX_SEED
            else None
        ),
        tags=(
            tags
            if isinstance(tags, list) and all(isinstance(tag, str) and len(tag) > 0 for tag in tags)
            else None
        ),
        # No measurement-extent fallback here; the list route fills it in with one grouped
        # query for the whole page.
        duration_hours=_duration_from_timestamps(run.run_start_ts_utc, run.run_end_ts_utc),
    )


def _facet_statements(filtered_runs):
    statements = []
    metadata = filtered_runs.c.metadata
    for field in (*DISCOVERY_STRING_FIELDS[:2], "scale_l", *DISCOVERY_STRING_FIELDS[2:], "seed"):
        if field == "scale_l":
            grouped_value = _metadata_number_expression(metadata, field, Numeric)
        elif field == "seed":
            grouped_value = _metadata_number_expression(metadata, field, BigInteger)
        else:
            grouped_value = _metadata_text_expression(metadata, field)
        value = cast(grouped_value, String)
        statements.extend(
            (
                select(
                    literal(field).label("field"),
                    value.label("value"),
                    func.count(func.distinct(filtered_runs.c.id)).label("count"),
                    literal(False).label("missing"),
                )
                .select_from(filtered_runs)
                .where(grouped_value.is_not(None))
                .group_by(grouped_value),
                select(
                    literal(field).label("field"),
                    cast(literal(None), String).label("value"),
                    func.count().label("count"),
                    literal(True).label("missing"),
                )
                .select_from(filtered_runs)
                .where(grouped_value.is_(None)),
            )
        )

    tags = metadata["tags"]
    safe_tags = case(
        (_valid_string_array(tags), tags),
        else_=cast(literal("[]"), JSONB),
    )
    tag_values = func.jsonb_array_elements_text(safe_tags).table_valued("value").lateral()
    statements.extend(
        (
            select(
                literal("tags").label("field"),
                tag_values.c.value.label("value"),
                func.count(func.distinct(filtered_runs.c.id)).label("count"),
                literal(False).label("missing"),
            )
            .select_from(filtered_runs.join(tag_values, true()))
            .group_by(tag_values.c.value),
            select(
                literal("tags").label("field"),
                cast(literal(None), String).label("value"),
                func.count().label("count"),
                literal(True).label("missing"),
            )
            .select_from(filtered_runs)
            .where(
                case(
                    (_valid_string_array(tags), func.jsonb_array_length(tags)),
                    else_=0,
                )
                == 0
            ),
        )
    )
    return statements


def _facet_value(field: str, value: str) -> str | float | int:
    if field == "scale_l":
        return float(value)
    if field == "seed":
        return int(value)
    return value


def _comparison_warning(
    code: AnalysisWarningCode,
    message: str,
    **detail: JsonValue,
) -> RunComparisonWarning:
    warning = analysis_warning_snapshot(code=code, message=message, detail=detail)
    return RunComparisonWarning(**warning)


def _aligned_time_hours(
    row: RetainedMeasurementRow,
    anchor_ts: datetime | None,
) -> float:
    """Return one point's hours from the anchor, or its persisted run-relative hours."""
    if anchor_ts is None:
        return row.time_hours
    # No None guard: an anchored series holding a point without ts_utc is excluded before
    # it reaches here, and a fallback to run-relative hours would mix two frames (#638).
    return (row.ts_utc - anchor_ts).total_seconds() / 3600


def _canonical_job_step_details(
    db: Session,
    actor: Principal,
    run_id: str,
) -> list[dict]:
    """Read the step details of the completed job behind each data source's rows.

    Ingestion records its per-run summaries on the job, so a warning costs one small
    payload per data source instead of an aggregate over the run's curated measurements
    on every request. Rows with no ingestion lineage contribute nothing, because
    nothing recorded a summary for them.
    """
    canonical_jobs = (
        scope_workspace_query(
            db.query(IngestionJob.step_details),
            DataSource.workspace_id,
            actor,
        )
        .join(DataSource, IngestionJob.data_source_id == DataSource.id)
        .filter(DataSource.run_id == run_id, IngestionJob.status == "completed")
        .distinct(IngestionJob.data_source_id)
        .order_by(
            IngestionJob.data_source_id,
            IngestionJob.created_at.desc(),
            IngestionJob.id.desc(),
        )
        .all()
    )
    return [step_details or {} for (step_details,) in canonical_jobs]


def _duplicate_time_warnings(job_details: Sequence[dict]) -> list[RunDataWarning]:
    """Warn when curated rows of one metric share a relative time."""
    duplicate_rows = 0
    detail: list[RunDataDuplicateTime] = []
    for step_details in job_details:
        summary = (step_details.get("validate") or {}).get("duplicate_time") or {}
        duplicate_rows += summary.get("row_count") or 0
        detail.extend(RunDataDuplicateTime(**group) for group in summary.get("groups") or [])

    if not duplicate_rows:
        return []
    detail.sort(key=lambda group: (group.metric, str(group.acquisition_id or ""), group.time_hours))
    return [
        RunDataWarning(
            code="duplicate_timestamp",
            message=(
                f"{duplicate_rows} curated rows share a time with another row of the same metric"
            ),
            count=duplicate_rows,
            detail=detail[:DUPLICATE_TIME_DETAIL_LIMIT],
        )
    ]


def _unresolved_unit_warnings(job_details: Sequence[dict]) -> list[RunDataWarning]:
    """Warn about columns whose unit the pipeline could not use.

    A symbol that resolved to nothing and a unit on another dimension are both
    normalized with their reported unit intact and never curated, so they are absent
    from the response and would otherwise be invisible (#634, #637). Each detail entry
    carries the reason.
    """
    unresolved_rows = 0
    detail: list[RunDataUnresolvedUnit] = []
    for step_details in job_details:
        summary = (step_details.get("normalize") or {}).get("unresolved_units") or {}
        unresolved_rows += summary.get("row_count") or 0
        detail.extend(RunDataUnresolvedUnit(**column) for column in summary.get("columns") or [])

    if not unresolved_rows:
        return []
    detail.sort(key=lambda column: (column.column_name, column.reason))
    return [
        RunDataWarning(
            code="unit_unresolved",
            message=(
                f"{unresolved_rows} rows in {len(detail)} columns report a unit the "
                "pipeline could not use, and are not plotted"
            ),
            count=unresolved_rows,
            detail=detail,
        )
    ]


def _run_data_warnings(db: Session, actor: Principal, run_id: str) -> list[RunDataWarning]:
    """Collect every run-level warning about the curated rows behind a data response."""
    job_details = _canonical_job_step_details(db, actor, run_id)
    return _duplicate_time_warnings(job_details) + _unresolved_unit_warnings(job_details)


def _no_curated_measurement_warnings(
    db: Session,
    actor: Principal,
    *,
    run_ids: list[str],
    runs_with_points: set[str],
) -> list[RunComparisonWarning]:
    """Warn for every compared run that holds no curated measurements at all.

    Counts curated rows, not the filtered result, so "never ingested" and "filters
    dropped every point" stay distinguishable.
    """
    candidates = [run_id for run_id in run_ids if run_id not in runs_with_points]
    if not candidates:
        return []

    curated_counts = {
        str(run_id): count
        for run_id, count in scope_workspace_query(
            db.query(Measurement.run_id, func.count(Measurement.id)),
            Measurement.workspace_id,
            actor,
        )
        .filter(Measurement.run_id.in_(candidates))
        .group_by(Measurement.run_id)
        .all()
    }
    empty_run_ids = [run_id for run_id in candidates if curated_counts.get(run_id, 0) == 0]
    if not empty_run_ids:
        return []

    unresolved_by_run = {
        str(run_id): count
        for run_id, count in db.query(DataSource.run_id, func.count(MetricMapping.id))
        .join(MetricMapping, MetricMapping.data_source_id == DataSource.id)
        .filter(
            DataSource.run_id.in_(empty_run_ids),
            MetricMapping.measurement_type_id.is_(None),
        )
        .group_by(DataSource.run_id)
        .all()
    }

    return [
        _comparison_warning(
            AnalysisWarningCode.NO_CURATED_MEASUREMENTS,
            f"Run '{run_id}' has no curated measurements; its upload produced no mapped columns.",
            run_id=run_id,
            unresolved_mapping_count=unresolved_by_run.get(run_id, 0),
        )
        for run_id in empty_run_ids
    ]


def _process_phase_read(phase: ProcessPhase) -> ProcessPhaseRead:
    return ProcessPhaseRead(
        id=phase.id,
        run_id=phase.run_id,
        phase_type=phase.phase_type,
        start_event_id=phase.start_event_id,
        end_event_id=phase.end_event_id,
        start_ts_utc=phase.start_ts_utc,
        end_ts_utc=phase.end_ts_utc,
        start_time_hours=phase.start_time_hours,
        end_time_hours=phase.end_time_hours,
        description=phase.description,
        metadata=phase.phase_metadata,
        created_at=phase.created_at,
        updated_at=phase.updated_at,
    )


def _phase_audit_payload(phase: ProcessPhase) -> dict:
    return {
        "run_id": str(phase.run_id),
        "phase_type": phase.phase_type,
        "start_event_id": str(phase.start_event_id) if phase.start_event_id else None,
        "end_event_id": str(phase.end_event_id) if phase.end_event_id else None,
        "start_ts_utc": str(phase.start_ts_utc) if phase.start_ts_utc else None,
        "end_ts_utc": str(phase.end_ts_utc) if phase.end_ts_utc else None,
        "start_time_hours": phase.start_time_hours,
        "end_time_hours": phase.end_time_hours,
        "description": phase.description,
        "metadata": phase.phase_metadata,
    }


def _get_run_or_404(db: Session, run_id: UUID) -> Run:
    run = db.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    return run


def _get_process_phase_or_404(db: Session, run_id: UUID, phase_id: UUID) -> ProcessPhase:
    phase = db.get(ProcessPhase, phase_id)
    if phase is None or phase.run_id != run_id:
        raise HTTPException(404, "Process phase not found")
    return phase


def _validate_phase_event(
    db: Session,
    run_id: UUID,
    event_id: UUID | None,
    field_name: str,
) -> None:
    if event_id is None:
        return
    event = (
        db.query(RunEvent)
        .filter(
            RunEvent.id == event_id,
            RunEvent.run_id == run_id,
        )
        .first()
    )
    if event is None:
        raise HTTPException(status_code=422, detail=f"{field_name} not found")


def _validate_phase_interval(
    *,
    start_event_id: UUID | None,
    start_ts_utc: datetime | None,
    end_ts_utc: datetime | None,
    start_time_hours: float | None,
    end_time_hours: float | None,
) -> None:
    if start_event_id is None and start_ts_utc is None and start_time_hours is None:
        raise HTTPException(
            status_code=422,
            detail="process phase requires start_event_id, start_ts_utc, or start_time_hours",
        )
    if start_ts_utc is not None and end_ts_utc is not None and end_ts_utc < start_ts_utc:
        raise HTTPException(
            status_code=422,
            detail="end_ts_utc must be greater than or equal to start_ts_utc",
        )
    if (
        start_time_hours is not None
        and end_time_hours is not None
        and end_time_hours < start_time_hours
    ):
        raise HTTPException(
            status_code=422,
            detail="end_time_hours must be greater than or equal to start_time_hours",
        )


def _run_detail(run: Run, db: Session) -> RunDetail:
    return RunDetail(
        catalog_fingerprint=scientific_catalog_fingerprint(db),
        id=str(run.id),
        name=run.name,
        description=run.description,
        status=run.status,
        data_revision=run.data_revision,
        timezone=run.timezone,
        origin_ts_utc=run.origin_ts_utc,
        origin_kind=run.origin_kind,
        run_start_ts_utc=run.run_start_ts_utc,
        run_end_ts_utc=run.run_end_ts_utc,
        metadata=run.run_metadata,
        experiment_id=str(run.experiment_id) if run.experiment_id else None,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


# Fields the server sets in response to a patched one, which the patch schema
# therefore does not name but the audit snapshot still has to carry.
RUN_AUDIT_SERVER_FIELDS = ("origin_kind",)


def _run_audit_payload(run: Run) -> dict:
    # Keyed on the patch schema so a newly patchable field cannot fall out of the audit
    # snapshot, plus the fields the server derives from one.
    return {
        field_name: getattr(run, field_name)
        for field_name in (*RunUpdate.model_fields, *RUN_AUDIT_SERVER_FIELDS)
    }


def _get_scoped_run_or_404(
    db: Session,
    run_id: str | UUID,
    actor: Principal,
    *,
    for_update: bool = False,
) -> Run:
    """Load a run only within the active workspace.

    Mutation paths pass ``for_update`` to hold a row lock: a flush writes only the touched
    attributes, so a concurrent write would make the audit row's ``after`` describe a
    state the run was never in.
    """
    try:
        scoped_id = run_id if isinstance(run_id, UUID) else UUID(str(run_id))
    except ValueError as exc:
        # A malformed id must look like a hidden run; unparsed it reaches Postgres as an
        # invalid uuid literal and 500s.
        raise workspace_not_found("Run not found") from exc
    query = scope_workspace_query(db.query(Run), Run.workspace_id, actor).filter(
        Run.id == scoped_id
    )
    if for_update:
        query = query.with_for_update()
    run = query.first()
    if run is None:
        raise workspace_not_found("Run not found")
    return run


@router.get(
    "/runs",
    response_model=RunListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_runs(
    request: Request,
    filters: RunDiscoveryFilters = Depends(_run_discovery_filters),
    sort: RunSortField = DEFAULT_RUN_SORT,
    order: RunSortOrder = DEFAULT_RUN_SORT_ORDER,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List workspace runs with server-side discovery filters, ordering and pagination."""
    with performance_phase("db_fetch") as phase:
        total_query = _apply_run_discovery_filters(
            scope_workspace_query(db.query(Run), Run.workspace_id, actor),
            filters,
        )
        total = total_query.count()
        summary_query = _apply_run_discovery_filters(
            scope_workspace_query(
                db.query(*_run_summary_columns()),
                Run.workspace_id,
                actor,
            ),
            filters,
        )
        rows = (
            summary_query.order_by(*_run_sort_criteria(sort, order))
            .offset(offset)
            .limit(limit)
            .all()
        )
        phase.annotate(row_count=len(rows))

    with performance_phase("python_transform"):
        summaries = [_run_summary_from_row(row) for row in rows]
    # Only runs without an absolute span, so a workspace with real timestamps never pays
    # for the measurement scan.
    without_timestamps = [
        row.id
        for row, summary in zip(rows, summaries, strict=True)
        if summary.duration_hours is None
    ]
    with performance_phase("db_fetch"):
        measured = _measured_durations(db, actor, without_timestamps)
    with performance_phase("python_transform") as phase:
        for summary in summaries:
            if summary.duration_hours is None:
                summary.duration_hours = measured.get(summary.id)
        phase.annotate(output_run_count=len(summaries))

    with performance_phase("response_model_validation"):
        return RunListResponse(
            runs=summaries,
            total=total,
            limit=limit,
            offset=offset,
        )


@router.get(
    "/runs/facets",
    response_model=RunFacetsResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_facets(
    request: Request,
    filters: RunDiscoveryFilters = Depends(_run_discovery_filters),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Return bounded workspace-local facets for the current run filters."""
    filtered_query = _apply_run_discovery_filters(
        scope_workspace_query(
            db.query(
                Run.id.label("id"),
                Run.run_metadata.label("metadata"),
            ),
            Run.workspace_id,
            actor,
        ),
        filters,
    )
    filtered_runs = filtered_query.cte("filtered_runs")
    rows = db.execute(union_all(*_facet_statements(filtered_runs))).all()
    buckets: dict[str, list[RunFacetBucket]] = {field: [] for field in DISCOVERY_FACET_FIELDS}
    missing_counts = {field: 0 for field in DISCOVERY_FACET_FIELDS}
    for row in rows:
        if row.missing:
            missing_counts[row.field] = row.count
            continue
        buckets[row.field].append(
            RunFacetBucket(
                value=_facet_value(row.field, row.value),
                count=row.count,
            )
        )
    for field in DISCOVERY_FACET_FIELDS:
        buckets[field].sort(key=lambda bucket: (-bucket.count, bucket.value))
        buckets[field] = buckets[field][:50]

    total = filtered_query.count()
    return RunFacetsResponse(
        total=total,
        facets=RunFacets(
            **{
                field: RunFacetField(
                    buckets=buckets[field],
                    missing_count=missing_counts[field],
                )
                for field in DISCOVERY_FACET_FIELDS
            }
        ),
    )


def _parse_summary_columns(
    columns: list[str] | None,
) -> list[tuple[str, RunSummaryAggregation]]:
    """Parse `metric:<code>:<aggregation>` column specs into (code, aggregation) pairs."""
    parsed: list[tuple[str, RunSummaryAggregation]] = []
    allowed: tuple[RunSummaryAggregation, ...] = ("last", "mean", "min", "max")
    for spec in columns or []:
        parts = spec.split(":")
        if len(parts) != 3 or parts[0] != "metric":
            raise HTTPException(
                status_code=422,
                detail="columns entries must look like metric:<code>:<aggregation>",
            )
        _, code, aggregation = parts
        if not code.strip():
            raise HTTPException(status_code=422, detail="columns entries need a metric code")
        if aggregation not in allowed:
            raise HTTPException(
                status_code=422,
                detail=f"aggregation must be one of: {', '.join(allowed)}",
            )
        pair: tuple[str, RunSummaryAggregation] = (code.strip(), aggregation)
        if pair not in parsed:
            parsed.append(pair)
    if len(parsed) > MAX_SUMMARY_COLUMNS:
        raise HTTPException(
            status_code=422,
            detail=f"at most {MAX_SUMMARY_COLUMNS} metric columns per request",
        )
    return parsed


def _summary_measurement_query(
    db: Session,
    actor: Principal,
    run_ids: list,
    codes: list[str],
    type_ids: Iterable[UUID],
    *,
    quality_filter: bool = True,
):
    """Base query over the curated measurements of some runs, for some metric codes."""
    return scope_workspace_query(
        db.query(Measurement.run_id.label("run_id")),
        Measurement.workspace_id,
        actor,
    ).filter(
        Measurement.run_id.in_(run_ids),
        metric_filter(codes, type_ids),
        *([Measurement.quality.in_(DEFAULT_QUALITY_FILTER)] if quality_filter else []),
    )


def _summary_quality_counts(db: Session, actor: Principal, run_ids: list) -> dict:
    """Curated measurement counts per run and quality flag, in one grouped scan."""
    rows = (
        scope_workspace_query(
            db.query(
                Measurement.run_id.label("run_id"),
                Measurement.quality.label("quality"),
                func.count().label("count"),
            ),
            Measurement.workspace_id,
            actor,
        )
        .filter(Measurement.run_id.in_(run_ids))
        .group_by(Measurement.run_id, Measurement.quality)
        .all()
    )
    counts: dict[str, dict[str, int]] = {}
    for row in rows:
        counts.setdefault(str(row.run_id), {})[row.quality] = row.count
    return counts


def _summary_mappings_to_review(db: Session, actor: Principal, run_ids: list) -> dict:
    """Unconfirmed metric mappings per run, across every data source the run has."""
    rows = (
        scope_workspace_query(
            db.query(
                DataSource.run_id.label("run_id"),
                func.count(MetricMapping.id).label("count"),
            ),
            DataSource.workspace_id,
            actor,
        )
        .join(MetricMapping, MetricMapping.data_source_id == DataSource.id)
        .filter(
            DataSource.run_id.in_(run_ids),
            MetricMapping.is_confirmed.is_(False),
        )
        .group_by(DataSource.run_id)
        .all()
    )
    return {str(row.run_id): row.count for row in rows}


def _summary_metric_aggregates(
    db: Session,
    actor: Principal,
    run_ids: list,
    codes: list[str],
    measurement_type_ids: Iterable[UUID],
    catalog_fingerprint: str,
) -> dict:
    """Every requested aggregation of every requested metric, in one grouped scan."""
    if not codes:
        return {}
    domain = measurement_series_statement(
        [
            _summary_measurement_query(
                db, actor, run_ids, codes, measurement_type_ids, quality_filter=False
            ).whereclause,
        ],
        catalog_fingerprint=catalog_fingerprint,
    ).cte("summary_measurement_domain")
    usable = and_(
        domain.c.value_numeric.isnot(None),
        domain.c.value_numeric != cast(literal("NaN"), Float),
        domain.c.quality.in_(DEFAULT_QUALITY_FILTER),
    )
    native = (
        select(
            *(domain.c[name] for name in SERIES_COLUMNS),
            domain.c.variable_name,
            domain.c.ineligibility_reason,
            func.count().label("row_count"),
            func.count().filter(usable).label("value_count"),
            func.min(domain.c.value_numeric).filter(usable).label("min"),
            func.max(domain.c.value_numeric).filter(usable).label("max"),
            func.avg(domain.c.value_numeric).filter(usable).label("mean"),
            func.array_agg(
                aggregate_order_by(
                    domain.c.value_numeric,
                    domain.c.time_hours.desc(),
                    *(domain.c[name] for name in ORIGIN_COLUMNS),
                )
            )
            .filter(usable)[1]
            .label("last"),
        )
        .group_by(
            *(domain.c[name] for name in SERIES_COLUMNS),
            domain.c.variable_name,
            domain.c.ineligibility_reason,
        )
        .cte("summary_native_series")
    )
    eligible = native.c.ineligibility_reason.is_(None)
    series_count = func.count().filter(eligible)
    statement = select(
        native.c.run_id,
        native.c.variable_name.label("code"),
        series_count.label("series_count"),
        func.coalesce(func.sum(native.c.row_count).filter(~eligible), 0).label("excluded_count"),
        func.coalesce(func.sum(native.c.value_count).filter(eligible), 0).label("value_count"),
        *(
            case(
                (series_count == 1, func.max(native.c[name]).filter(eligible)), else_=null()
            ).label(name)
            for name in ("min", "max", "mean", "last", "unit")
        ),
    ).group_by(native.c.run_id, native.c.variable_name)
    aggregates = {}
    for row in db.execute(statement):
        reason = (
            "multiple_series"
            if row.series_count > 1
            else (
                "no_eligible_series"
                if row.series_count == 0
                else "no_numeric_measurements"
                if row.value_count == 0
                else None
            )
        )
        aggregates[(str(row.run_id), row.code)] = {
            "min": row.min,
            "max": row.max,
            "mean": row.mean,
            "last": row.last,
            "unit": row.unit,
            "series_count": row.series_count,
            "numeric_observation_count": row.value_count,
            "unavailable_reason": reason,
            "excluded_observation_count": row.excluded_count,
        }
    return aggregates


def _summary_metric_reference(db: Session, codes: list[str]) -> tuple[dict, dict]:
    """Type ids and display names for requested codes, in one reference query."""
    if not codes:
        return {}, {}
    rows = (
        db.query(MeasurementType.code, MeasurementType.id, MeasurementType.name)
        .filter(MeasurementType.code.in_(codes))
        .all()
    )
    return (
        {row.code: row.id for row in rows},
        {row.code: row.name for row in rows},
    )


def _summary_sparklines(
    db: Session,
    actor: Principal,
    run_ids: list,
    code: str,
    measurement_type_ids: Iterable[UUID],
    catalog_fingerprint: str,
) -> dict:
    """Load SQL-decimated headline series for a page of runs in one statement."""
    filtered = measurement_series_statement(
        [
            _summary_measurement_query(
                db, actor, run_ids, [code], measurement_type_ids
            ).whereclause,
        ],
        catalog_fingerprint=catalog_fingerprint,
    ).cte("sparkline_filtered_measurements")
    points = retained_cte(filtered, SPARKLINE_MAX_POINTS, with_cadence=False)
    rows = db.execute(
        select(
            points.c.run_id,
            points.c.unit,
            points.c.time_hours,
            Measurement.value_numeric.label("value"),
            points.c.original_point_count,
        )
        .select_from(points)
        .join(Measurement, Measurement.id == points.c.measurement_id)
        .order_by(
            points.c.run_id,
            points.c.time_hours,
            *(points.c[name] for name in ORIGIN_COLUMNS),
            points.c.measurement_id,
        )
    ).all()

    sparklines: dict[str, RunSummarySparkline] = {}
    for row in rows:
        run_id = str(row.run_id)
        sparkline = sparklines.get(run_id)
        if sparkline is None:
            sparkline = RunSummarySparkline(
                times=[], values=[], original_point_count=row.original_point_count
            )
            sparklines[run_id] = sparkline
        sparkline.times.append(row.time_hours)
        sparkline.values.append(row.value)
    return sparklines


@router.get(
    "/runs/summary",
    response_model=RunSummaryResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_summaries(
    request: Request,
    ids: list[UUID] = Query(..., description="Run ids on the current page."),
    columns: list[str] | None = Query(
        None, description="Metric columns as metric:<code>:last|mean|min|max."
    ),
    sparkline: str | None = Query(
        None,
        description="Comma-separated headline-metric candidates, best first.",
    ),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
):
    """Summarise one page of runs: quality counts, a headline trend and metric columns.

    Runs the caller cannot see are omitted, not reported: a hidden run and a missing run
    must be indistinguishable, and a per-run 404 inside a batch would distinguish them.
    """
    if len(ids) > MAX_SUMMARY_RUNS:
        raise HTTPException(
            status_code=422,
            detail=f"at most {MAX_SUMMARY_RUNS} run ids per request",
        )
    requested = _parse_summary_columns(columns)
    candidates = [code.strip() for code in (sparkline or "").split(",") if code.strip()]

    visible = [
        row.id
        for row in scope_workspace_query(db.query(Run.id), Run.workspace_id, actor)
        .filter(Run.id.in_(ids))
        .order_by(Run.id)
        .all()
    ]
    if not visible:
        return RunSummaryResponse()

    catalog_fingerprint = scientific_catalog_fingerprint(db)
    quality = _summary_quality_counts(db, actor, visible)
    mappings = _summary_mappings_to_review(db, actor, visible)
    codes = sorted({code for code, _ in requested} | set(candidates))
    type_ids, names = _summary_metric_reference(db, codes)
    aggregates = _summary_metric_aggregates(
        db, actor, visible, codes, type_ids.values(), catalog_fingerprint
    )
    present_codes = {
        code
        for (_, code), aggregate in aggregates.items()
        if aggregate["numeric_observation_count"] > 0
    }
    headline = next((code for code in candidates if code in present_codes), None)
    headline_type_ids = [type_ids[headline]] if headline in type_ids else []
    eligible_headline_runs = [
        run_id
        for run_id in visible
        if headline and aggregates.get((str(run_id), headline), {}).get("series_count") == 1
    ]
    sparklines = (
        _summary_sparklines(
            db, actor, eligible_headline_runs, headline, headline_type_ids, catalog_fingerprint
        )
        if headline and eligible_headline_runs
        else {}
    )

    entries: list[RunSummaryEntry] = []
    for run_id in visible:
        key = str(run_id)
        counts = quality.get(key, {})
        entries.append(
            RunSummaryEntry(
                run_id=key,
                quality=RunSummaryQuality(
                    good=counts.get("good", 0),
                    suspect=counts.get("suspect", 0),
                    bad=counts.get("bad", 0),
                ),
                mappings_to_review=mappings.get(key, 0),
                sparkline=sparklines.get(key),
                sparkline_series_count=aggregates.get((key, headline), {}).get("series_count", 0),
                sparkline_unavailable_reason=aggregates.get((key, headline), {}).get(
                    "unavailable_reason"
                ),
                metrics=[
                    RunSummaryMetricValue(
                        code=code,
                        aggregation=aggregation,
                        value=aggregates.get((key, code), {}).get(aggregation),
                        unit=aggregates.get((key, code), {}).get("unit"),
                        series_count=aggregates.get((key, code), {}).get("series_count", 0),
                        unavailable_reason=aggregates.get((key, code), {}).get(
                            "unavailable_reason", "no_eligible_series"
                        ),
                        excluded_observation_count=aggregates.get((key, code), {}).get(
                            "excluded_observation_count", 0
                        ),
                    )
                    for code, aggregation in requested
                ],
            )
        )

    resolved_columns: list[RunSummaryColumn] = []
    for code, aggregation in requested:
        units = {
            aggregates[(str(run_id), code)]["unit"]
            for run_id in visible
            if (str(run_id), code) in aggregates
        }
        resolved_columns.append(
            RunSummaryColumn(
                code=code,
                name=names.get(code, code),
                aggregation=aggregation,
                unit=units.pop() if len(units) == 1 else None,
            )
        )

    headline_unit = {
        aggregates[(str(run_id), headline)]["unit"]
        for run_id in visible
        if headline and (str(run_id), headline) in aggregates
    }
    return RunSummaryResponse(
        sparkline_metric=(
            RunSummaryMetric(
                code=headline,
                name=names.get(headline, headline),
                unit=headline_unit.pop() if len(headline_unit) == 1 else None,
            )
            if headline
            else None
        ),
        columns=resolved_columns,
        runs=entries,
    )


@router.post(
    "/runs/compare",
    response_model=RunComparisonResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def compare_runs(
    request: Request,
    comparison: RunComparisonRequest,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
):
    """Compare persisted sparse time-series measurements across runs."""
    with performance_phase("db_fetch") as phase:
        runs = (
            scope_workspace_query(db.query(Run), Run.workspace_id, actor)
            .filter(Run.id.in_(comparison.run_ids))
            .all()
        )
        phase.annotate(run_count=len(runs))
    runs_by_id = {str(run.id): run for run in runs}
    missing_run_ids = [run_id for run_id in comparison.run_ids if run_id not in runs_by_id]
    if missing_run_ids:
        if not workspace_enforcement_enabled():
            raise HTTPException(
                status_code=404,
                detail={"message": "Run not found", "run_ids": missing_run_ids},
            )
        raise HTTPException(
            status_code=404,
            detail={"code": "comparison_runs_not_found"},
        )

    catalog_fingerprint = scientific_catalog_fingerprint(db)
    input_revisions = [
        RunDataRevision(run_id=run_id, data_revision=runs_by_id[run_id].data_revision)
        for run_id in comparison.run_ids
    ]
    if (
        comparison.expected_revisions is not None
        and any(
            expected.expected_data_revision != runs_by_id[str(expected.run_id)].data_revision
            for expected in comparison.expected_revisions
        )
    ) or (
        comparison.expected_catalog_fingerprint is not None
        and comparison.expected_catalog_fingerprint != catalog_fingerprint
    ):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "comparison_revision_mismatch",
                "current_revisions": [item.model_dump(mode="json") for item in input_revisions],
                "current_catalog_fingerprint": catalog_fingerprint,
            },
            headers={"Cache-Control": "private, no-store"},
        )
    identity = {
        "representation": "scientific-dataset-v2",
        "series_representation": SERIES_REPRESENTATION,
        "request": comparison.model_dump(
            mode="json", exclude={"expected_revisions", "expected_catalog_fingerprint"}
        ),
        "input_revisions": [item.model_dump(mode="json") for item in input_revisions],
        "catalog_fingerprint": catalog_fingerprint,
    }
    encoded_identity = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    fingerprint = hashlib.sha256(encoded_identity).hexdigest()
    metric_categories = {
        item["code"]: item["measurement_category"] for item in scientific_metric_definitions(db)
    }

    warnings: list[RunComparisonWarning] = []
    anchor_by_run: dict[str, datetime] = {}
    anchor_id_by_run: dict[str, UUID] = {}
    if comparison.event_anchor:
        with performance_phase("db_fetch") as phase:
            anchors = resolve_event_anchor_alignment_inputs(
                db,
                comparison.run_ids,
                comparison.event_anchor,
            )
            phase.annotate(anchor_count=len(anchors))
        for anchor in anchors:
            if anchor.status == "found" and anchor.event_ts_utc is not None:
                anchor_by_run[anchor.run_id] = anchor.event_ts_utc
                anchor_id_by_run[anchor.run_id] = UUID(str(anchor.event_id))
                continue
            warnings.append(
                _comparison_warning(
                    AnalysisWarningCode.MISSING_ANCHOR,
                    f"Run '{anchor.run_id}' is missing event anchor '{anchor.event_type}'.",
                    run_id=anchor.run_id,
                    event_anchor=anchor.event_type,
                    status=anchor.status,
                    event_id=anchor.event_id,
                )
            )

    phases_by_run: dict[str, list[ProcessPhase]] = {}
    if comparison.phase_filter:
        with performance_phase("db_fetch") as phase:
            phases = (
                db.query(ProcessPhase)
                .filter(
                    ProcessPhase.run_id.in_(comparison.run_ids),
                    ProcessPhase.phase_type == comparison.phase_filter,
                )
                .all()
            )
            phase.annotate(phase_count=len(phases))
        for phase in phases:
            phases_by_run.setdefault(str(phase.run_id), []).append(phase)
        for run_id in comparison.run_ids:
            if run_id not in phases_by_run:
                warnings.append(
                    _comparison_warning(
                        AnalysisWarningCode.MISSING_PHASE,
                        f"Run '{run_id}' has no phase '{comparison.phase_filter}'.",
                        run_id=run_id,
                        phase_filter=comparison.phase_filter,
                    )
                )

    allowed_qualities = normalize_quality_filter(
        comparison.quality,
        default=DEFAULT_QUALITY_FILTER,
    )

    with performance_phase("db_fetch") as phase:
        selection = select_retained_measurements(
            db,
            actor,
            catalog_fingerprint=catalog_fingerprint,
            run_ids=comparison.run_ids,
            max_points=comparison.max_points_per_series,
            metric_codes=comparison.metrics,
            qualities=allowed_qualities,
            phase_type=comparison.phase_filter,
        )
        phase.annotate(measurement_row_count=selection.hydrated_measurement_count)

    transformation = performance_phase("python_transform")
    grouped_rows: dict[tuple, list] = {}
    metric_display_names: dict[str, str] = {}
    metric_units: dict[str, set[str]] = {}
    metric_run_ids: dict[str, set[str]] = {}
    run_index = {run_id: index for index, run_id in enumerate(comparison.run_ids)}
    metadata_incomplete_counts = selection.metadata_incomplete_counts
    legacy_metric_identity_counts: dict[tuple[str, str], int] = {}
    missing_time_counts: dict[tuple[str, str], int] = {}
    non_numeric_counts: dict[tuple[str, str], int] = {}
    metric_methods: dict[str, set[str]] = {}
    metric_bases: dict[str, set[str]] = {}

    for metadata in selection.series_metadata:
        key = (metadata.run_id, metadata.variable_name)
        if metadata.legacy_identity_count:
            legacy_metric_identity_counts[key] = (
                legacy_metric_identity_counts.get(key, 0) + metadata.legacy_identity_count
            )
        if metadata.missing_time_count:
            missing_time_counts[key] = missing_time_counts.get(key, 0) + metadata.missing_time_count
        if metadata.non_numeric_count:
            non_numeric_counts[key] = non_numeric_counts.get(key, 0) + metadata.non_numeric_count
        if metadata.plottable_count:
            metric_run_ids.setdefault(metadata.variable_name, set()).add(metadata.run_id)
            if metadata.unit is not None:
                metric_units.setdefault(metadata.variable_name, set()).add(metadata.unit)
            if metadata.method is not None:
                metric_methods.setdefault(metadata.variable_name, set()).add(metadata.method)
            if metadata.basis is not None:
                metric_bases.setdefault(metadata.variable_name, set()).add(metadata.basis)

    for row in selection.rows:
        variable_name = row.variable_name
        grouped_rows.setdefault(row.key, []).append(row)
        metric_display_names.setdefault(variable_name, row.variable_display_name or variable_name)

    for run_id, count in sorted(
        metadata_incomplete_counts.items(),
        key=lambda item: run_index.get(item[0], len(run_index)),
    ):
        logger.warning(
            "Skipping comparison measurement rows with incomplete metadata",
            extra={"run_id": run_id, "row_count": count},
        )
        warnings.append(
            _comparison_warning(
                AnalysisWarningCode.METADATA_INCOMPLETE,
                f"Skipped {count} measurement row(s) without variable metadata.",
                run_id=run_id,
            )
        )

    for (run_id, variable_name), count in sorted(
        legacy_metric_identity_counts.items(),
        key=lambda item: (run_index.get(item[0][0], len(run_index)), item[0][1]),
    ):
        logger.warning(
            "Withholding comparison measurements without a joined metric identity",
            extra={
                "run_id": run_id,
                "variable_name": variable_name,
                "row_count": count,
            },
        )
        warnings.append(
            _comparison_warning(
                AnalysisWarningCode.LEGACY_METRIC_IDENTITY,
                f"Withheld {count} measurement row(s) "
                f"for '{variable_name}' because MeasurementType could not be joined.",
                run_id=run_id,
                variable_name=variable_name,
            )
        )

    for (run_id, variable_name), count in sorted(
        missing_time_counts.items(),
        key=lambda item: (run_index.get(item[0][0], len(run_index)), item[0][1]),
    ):
        logger.warning(
            "Skipping comparison measurement rows with missing relative time",
            extra={
                "run_id": run_id,
                "variable_name": variable_name,
                "row_count": count,
            },
        )
        warnings.append(
            _comparison_warning(
                AnalysisWarningCode.MISSING_RELATIVE_TIME,
                f"Skipped {count} measurement row(s) for '{variable_name}' without time_hours.",
                run_id=run_id,
                variable_name=variable_name,
            )
        )

    for (run_id, variable_name), count in sorted(
        non_numeric_counts.items(),
        key=lambda item: (run_index.get(item[0][0], len(run_index)), item[0][1]),
    ):
        logger.warning(
            "Skipping comparison measurement rows with non-numeric values",
            extra={
                "run_id": run_id,
                "variable_name": variable_name,
                "row_count": count,
            },
        )
        warnings.append(
            _comparison_warning(
                AnalysisWarningCode.NON_NUMERIC_SKIPPED,
                f"Skipped {count} measurement row(s) for '{variable_name}' without numeric values.",
                run_id=run_id,
                variable_name=variable_name,
            )
        )

    for variable_name in sorted(metric_display_names):
        units = metric_units.get(variable_name, set())
        if len(units) > 1:
            warnings.append(
                _comparison_warning(
                    AnalysisWarningCode.UNIT_MISMATCH,
                    f"Metric '{variable_name}' has multiple units; "
                    "values are returned without conversion.",
                    variable_name=variable_name,
                    units=sorted(units),
                )
            )
        if comparison.requested_unit and (not units or comparison.requested_unit not in units):
            warnings.append(
                _comparison_warning(
                    AnalysisWarningCode.UNSAFE_CONVERSION,
                    f"Metric '{variable_name}' was requested as "
                    f"'{comparison.requested_unit}' but conversion is not automatic.",
                    variable_name=variable_name,
                    requested_unit=comparison.requested_unit,
                    units=sorted(units),
                )
            )

    for variable_name, methods in sorted(metric_methods.items()):
        if len(methods) > 1:
            warnings.append(
                _comparison_warning(
                    AnalysisWarningCode.METHOD_MISMATCH,
                    f"Metric '{variable_name}' has multiple methods.",
                    variable_name=variable_name,
                    methods=sorted(methods),
                )
            )

    for variable_name, bases in sorted(metric_bases.items()):
        if len(bases) > 1:
            warnings.append(
                _comparison_warning(
                    AnalysisWarningCode.BASIS_MISMATCH,
                    f"Metric '{variable_name}' has multiple reporting bases.",
                    variable_name=variable_name,
                    bases=sorted(bases),
                )
            )

    series: list[RunComparisonSeries] = []
    excluded_series: dict[tuple, RunComparisonMissingReason] = {}
    anchored = comparison.event_anchor is not None and comparison.alignment != "absolute"
    views = {
        run_id: SeriesView(
            frame="absolute"
            if comparison.alignment == "absolute"
            else ("anchor_relative" if anchored and run_id in anchor_by_run else "run_relative"),
            run_origin_ts_utc=run.origin_ts_utc,
            run_origin_kind=run.origin_kind,
            anchor_event_id=anchor_id_by_run.get(run_id)
            if anchored and run_id in anchor_by_run
            else None,
            anchor_event_type=comparison.event_anchor
            if anchored and run_id in anchor_by_run
            else None,
            anchor_ts_utc=anchor_by_run.get(run_id) if anchored else None,
        )
        for run_id, run in runs_by_id.items()
    }
    discovered = {}
    for metadata in selection.series_metadata:
        if metadata.acquisition is None or metadata.measurement_type_id is None:
            continue
        if metadata.key not in discovered or metadata.ineligibility_reason is None:
            discovered[metadata.key] = metadata
    for exclusion in selection.quality_exclusions:
        identity = exclusion["identity"]
        discovered[identity.key] = identity
    for key, variable_rows in sorted(
        grouped_rows.items(),
        key=lambda item: (
            run_index[item[0][0]],
            item[1][0].variable_name,
            tuple(str(value or "") for value in item[0][1:]),
        ),
    ):
        run_id = variable_rows[0].run_id
        variable_name = variable_rows[0].variable_name
        first_row = variable_rows[0]
        original_point_count = first_row.original_point_count
        downsampled = original_point_count > len(variable_rows)
        anchor_ts = anchor_by_run.get(run_id) if anchored else None
        if anchored and anchor_ts is None:
            excluded_series[key] = "missing_anchor"
            continue
        if (
            anchor_ts is not None or comparison.alignment == "absolute"
        ) and first_row.missing_absolute_count:
            # Every anchored point comes from a persisted ts_utc. Deriving one here from a
            # run origin would place exactly the rows the ingestion pipeline refused to
            # place, against a relation nothing enforces (#638).
            missing_count = first_row.missing_absolute_count
            excluded_series[key] = "missing_absolute_timestamps"
            warnings.append(
                _comparison_warning(
                    AnalysisWarningCode.MISSING_ABSOLUTE_TIMESTAMPS,
                    f"Series '{variable_name}' for run '{run_id}' is excluded from "
                    f"'{comparison.event_anchor or comparison.alignment}' alignment: "
                    f"{missing_count} point(s) "
                    "have no ts_utc. Declaring a run origin persists one for the run's "
                    "relative-frame rows.",
                    run_id=run_id,
                    variable_name=variable_name,
                    event_anchor=comparison.event_anchor,
                    missing_point_count=missing_count,
                    acquisition_id=str(first_row.acquisition.id),
                )
            )
            continue
        point_records = [
            {
                "point": {
                    "observation_origin": row.observation_origin,
                    "time_hours": _aligned_time_hours(row, anchor_ts),
                    "ts_utc": row.ts_utc,
                    "value": row.value_numeric,
                    "quality": row.quality,
                },
                "gap_after": row.gap_after,
            }
            for row in variable_rows
        ]
        point_records.sort(key=lambda record: record["point"]["time_hours"])
        points = [record["point"] for record in point_records]

        series.append(
            RunComparisonSeries(
                descriptor=first_row.descriptor(catalog_fingerprint, views[run_id]),
                run_id=run_id,
                variable_name=variable_name,
                variable_display_name=first_row.variable_display_name or variable_name,
                unit=first_row.unit,
                points=points,
                median_interval_hours=first_row.median_interval_hours,
                gap_after=[record["gap_after"] for record in point_records],
                point_count=len(variable_rows),
                original_point_count=original_point_count,
                downsampled=downsampled,
                frame=(
                    "absolute"
                    if comparison.alignment == "absolute"
                    else "anchor_relative"
                    if anchor_ts is not None
                    else "run_relative"
                ),
                anchor_event_type=comparison.event_anchor if anchor_ts is not None else None,
            )
        )

        if downsampled:
            warnings.append(
                _comparison_warning(
                    AnalysisWarningCode.SERIES_DOWNSAMPLED,
                    f"Series '{variable_name}' for run '{run_id}' was "
                    f"downsampled from {original_point_count} to "
                    f"{len(variable_rows)} points.",
                    run_id=run_id,
                    variable_name=variable_name,
                    point_count=len(variable_rows),
                    original_point_count=original_point_count,
                )
            )

    metric_names = comparison.metrics or sorted(
        {
            *metric_display_names,
            *(metadata.variable_name for metadata in selection.series_metadata),
        }
    )
    returned_keys = set(grouped_rows) - set(excluded_series)
    missing_series = [
        RunComparisonMissingSeries(
            run_id=identity.run_id,
            variable_name=identity.variable_name,
            descriptor=identity.descriptor(catalog_fingerprint, views[identity.run_id]),
            reason=excluded_series.get(
                key,
                "ineligible_observations"
                if identity.ineligibility_reason
                else "no_numeric_measurements",
            ),
        )
        for key, identity in sorted(
            discovered.items(), key=lambda item: tuple(str(value or "") for value in item[0])
        )
        if key not in returned_keys
    ]
    discovered_pairs = {
        (identity.run_id, identity.variable_name) for identity in discovered.values()
    }
    ineligible_pairs = {
        (str(item["run_id"]), item["variable_name"]) for item in selection.eligibility_exclusions
    }
    missing_series.extend(
        RunComparisonMissingSeries(
            run_id=run_id,
            variable_name=variable_name,
            reason="ineligible_observations"
            if (run_id, variable_name) in ineligible_pairs
            else "no_numeric_measurements",
        )
        for run_id in comparison.run_ids
        for variable_name in metric_names
        if (run_id, variable_name) not in discovered_pairs
    )
    missing_series.sort(
        key=lambda item: (
            run_index[item.run_id],
            item.variable_name,
            str(item.descriptor.acquisition.id) if item.descriptor else "",
        )
    )
    transformation.annotate(
        input_row_count=selection.hydrated_measurement_count,
        output_series_count=len(series),
        output_point_count=sum(series_item.point_count for series_item in series),
    )
    transformation.finish()

    if comparison.compatibility_mode == "strict":
        strict_warnings = [
            warning for warning in warnings if warning.code in STRICT_COMPATIBILITY_WARNING_CODES
        ]
        if strict_warnings:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "Comparison compatibility check failed",
                    "warnings": [warning.model_dump(mode="json") for warning in strict_warnings],
                },
            )

    with performance_phase("db_fetch"):
        warnings.extend(
            _no_curated_measurement_warnings(
                db,
                actor,
                run_ids=comparison.run_ids,
                runs_with_points={key[0] for key in grouped_rows},
            )
        )

    with performance_phase("response_model_validation") as phase:
        response = RunComparisonResponse(
            series_representation=SERIES_REPRESENTATION,
            request=comparison,
            events=_comparison_events(db, comparison.run_ids),
            fingerprint=fingerprint,
            catalog_fingerprint=catalog_fingerprint,
            input_revisions=[
                RunDataRevision(
                    run_id=run.id,
                    data_revision=run.data_revision,
                )
                for run in (runs_by_id[run_id] for run_id in comparison.run_ids)
            ],
            alignment=RunComparisonAlignment(
                mode=comparison.alignment,
                x_field=("ts_utc" if comparison.alignment == "absolute" else "time_hours"),
            ),
            runs=[
                _run_summary_from_model(run)
                for run in (runs_by_id[run_id] for run_id in comparison.run_ids)
            ],
            metrics=[
                RunComparisonMetric(
                    measurement_category=metric_categories.get(variable_name),
                    variable_name=variable_name,
                    variable_display_name=metric_display_names.get(
                        variable_name,
                        variable_name,
                    ),
                    units=sorted(metric_units.get(variable_name, set())),
                    run_ids=sorted(
                        metric_run_ids.get(variable_name, set()),
                        key=lambda run_id: run_index.get(run_id, len(run_index)),
                    ),
                )
                for variable_name in sorted(metric_display_names)
            ],
            series=series,
            missing_series=missing_series,
            warnings=warnings,
            quality_filter=list(allowed_qualities),
            quality_exclusions=[
                _quality_exclusion_payload(item, catalog_fingerprint, views[str(item["run_id"])])
                for item in selection.quality_exclusions
            ],
            eligibility_exclusions=list(selection.eligibility_exclusions),
        )
        phase.annotate(warning_count=len(response.warnings))
        return response


@router.get(
    "/runs/{run_id}",
    response_model=RunDetail,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run(
    request: Request,
    run_id: str,
    response: Response,
    if_none_match: Annotated[str | None, Header()] = None,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Get detailed information about a specific run."""
    run = _get_scoped_run_or_404(db, run_id, actor)

    catalog_fingerprint = scientific_catalog_fingerprint(db)
    identity = (
        f"{run.id}:{run.data_revision}:{run.updated_at.isoformat()}:{catalog_fingerprint}"
    ).encode()
    etag = f'"{hashlib.sha256(identity).hexdigest()}"'
    cache_headers = {
        "Cache-Control": RUN_DETAIL_CACHE_CONTROL,
        "Vary": RUN_DATA_PRIVATE_VARY,
        "ETag": etag,
    }
    if if_none_match == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=cache_headers)
    for name, value in cache_headers.items():
        response.headers[name] = value

    return _run_detail(run, db)


@router.patch(
    "/runs/{run_id}",
    response_model=RunDetail,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def update_run(
    request: Request,
    run_id: str,
    run_update: RunUpdate,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Edit run details or declare the absolute origin used by elapsed time.

    Archiving stays on the admin-gated DELETE, so no status here can archive.
    """
    run = _get_scoped_run_or_404(db, run_id, actor, for_update=True)
    before = _run_audit_payload(run)

    updates = run_update.model_dump(exclude_unset=True)
    declared_origin = updates.pop("origin_ts_utc", None)
    origin_result = (
        None if declared_origin is None else declare_run_origin(db, run, declared_origin)
    )
    # Rows can leave their frame without the origin moving, so the revision has to
    # follow the rows as well as the columns.
    origin_published = origin_result is not None and (
        origin_result.changed or origin_result.rows_rebased > 0
    )
    for field_name, value in updates.items():
        setattr(run, field_name, value)
    after = _run_audit_payload(run)
    if after == before and not origin_published:
        # No state change, so no audit row: before == after would claim a mutation that
        # never ran.
        return _run_detail(run, db)
    db.flush()

    ctx = AuditContext.from_request(request, actor)
    audited = log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.RUN,
        target_id=str(run.id),
        before=before,
        after=after,
        workspace_id=run.workspace_id,
    )
    warn_if_audit_not_staged(
        audited,
        action=AuditAction.UPDATE,
        target_type=TargetType.RUN,
        target_id=str(run.id),
        operation="update_run",
        details={
            "workspace_id": str(run.workspace_id),
            "fields": sorted(run_update.model_fields_set),
        },
    )
    if origin_published:
        bump_run_data_revisions(
            db,
            workspace_id=run.workspace_id,
            run_ids=[run.id],
        )
    db.commit()
    db.refresh(run)

    return _run_detail(run, db)


@router.delete(
    "/runs/{run_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_workspace_admin)],
)
@limiter.limit(WRITE_LIMIT)
def archive_run(
    request: Request,
    run_id: str,
    reason: str | None = Query(
        None,
        max_length=500,
        description="Why the run is being archived. Recorded in the audit trail.",
    ),
    actor: Principal = Depends(require_workspace_admin),
    db: Session = Depends(get_db),
):
    """Archive a run. Nothing is hard-deleted, so the run stays restorable.

    ``reason`` is audit trail only, and optional on the wire so a client that predates
    the field can still archive.
    """
    run = _get_scoped_run_or_404(db, run_id, actor, for_update=True)
    if run.status == ARCHIVED_RUN_STATUS:
        # No state change, so no audit row: before == after would claim a mutation that
        # never ran.
        return None

    # `archive_reason` on both sides so before and after have the same shape.
    before = {**_run_audit_payload(run), "archive_reason": None}
    run.status = ARCHIVED_RUN_STATUS
    db.flush()

    ctx = AuditContext.from_request(request, actor)
    audited = log_event(
        db,
        ctx=ctx,
        action=AuditAction.DELETE,
        target_type=TargetType.RUN,
        target_id=str(run.id),
        before=before,
        after={**_run_audit_payload(run), "archive_reason": reason},
        workspace_id=run.workspace_id,
    )
    warn_if_audit_not_staged(
        audited,
        action=AuditAction.DELETE,
        target_type=TargetType.RUN,
        target_id=str(run.id),
        operation="archive_run",
        details={"workspace_id": str(run.workspace_id)},
    )
    db.commit()
    return None


def _quality_exclusion_payload(exclusion: dict, catalog_fingerprint: str, view: SeriesView) -> dict:
    return {
        "descriptor": exclusion["identity"].descriptor(catalog_fingerprint, view),
        "run_id": str(exclusion["run_id"]),
        "variable_name": exclusion["variable_name"],
        "unit": exclusion["unit"],
        "quality": exclusion["quality"],
        "count": exclusion["count"],
    }


def _comparison_events(db: Session, run_ids: list[str]) -> dict[str, list[RunEventSummary]]:
    """Read cohort annotations in the same snapshot as comparison curves."""
    result: dict[str, list[RunEventSummary]] = {run_id: [] for run_id in run_ids}
    for row in (
        db.query(RunEvent)
        .filter(RunEvent.run_id.in_(run_ids))
        .order_by(RunEvent.event_ts_utc.asc().nullsfirst(), RunEvent.created_at, RunEvent.id)
        .all()
    ):
        result[str(row.run_id)].append(
            RunEventSummary(
                id=str(row.id),
                event_type=row.event_type,
                event_ts_utc=row.event_ts_utc,
                time_source=row.time_source,
                description=row.description,
                created_at=row.created_at,
                created_by=row.created_by,
            )
        )
    return result


def _scientific_companions(
    db: Session,
    run_id: UUID,
    *,
    run: Run,
    catalog_fingerprint: str,
    metric_codes: list[str] | None,
    qualities: Sequence[str],
    start_hours: float | None,
    end_hours: float | None,
) -> dict:
    """Read independent assay observations and chart annotations in the same snapshot."""
    samples = db.query(Sample).filter(Sample.run_id == run_id)
    reason = case(
        (AssayResult.acquisition_id.is_(None), "acquisition_unresolved"),
        else_=assay_ineligibility_reason(AssayResult, catalogue_fingerprint=catalog_fingerprint),
    )
    projection = or_(
        AssayResult.measurement_id.isnot(None),
        and_(
            Acquisition.source_kind == "timeseries",
            AssayResult.observation_origin["kind"].astext == "source_cell",
        ),
    )
    assays = (
        _assay_result_query(db)
        .outerjoin(Acquisition, Acquisition.id == AssayResult.acquisition_id)
        .join(Sample, Sample.id == AssayResult.sample_id)
        .filter(AssayResult.run_id == run_id)
    )
    if metric_codes is not None:
        assays = assays.filter(
            MeasurementType.code.in_([code for code in metric_codes if "\x00" not in code])
        )
    if start_hours is not None:
        assays = assays.filter(Sample.sample_time_hours >= start_hours)
    if end_hours is not None:
        assays = assays.filter(Sample.sample_time_hours <= end_hours)
    projected_count = assays.filter(projection).count()
    independent = assays.filter(~func.coalesce(projection, false()))
    effective_unit = func.coalesce(AssayResult.canonical_unit_id, MeasurementType.default_unit_id)
    method = func.coalesce(AssayResult.method, MeasurementType.method)
    exclusion_columns = (
        AssayResult.run_id,
        AssayResult.acquisition_id,
        AssayResult.measurement_type_id,
        MeasurementType.code.label("variable_name"),
        effective_unit.label("unit_id"),
        reason.label("ineligibility_reason"),
    )
    eligibility_exclusions = [
        dict(row._mapping)
        for row in independent.with_entities(
            *exclusion_columns,
            func.count().label("count"),
        )
        .filter(reason.isnot(None))
        .group_by(*exclusion_columns)
        .all()
    ]
    quality_groups = (
        independent.with_entities(
            Acquisition,
            MeasurementType,
            effective_unit.label("unit_id"),
            method.label("method"),
            AssayResult.measurement_type_version,
            AssayResult.quality,
            func.count().label("count"),
        )
        .filter(reason.is_(None), AssayResult.quality.not_in(qualities))
        .group_by(
            Acquisition.id,
            MeasurementType.id,
            effective_unit,
            method,
            AssayResult.measurement_type_version,
            AssayResult.quality,
        )
        .all()
    )
    admitted = independent.filter(reason.is_(None), AssayResult.quality.in_(qualities))
    assay_total = admitted.count()
    assay_rows = admitted.add_columns(Acquisition).order_by(AssayResult.id).limit(5000).all()
    unit_ids = {row[1].default_unit_id for row in assay_rows}
    unit_ids.update(row.unit_id for row in quality_groups)
    unit_ids.update(row["unit_id"] for row in eligibility_exclusions)
    units = (
        dict(db.query(Unit.id, Unit.symbol).filter(Unit.id.in_(unit_ids - {None})).all())
        if unit_ids - {None}
        else {}
    )
    view = SeriesView(
        frame="run_relative", run_origin_ts_utc=run.origin_ts_utc, run_origin_kind=run.origin_kind
    )

    def descriptor(acquisition, metric, version, unit_id, effective_method):
        return SeriesDescriptor(
            acquisition=AcquisitionRead.model_validate(acquisition),
            metric_id=metric.id,
            metric_version=version,
            unit_id=unit_id,
            unit_symbol=units.get(unit_id),
            method=effective_method,
            basis=metric.basis,
            catalog_fingerprint=catalog_fingerprint,
            view=view,
        )

    assay_results = []
    for result, metric, unit, canonical_unit, acquisition in assay_rows:
        result_read = _assay_result_read(result, metric, unit, canonical_unit)
        result_read.descriptor = descriptor(
            acquisition,
            metric,
            result.measurement_type_version,
            result.canonical_unit_id or metric.default_unit_id,
            result.method or metric.method,
        )
        assay_results.append(result_read)
    quality_exclusions = [
        {
            "descriptor": descriptor(acquisition, metric, version, unit_id, effective_method),
            "run_id": str(run_id),
            "variable_name": metric.code,
            "unit": units.get(unit_id),
            "quality": quality,
            "count": count,
        }
        for (
            acquisition,
            metric,
            unit_id,
            effective_method,
            version,
            quality,
            count,
        ) in quality_groups
    ]
    for exclusion in eligibility_exclusions:
        exclusion["unit"] = units.get(exclusion["unit_id"])
    events = (
        db.query(RunEvent)
        .filter(RunEvent.run_id == run_id)
        .order_by(RunEvent.event_ts_utc.asc().nullsfirst(), RunEvent.created_at, RunEvent.id)
        .all()
    )
    phases = (
        db.query(ProcessPhase)
        .filter(ProcessPhase.run_id == run_id)
        .order_by(ProcessPhase.created_at, ProcessPhase.id)
        .all()
    )
    return {
        "samples": [_sample_read(row) for row in samples.order_by(Sample.id).limit(5000).all()],
        "assay_results": assay_results,
        "assay_projection_count": projected_count,
        "assay_eligibility_exclusions": eligibility_exclusions,
        "assay_quality_exclusions": quality_exclusions,
        "sample_total": samples.count(),
        "assay_result_total": assay_total,
        "events": [
            RunEventSummary(
                id=str(row.id),
                event_type=row.event_type,
                event_ts_utc=row.event_ts_utc,
                time_source=row.time_source,
                description=row.description,
                created_at=row.created_at,
                created_by=row.created_by,
            )
            for row in events
        ],
        "phases": [_process_phase_read(row) for row in phases],
    }


@router.get(
    "/runs/{run_id}/data",
    response_model=RunDataResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_data(
    request: Request,
    run_id: str,
    response: Response,
    series_representation: Annotated[SeriesRepresentation, Query()],
    max_points: int = Query(1000, ge=10, le=10000),
    quality: str | None = Query(None, description="Comma-separated quality values."),
    metrics: Annotated[
        list[str] | None,
        Query(description="Repeat for each exact public metric identifier."),
    ] = None,
    start_hours: Annotated[float | None, Query()] = None,
    end_hours: Annotated[float | None, Query()] = None,
    catalog: Annotated[str | None, Query(pattern="^[0-9a-f]{64}$")] = None,
    rev: Annotated[
        str | None,
        Query(description="Exact canonical run data revision expected by this read."),
    ] = None,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
):
    """Get time-series data for a run."""
    with performance_phase("db_fetch"):
        run = _get_scoped_run_or_404(db, run_id, actor)

    catalog_fingerprint = scientific_catalog_fingerprint(db)
    if catalog is not None and catalog != catalog_fingerprint:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "run_data_revision_mismatch",
                "current_data_revision": str(run.data_revision),
                "current_catalog_fingerprint": catalog_fingerprint,
            },
            headers={"Cache-Control": "private, no-store", "Vary": RUN_DATA_PRIVATE_VARY},
        )

    if rev is not None:
        try:
            requested_revision = parse_data_revision_wire(rev)
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=str(exc),
                headers={
                    "Cache-Control": RUN_DATA_REVALIDATE_CACHE_CONTROL,
                    "Vary": RUN_DATA_PRIVATE_VARY,
                },
            ) from exc
        if requested_revision != run.data_revision:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "run_data_revision_mismatch",
                    "current_data_revision": str(run.data_revision),
                    "current_catalog_fingerprint": catalog_fingerprint,
                },
                headers={
                    "Cache-Control": RUN_DATA_REVALIDATE_CACHE_CONTROL,
                    "Vary": RUN_DATA_PRIVATE_VARY,
                },
            )

    response.headers["Cache-Control"] = (
        RUN_DATA_IMMUTABLE_CACHE_CONTROL
        if rev is not None and catalog is not None
        else "private, no-store"
    )
    response.headers["Vary"] = RUN_DATA_PRIVATE_VARY

    try:
        allowed_qualities = normalize_quality_filter(
            parse_quality_filter(quality),
            default=DEFAULT_QUALITY_FILTER,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    selected_metrics: list[str] | None = None
    if metrics is not None:
        selected_metrics = []
        seen_metrics: set[str] = set()
        for raw_metric in metrics:
            metric = raw_metric.strip()
            if not metric:
                raise HTTPException(status_code=422, detail="metrics entries must not be blank")
            if metric not in seen_metrics:
                selected_metrics.append(metric)
                seen_metrics.add(metric)

    for name, bound in (("start_hours", start_hours), ("end_hours", end_hours)):
        if bound is not None and not math.isfinite(bound):
            raise HTTPException(status_code=422, detail=f"{name} must be finite")
    if start_hours is not None and end_hours is not None and start_hours > end_hours:
        raise HTTPException(
            status_code=422,
            detail="start_hours must be less than or equal to end_hours",
        )

    with performance_phase("db_fetch") as phase:
        selection = select_retained_measurements(
            db,
            actor,
            catalog_fingerprint=catalog_fingerprint,
            run_ids=[run_id],
            max_points=max_points,
            metric_codes=selected_metrics,
            qualities=allowed_qualities,
            start_hours=start_hours,
            end_hours=end_hours,
        )
        phase.annotate(row_count=selection.hydrated_measurement_count)
        warnings = _run_data_warnings(db, actor, run_id)

    transformation = performance_phase("python_transform")
    variables_dict: dict = {}
    view = SeriesView(
        frame="run_relative", run_origin_ts_utc=run.origin_ts_utc, run_origin_kind=run.origin_kind
    )

    for metadata in selection.series_metadata:
        if metadata.legacy_identity_count:
            logger.warning(
                "Using legacy metadata metric identity for run data measurement",
                extra={
                    "run_id": run_id,
                    "row_count": metadata.legacy_identity_count,
                    "variable_name": metadata.variable_name,
                },
            )

    for row in selection.rows:
        var_name = row.variable_name
        key = row.key

        if key not in variables_dict:
            variables_dict[key] = {
                "descriptor": row.descriptor(catalog_fingerprint, view),
                "observation_origins": [],
                "variable_name": var_name,
                "variable_display_name": row.variable_display_name or var_name,
                "unit": row.unit,
                "times": [],
                "values": [],
                "qualities": [],
                "median_interval_hours": row.median_interval_hours,
                "gap_after": [],
                "original_point_count": row.original_point_count,
            }
        variables_dict[key]["observation_origins"].append(row.observation_origin)
        variables_dict[key]["times"].append(row.time_hours)
        variables_dict[key]["values"].append(row.value_numeric)
        variables_dict[key]["qualities"].append(row.quality)
        variables_dict[key]["gap_after"].append(row.gap_after)

    variables: list[RunDataVariable] = []
    time_set: set[float] = set()
    for v in variables_dict.values():
        time_set.update(v["times"])
        variables.append(
            RunDataVariable(
                descriptor=v["descriptor"],
                observation_origins=v["observation_origins"],
                variable_name=v["variable_name"],
                variable_display_name=v["variable_display_name"],
                unit=v["unit"],
                times=v["times"],
                values=v["values"],
                qualities=v["qualities"],
                median_interval_hours=v["median_interval_hours"],
                gap_after=v["gap_after"],
                original_point_count=v["original_point_count"],
                downsampled=v["original_point_count"] > len(v["times"]),
            )
        )

    units_by_metric: dict[str, set[str | None]] = {}
    for variable in variables:
        units_by_metric.setdefault(variable.variable_name, set()).add(variable.unit)
    mixed = {metric: units for metric, units in units_by_metric.items() if len(units) > 1}
    if mixed:
        warnings.append(
            RunDataWarning(
                code="unit_mismatch",
                message=(
                    "Different stored units are returned as separate series; "
                    "values are not converted."
                ),
                count=sum(
                    variable.original_point_count
                    for variable in variables
                    if variable.variable_name in mixed
                ),
                detail=[
                    {
                        "metric": metric,
                        "units": sorted(units, key=lambda unit: (unit is not None, unit or "")),
                    }
                    for metric, units in sorted(mixed.items())
                ],
            )
        )

    # The union of per-variable grids, so it can exceed max_points by design.
    unified_time = sorted(time_set)

    downsampled = any(variable.downsampled for variable in variables)
    transformation.annotate(
        input_row_count=selection.hydrated_measurement_count,
        output_series_count=len(variables),
        output_point_count=sum(len(variable.times) for variable in variables),
    )
    transformation.finish()

    with performance_phase("response_model_validation"):
        return RunDataResponse(
            series_representation=SERIES_REPRESENTATION,
            run_id=str(run.id),
            catalog_fingerprint=catalog_fingerprint,
            **_scientific_companions(
                db,
                run.id,
                run=run,
                catalog_fingerprint=catalog_fingerprint,
                metric_codes=selected_metrics,
                qualities=allowed_qualities,
                start_hours=start_hours,
                end_hours=end_hours,
            ),
            metric_definitions=scientific_metric_definitions(db),
            data_revision=run.data_revision,
            origin_ts_utc=run.origin_ts_utc,
            origin_kind=run.origin_kind,
            unified_time=unified_time,
            variables=variables,
            quality_filter=list(allowed_qualities),
            quality_exclusions=[
                _quality_exclusion_payload(item, catalog_fingerprint, view)
                for item in selection.quality_exclusions
            ],
            eligibility_exclusions=list(selection.eligibility_exclusions),
            downsampled=downsampled,
            downsample_method="minmax" if downsampled else None,
            warnings=warnings,
        )


class _PreparedBundleResponse(FileResponse):
    """Release a private artifact even when delivery is cancelled before the first byte."""

    async def __call__(self, scope, receive, send):
        from pathlib import Path

        scope = {
            **scope,
            "extensions": {
                key: value
                for key, value in scope.get("extensions", {}).items()
                if key != "http.response.pathsend"
            },
        }
        try:
            await super().__call__(scope, receive, send)
        finally:
            Path(self.path).unlink(missing_ok=True)


@router.get(
    "/runs/{run_id}/export",
    response_class=FileResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def export_run_bundle(
    request: Request,
    run_id: str,
    include: str = Query(
        DEFAULT_COMPONENTS,
        description=f"Comma-separated bundle components: {', '.join(BUNDLE_COMPONENTS)}.",
    ),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Prepare a bounded run bundle in one snapshot, then release the database before delivery."""
    try:
        components = parse_bundle_components(include)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    path = None
    try:
        with scientific_read_session(db.get_bind()) as snapshot:
            run = _get_scoped_run_or_404(snapshot, run_id, actor)
            filename = bundle_filename(run)
            path = prepare_run_bundle(snapshot, actor, run, components)
    except (BundleTooLarge, ScientificReadUnavailable, SourceChecksumMismatch) as exc:
        if path is not None:
            path.unlink(missing_ok=True)
        code = (
            "run_export_too_large"
            if isinstance(exc, BundleTooLarge)
            else "source_checksum_mismatch"
            if isinstance(exc, SourceChecksumMismatch)
            else "scientific_read_unavailable"
        )
        raise HTTPException(
            status_code=413 if isinstance(exc, BundleTooLarge) else 503,
            detail={"code": code},
            headers={
                "Cache-Control": "private, no-store",
                **({"Retry-After": "1"} if isinstance(exc, ScientificReadUnavailable) else {}),
            },
        ) from exc
    except BaseException:
        if path is not None:
            path.unlink(missing_ok=True)
        raise
    return _PreparedBundleResponse(
        path,
        media_type="application/zip",
        filename=filename,
        headers={"Cache-Control": "private, no-store"},
    )


@router.get(
    "/runs/{run_id}/events",
    response_model=RunEventsResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_events(
    request: Request,
    run_id: str,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Get all events for a run."""
    run = _get_scoped_run_or_404(db, run_id, actor)

    events = (
        db.query(RunEvent)
        .filter(RunEvent.run_id == run_id)
        .order_by(RunEvent.event_ts_utc.asc().nullsfirst(), RunEvent.created_at.asc())
        .all()
    )

    return RunEventsResponse(
        run_id=str(run.id),
        events=[
            RunEventSummary(
                id=str(e.id),
                event_type=e.event_type,
                event_ts_utc=e.event_ts_utc,
                time_source=e.time_source,
                description=e.description,
                created_at=e.created_at,
                created_by=e.created_by,
            )
            for e in events
        ],
        total=len(events),
    )


@router.post(
    "/runs/{run_id}/events",
    response_model=RunEventMutationResponse,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def create_run_event(
    request: Request,
    run_id: str,
    event: RunEventCreate,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Create a new event for a run (requires authentication)."""
    run = _get_scoped_run_or_404(db, run_id, actor)

    ctx = AuditContext.from_request(request, actor)
    db_event = RunEvent(
        run_id=run.id,
        event_type=event.event_type,
        event_ts_utc=event.event_ts_utc,
        event_ts_raw=event.event_ts_raw,
        time_source=event.time_source,
        timezone=event.timezone,
        description=event.description,
        event_metadata=event.metadata,
        created_by=ctx.actor_name,
    )
    db.add(db_event)
    db.flush()

    log_event(
        db,
        ctx=ctx,
        action=AuditAction.CREATE,
        target_type=TargetType.RUN_EVENT,
        target_id=str(db_event.id),
        after={
            "run_id": str(run_id),
            "event_type": event.event_type,
            "event_ts_utc": str(event.event_ts_utc) if event.event_ts_utc else None,
        },
        workspace_id=run.workspace_id,
    )
    (revision,) = bump_run_data_revisions(
        db,
        workspace_id=run.workspace_id,
        run_ids=[run.id],
    )
    response = RunEventMutationResponse(
        id=str(db_event.id),
        event_type=db_event.event_type,
        event_ts_utc=db_event.event_ts_utc,
        time_source=db_event.time_source,
        description=db_event.description,
        created_at=db_event.created_at,
        created_by=db_event.created_by,
        data_revision=revision.data_revision,
    )
    db.commit()
    return response


@router.get(
    "/runs/{run_id}/phases",
    response_model=ProcessPhaseListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_phases(
    request: Request,
    run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List process phases for a run."""
    run = (
        _get_run_or_404(db, run_id)
        if not workspace_enforcement_enabled()
        else _get_scoped_run_or_404(db, run_id, actor)
    )
    phases = (
        db.query(ProcessPhase)
        .filter(ProcessPhase.run_id == run.id)
        .order_by(
            ProcessPhase.start_time_hours.asc().nullsfirst(),
            ProcessPhase.start_ts_utc.asc().nullsfirst(),
            ProcessPhase.created_at.asc(),
        )
        .all()
    )
    return ProcessPhaseListResponse(
        run_id=str(run.id),
        phases=[_process_phase_read(phase) for phase in phases],
        total=len(phases),
    )


@router.post(
    "/runs/{run_id}/phases",
    response_model=ProcessPhaseMutationResponse,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def create_run_phase(
    request: Request,
    run_id: UUID,
    phase: ProcessPhaseCreate,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Create a process phase for a run."""
    run = _get_scoped_run_or_404(db, run_id, actor)
    _validate_phase_event(db, run.id, phase.start_event_id, "start_event_id")
    _validate_phase_event(db, run.id, phase.end_event_id, "end_event_id")

    db_phase = ProcessPhase(
        run_id=run.id,
        phase_type=phase.phase_type,
        start_event_id=phase.start_event_id,
        end_event_id=phase.end_event_id,
        start_ts_utc=phase.start_ts_utc,
        end_ts_utc=phase.end_ts_utc,
        start_time_hours=phase.start_time_hours,
        end_time_hours=phase.end_time_hours,
        description=phase.description,
        phase_metadata=phase.metadata,
    )
    db.add(db_phase)
    db.flush()

    ctx = AuditContext.from_request(request, actor)
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.CREATE,
        target_type=TargetType.PROCESS_PHASE,
        target_id=str(db_phase.id),
        after=_phase_audit_payload(db_phase),
        workspace_id=run.workspace_id,
    )
    (revision,) = bump_run_data_revisions(
        db,
        workspace_id=run.workspace_id,
        run_ids=[run.id],
    )
    response = ProcessPhaseMutationResponse(
        **_process_phase_read(db_phase).model_dump(by_alias=True),
        data_revision=revision.data_revision,
    )
    db.commit()
    return response


@router.put(
    "/runs/{run_id}/phases/{phase_id}",
    response_model=ProcessPhaseMutationResponse,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def update_run_phase(
    request: Request,
    run_id: UUID,
    phase_id: UUID,
    phase_update: ProcessPhaseUpdate,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Update a process phase for a run."""
    run = _get_scoped_run_or_404(db, run_id, actor)
    phase = _get_process_phase_or_404(db, run.id, phase_id)
    before = _phase_audit_payload(phase)

    updates = phase_update.model_dump(exclude_unset=True)
    if "metadata" in updates:
        updates["phase_metadata"] = updates.pop("metadata")

    if "start_event_id" in updates:
        _validate_phase_event(db, run.id, updates["start_event_id"], "start_event_id")
    if "end_event_id" in updates:
        _validate_phase_event(db, run.id, updates["end_event_id"], "end_event_id")

    candidate = {
        "start_event_id": phase.start_event_id,
        "start_ts_utc": phase.start_ts_utc,
        "end_ts_utc": phase.end_ts_utc,
        "start_time_hours": phase.start_time_hours,
        "end_time_hours": phase.end_time_hours,
    }
    candidate.update({key: value for key, value in updates.items() if key in candidate})
    _validate_phase_interval(**candidate)

    for field_name, value in updates.items():
        setattr(phase, field_name, value)

    db.flush()
    ctx = AuditContext.from_request(request, actor)
    after = _phase_audit_payload(phase)
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.PROCESS_PHASE,
        target_id=str(phase.id),
        before=before,
        after=after,
        workspace_id=run.workspace_id,
    )
    data_revision = run.data_revision
    if before != after:
        (revision,) = bump_run_data_revisions(
            db,
            workspace_id=run.workspace_id,
            run_ids=[run.id],
        )
        data_revision = revision.data_revision
    response = ProcessPhaseMutationResponse(
        **_process_phase_read(phase).model_dump(by_alias=True),
        data_revision=data_revision,
    )
    db.commit()
    return response
