"""Endpoints for run-centric data access."""

import logging
import math
from dataclasses import dataclass
from itertools import chain
from datetime import datetime, timedelta, timezone
from collections.abc import Iterable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import (
    BigInteger,
    Float,
    Numeric,
    String,
    and_,
    case,
    cast,
    false,
    func,
    literal,
    not_,
    nullslast,
    or_,
    select,
    true,
    union_all,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, JSONPATH, aggregate_order_by
from sqlalchemy.orm import Session

from app.core.auth import workspace_enforcement_enabled
from app.core.authorization import (
    require_workspace_admin,
    require_workspace_scientist,
    require_workspace_technician,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.measurement_identity import (
    measurement_metric_identity,
    metric_code_expression,
    metric_filter,
    resolve_metric_type_ids,
    split_measurement_type_row,
)
from app.core.performance import performance_phase
from app.core.quality import parse_quality_filter
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import (
    AuditAction,
    DataSource,
    Measurement,
    MeasurementType,
    MetricMapping,
    ProcessPhase,
    Run,
    RunEvent,
    TargetType,
    Unit,
)
from app.schemas.auth import Principal
from app.schemas.runs import (
    ARCHIVED_RUN_STATUS,
    MAX_SEED,
    MAX_SUMMARY_COLUMNS,
    MAX_SUMMARY_RUNS,
    MIN_SEED,
    SPARKLINE_MAX_POINTS,
    RunComparisonAlignment,
    RunComparisonMetric,
    RunComparisonMissingSeries,
    RunComparisonRequest,
    RunComparisonResponse,
    RunComparisonSeries,
    RunComparisonWarning,
    RunDataResponse,
    RunDataVariable,
    RunDetail,
    RunEventCreate,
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
from app.services.downsample import downsample_series
from app.services.event_anchors import resolve_event_anchor_alignment_inputs
from app.services.run_export import (
    BUNDLE_COMPONENTS,
    DEFAULT_COMPONENTS,
    bundle_filename,
    iter_run_bundle,
    parse_bundle_components,
)

logger = logging.getLogger(__name__)
router = APIRouter()
# PostgreSQL sorts NaN as a value, while summary numerics require real-number semantics.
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
    # Bounds on Run.run_start_ts_utc, in UTC. `started_after` is inclusive and
    # `started_before` is exclusive; a date-only value names a whole day, so the upper
    # bound lands on the following midnight and `after=X, before=X` selects day X.
    #
    # A run with no absolute start is outside every window rather than inside all of
    # them: the chip says "started on or after 2024-07-01", and a run that never
    # recorded when it started cannot answer that.
    started_after: datetime | None = None
    started_before: datetime | None = None


def _parse_started_bound(
    value: str | None,
    field: str,
    *,
    end_of_day: bool = False,
) -> datetime | None:
    """Parse a `started_*` bound as UTC, treating a date-only value as a whole day.

    `run_start_ts_utc` is timestamptz, so a naive bound would be read in the database
    session's own zone and the window would move with it. A date-only upper bound
    advances to the following midnight and is applied exclusively, so that
    `after=2024-07-01&before=2024-07-01` selects exactly that day rather than only the
    runs that started at midnight.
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
    # Repeatable, so the filter bar can express "status is any of completed, failed" in one
    # chip. A single `?status=completed` still parses, which is what every existing link,
    # bookmark and test sends.
    status: list[str] | None = Query(None),
    # Strings, not datetimes: a date-only `2024-07-01` and an instant mean different
    # windows, and FastAPI's datetime coercion erases the difference by silently
    # choosing midnight for both.
    started_after: str | None = Query(None),
    started_before: str | None = Query(None),
    experiment_id: UUID | None = Query(None),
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
    normalized_statuses: list[str] = []
    for raw_status in status or []:
        normalized_status = raw_status.strip()
        if not normalized_status:
            raise HTTPException(status_code=422, detail="status values cannot be empty")
        if normalized_status not in normalized_statuses:
            normalized_statuses.append(normalized_status)
    after_bound = _parse_started_bound(started_after, "started_after")
    before_bound = _parse_started_bound(started_before, "started_before", end_of_day=True)
    # `>=`, not `>`: the upper bound is exclusive, and a date-only one has already been
    # advanced to the following midnight, so equal bounds are an empty window rather than
    # a narrow one. `after=2026-08-24&before=2026-08-23` — inverted by a day — landed on
    # exactly that equality and answered 200 with no runs, which reads as "the workspace
    # has none" rather than "that window is backwards". Same-day
    # `after=X&before=X` still asks for X's 24 hours, because the upper bound is X+1.
    if (
        after_bound is not None
        and before_bound is not None
        and after_bound >= before_bound
    ):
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
    if filters.statuses:
        query = query.filter(Run.status.in_(filters.statuses))
    else:
        # An archive has to read like a delete in the list and the facets, so it is
        # excluded unless a caller asks for that status by name.
        query = query.filter(Run.status != ARCHIVED_RUN_STATUS)
    if filters.experiment_id is not None:
        query = query.filter(Run.experiment_id == filters.experiment_id)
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


# The SQL each allowlisted sort field orders by.
#
# Three of them are not columns: `program`, `site` and `scale_l` live in the `metadata`
# JSONB (mapped as `Run.run_metadata`) and reuse the same typed extraction the discovery
# filters and the summary columns use, so a row sorts by exactly the value the list prints.
#
# `duration_hours` is the span between the run's absolute timestamps. It deliberately does
# not reproduce the measurement-extent fallback `_measured_durations` applies to a run that
# carries no timestamps at all: that fallback is a grouped scan of the measurements table,
# and a global ORDER BY would have to run it over the whole corpus for every page. Runs with
# no absolute span sort together at the end instead.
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
    """ORDER BY for the run list: the requested field, then `id` as the tiebreaker.

    `id DESC` trails every sort, not only the default one. Paging is offset-based, so two
    runs that tie on the sort field have to keep a stable relative order between requests
    or one row can appear on two pages while another appears on none.

    Nulls sink in both directions. Postgres floats them to the top of a DESC sort, which
    would put every run with no end time above every run that has one -- the rows with
    nothing to say about the ordering, first.
    """
    expression = _RUN_SORT_EXPRESSIONS[sort]
    directed = expression.desc() if order == "desc" else expression.asc()
    return [nullslast(directed), Run.id.desc()]


def _run_summary_columns():
    return (
        Run.id.label("id"),
        Run.name.label("name"),
        Run.status.label("status"),
        Run.timezone.label("timezone"),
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

    A negative span is discarded rather than shown: it means the two columns disagree,
    and "-3 h" on a run list is a worse answer than no answer.
    """
    if start is None or end is None:
        return None
    hours = (end - start).total_seconds() / SECONDS_PER_HOUR
    return hours if hours >= 0 else None


def _measured_durations(db: Session, actor: Principal, run_ids: list) -> dict[str, float]:
    """Elapsed hours per run, taken from the extent of its curated relative time axis.

    The fallback for runs ingested from a CSV of elapsed hours, which is most of them:
    the export carries `time_hours` and no wall-clock timestamps at all, so `run_start`
    and `run_end` are null and the list showed "--" for both.

    One grouped query over the ids on the page, not a correlated subquery per row.
    """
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
        .filter(Measurement.run_id.in_(run_ids))
        .group_by(Measurement.run_id)
        .all()
    )
    durations: dict[str, float] = {}
    for run_id, lowest, highest in rows:
        if lowest is None or highest is None:
            continue
        span = float(highest) - float(lowest)
        # A run with a single reading has a real extent of zero, which is not a duration
        # anyone wants shown as "0 h" -- it reads as "finished instantly".
        if span > 0:
            durations[str(run_id)] = span
    return durations


def _run_summary_from_row(row) -> RunSummary:
    return RunSummary(
        id=str(row.id),
        name=row.name,
        status=row.status,
        timezone=row.timezone,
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
        timezone=run.timezone,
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
        # Timestamps only here: this builds a summary from one already-loaded Run, and the
        # measurement extent is a grouped query the list route runs once for its whole page.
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


def _downsample_rows(rows: list, max_points: int) -> tuple[list, bool, int]:
    """Reduce a comparison series with the shared extrema-preserving downsampler.

    Returns:
        Tuple of (rows, downsampled, original_point_count).
    """
    # The helper works on (time, value) pairs, so row positions stand in for
    # times: comparison rows are already sorted and the mapping is exact.
    positions = [float(index) for index in range(len(rows))]
    values = [split_measurement_type_row(row)[0].value_numeric for row in rows]
    kept_positions, _, original_count = downsample_series(positions, values, max_points)
    kept = [rows[int(position)] for position in kept_positions]
    return kept, len(kept) < original_count, original_count


def _row_variable_metadata(row) -> tuple[str | None, str | None, str | None]:
    """Return variable identity from joined metric type with metadata fallback."""
    identity = measurement_metric_identity(row)
    return (
        identity.variable_name,
        identity.variable_display_name,
        identity.unit,
    )


def _comparison_warning(
    code: AnalysisWarningCode,
    message: str,
    **detail: JsonValue,
) -> RunComparisonWarning:
    warning = analysis_warning_snapshot(code=code, message=message, detail=detail)
    return RunComparisonWarning(**warning)


def _no_curated_measurement_warnings(
    db: Session,
    actor: Principal,
    *,
    run_ids: list[str],
    runs_with_points: set[str],
) -> list[RunComparisonWarning]:
    """Warn for every compared run that holds no curated measurements at all.

    An empty comparison used to come back with no diagnostic whatsoever, so the
    page could not tell "these runs were never ingested" from "the filters
    dropped every point". This distinguishes them at the source: it counts
    curated rows rather than the filtered result, and reports how many of the
    run's CSV columns are still unmapped so the reader knows where to look.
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
            f"Run '{run_id}' has no curated measurements; its upload produced no "
            "mapped columns.",
            run_id=run_id,
            unresolved_mapping_count=unresolved_by_run.get(run_id, 0),
        )
        for run_id in empty_run_ids
    ]


def _measurement_in_phase(measurement: Measurement, phases: list[ProcessPhase]) -> bool:
    if not phases:
        return False
    for phase in phases:
        if not _value_in_phase_interval(
            measurement.time_hours,
            phase.start_time_hours,
            phase.end_time_hours,
        ):
            continue
        if not _value_in_phase_interval(
            measurement.ts_utc,
            phase.start_ts_utc,
            phase.end_ts_utc,
        ):
            continue
        return True
    return False


def _value_in_phase_interval(value, start, end) -> bool:
    if start is None and end is None:
        return True
    if value is None:
        return False
    if start is not None and value < start:
        return False
    if end is not None and value > end:
        return False
    return True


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


def _run_detail(run: Run) -> RunDetail:
    return RunDetail(
        id=str(run.id),
        name=run.name,
        description=run.description,
        status=run.status,
        timezone=run.timezone,
        run_start_ts_utc=run.run_start_ts_utc,
        run_end_ts_utc=run.run_end_ts_utc,
        metadata=run.run_metadata,
        experiment_id=str(run.experiment_id) if run.experiment_id else None,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def _run_audit_payload(run: Run) -> dict:
    # Derived from the patch schema so a newly patchable field cannot quietly
    # fall out of the audited before/after snapshot.
    return {field_name: getattr(run, field_name) for field_name in RunUpdate.model_fields}


def _get_scoped_run_or_404(
    db: Session,
    run_id: str | UUID,
    actor: Principal,
    *,
    for_update: bool = False,
) -> Run:
    """Load a run only within the active workspace.

    Mutation paths pass ``for_update`` to hold a row lock for the rest of the
    transaction. Without it a concurrent writer can change the run between this
    load and the caller's flush, and because a flush only writes the attributes
    the caller touched, the audit row's ``after`` would describe a state the run
    was never in.
    """
    try:
        scoped_id = run_id if isinstance(run_id, UUID) else UUID(str(run_id))
    except ValueError as exc:
        # A malformed id has to be indistinguishable from a hidden one; left
        # unparsed it reaches Postgres as an invalid uuid literal and 500s.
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
    """List workspace runs with server-side discovery filters, ordering and pagination.

    Ordering is the server's job because the list is paged: a client can only reorder the
    50 rows it was sent, which is the wrong answer for "the oldest run in the workspace"
    (#560). `sort` names one of the allowlisted fields and `order` its direction; the
    defaults reproduce the newest-first order the list has always had.
    """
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
    # Only the rows that have no absolute span to report, so a workspace whose exports
    # carry real timestamps never pays for the measurement scan.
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
        return RunListResponse.model_validate(
            {
                "runs": summaries,
                "total": total,
                "limit": limit,
                "offset": offset,
            }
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



# --- Run summary -------------------------------------------------------------------
#
# The runs list needs three things the run row itself cannot say: how clean the run is,
# what its headline metric did, and what a chosen metric aggregates to. All three are
# scans of the measurements table, so they live on their own route rather than as a flag
# on `GET /runs`: the list is also read by the facets call, the command palette and the
# dashboard, and none of them should pay for a measurement scan to get a run's name.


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
):
    """Base query over the curated measurements of some runs, for some metric codes."""
    return (
        scope_workspace_query(
            db.query(Measurement.run_id.label("run_id")),
            Measurement.workspace_id,
            actor,
        )
        .filter(
            Measurement.run_id.in_(run_ids),
            metric_filter(codes, type_ids),
        )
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
) -> dict:
    """Every requested aggregation of every requested metric, in one grouped scan.

    `last` comes from `array_agg(... ORDER BY time_hours DESC)[1]` rather than a second
    `DISTINCT ON` pass, so four aggregations cost one query instead of two.
    """
    if not codes:
        return {}
    code = metric_code_expression().label("code")
    rows = (
        _summary_measurement_query(db, actor, run_ids, codes, measurement_type_ids)
        .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
        .add_columns(
            code,
            func.min(Measurement.value_numeric).label("min"),
            func.max(Measurement.value_numeric).label("max"),
            func.avg(Measurement.value_numeric).label("mean"),
            # `last` is the value at the largest curated time, taken from the same
            # grouped scan: a second DISTINCT ON pass would double the cost of a column.
            func.array_agg(
                aggregate_order_by(
                    Measurement.value_numeric,
                    Measurement.time_hours.desc(),
                ),
                type_=ARRAY(Float),
            )[1].label("last"),
            func.min(Unit.symbol).label("unit_low"),
            func.max(Unit.symbol).label("unit_high"),
            # SQL aggregates skip NULLs, so min == max would read "half these rows carry
            # no unit at all" as agreement. Counted separately to catch that.
            func.count(Unit.symbol).label("unit_rows"),
            func.count().label("value_rows"),
        )
        .outerjoin(Unit, Measurement.unit_id == Unit.id)
        .filter(SUMMARY_USABLE_NUMERIC_VALUE)
        .group_by(Measurement.run_id, code)
        .all()
    )
    aggregates: dict[tuple[str, str], dict] = {}
    for row in rows:
        aggregates[(str(row.run_id), row.code)] = {
            "min": row.min,
            "max": row.max,
            "mean": row.mean,
            "last": row.last,
            # Two different symbols under one metric on one run is a mapping problem,
            # and so is half the rows carrying none: the column reports no unit rather
            # than picking a side.
            "unit": (
                row.unit_low
                if row.unit_low == row.unit_high and row.unit_rows == row.value_rows
                else None
            ),
        }
    return aggregates


def _summary_metric_reference(db: Session, codes: list[str]) -> tuple[dict, dict]:
    """Type ids and display names for requested codes, in one reference query."""
    if not codes:
        return {}, {}
    rows = db.query(MeasurementType.code, MeasurementType.id, MeasurementType.name).filter(
        MeasurementType.code.in_(codes)
    ).all()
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
) -> dict:
    """Load SQL-decimated headline series for a page of runs in one statement."""
    usable = (
        _summary_measurement_query(db, actor, run_ids, [code], measurement_type_ids)
        .add_columns(
            Measurement.id.label("measurement_id"),
            Measurement.time_hours.label("time_hours"),
            Measurement.value_numeric.label("value"),
        )
        .filter(SUMMARY_USABLE_NUMERIC_VALUE)
        .statement.cte("sparkline_usable")
    )
    ordered = select(
        usable,
        func.row_number()
        .over(
            partition_by=usable.c.run_id,
            order_by=(usable.c.time_hours, usable.c.measurement_id),
        )
        .label("rn"),
        func.count().over(partition_by=usable.c.run_id).label("original_point_count"),
    ).cte("sparkline_ordered")
    interior_count = ordered.c.original_point_count - 2
    bucket_count = (SPARKLINE_MAX_POINTS - 2) // 2
    bucket_numerator = (ordered.c.rn - 1) * bucket_count + interior_count - 1
    bucket = (bucket_numerator // interior_count - 1).label("bucket")
    bucketed = (
        select(ordered, bucket)
        .where(
            ordered.c.original_point_count > SPARKLINE_MAX_POINTS,
            ordered.c.rn > 1,
            ordered.c.rn < ordered.c.original_point_count,
        )
        .cte("sparkline_bucketed")
    )
    ranked = select(
        bucketed,
        func.row_number()
        .over(
            partition_by=(bucketed.c.run_id, bucketed.c.bucket),
            order_by=(bucketed.c.value, bucketed.c.rn),
        )
        .label("min_rank"),
        func.row_number()
        .over(
            partition_by=(bucketed.c.run_id, bucketed.c.bucket),
            order_by=(bucketed.c.value.desc(), bucketed.c.rn),
        )
        .label("max_rank"),
    ).cte("sparkline_ranked")
    point_columns = (
        "run_id",
        "measurement_id",
        "time_hours",
        "value",
        "original_point_count",
    )
    points = union_all(
        select(*(ordered.c[name] for name in point_columns)).where(
            ordered.c.original_point_count <= SPARKLINE_MAX_POINTS
        ),
        select(*(ordered.c[name] for name in point_columns)).where(
            ordered.c.original_point_count > SPARKLINE_MAX_POINTS,
            or_(ordered.c.rn == 1, ordered.c.rn == ordered.c.original_point_count),
        ),
        select(*(ranked.c[name] for name in point_columns)).where(
            or_(ranked.c.min_rank == 1, ranked.c.max_rank == 1)
        ),
    ).cte("sparkline_points")
    rows = db.execute(
        select(
            points.c.run_id,
            points.c.time_hours,
            points.c.value,
            points.c.original_point_count,
        ).order_by(points.c.run_id, points.c.time_hours, points.c.measurement_id)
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
    db: Session = Depends(get_db),
):
    """Summarise one page of runs: quality counts, a headline trend and metric columns.

    The query count is bounded by construction: at most fifty runs and six metric columns
    per call, and one grouped scan per aggregation family rather than one query per run.

    The headline scan uses deterministic extrema-preserving SQL buckets, so it returns
    no more than the configured point limit per run without loading raw series into
    Python. Its metric is chosen from the aggregate scan rather than a separate query.

    Runs the caller cannot see are omitted from the response rather than reported. A
    hidden run and a run that does not exist have to be indistinguishable, and a per-run
    404 inside a batch would distinguish them.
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
        # Ordered so the response is reproducible; the client maps by id either way.
        .order_by(Run.id)
        .all()
    ]
    if not visible:
        return RunSummaryResponse()

    quality = _summary_quality_counts(db, actor, visible)
    mappings = _summary_mappings_to_review(db, actor, visible)
    codes = sorted({code for code, _ in requested} | set(candidates))
    type_ids, names = _summary_metric_reference(db, codes)
    aggregates = _summary_metric_aggregates(db, actor, visible, codes, type_ids.values())
    present_codes = {code for _, code in aggregates}
    # Page-level selection keeps one honest column header even when runs carry
    # different candidates.
    headline = next((code for code in candidates if code in present_codes), None)
    headline_type_ids = [type_ids[headline]] if headline in type_ids else []
    sparklines = (
        _summary_sparklines(db, actor, visible, headline, headline_type_ids)
        if headline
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
                metrics=[
                    RunSummaryMetricValue(
                        code=code,
                        aggregation=aggregation,
                        value=aggregates.get((key, code), {}).get(aggregation),
                        unit=aggregates.get((key, code), {}).get("unit"),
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
    db: Session = Depends(get_db),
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

    warnings: list[RunComparisonWarning] = []
    anchor_by_run: dict[str, datetime] = {}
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

    filters = [Measurement.run_id.in_(comparison.run_ids)]
    if comparison.quality is not None:
        filters.append(Measurement.quality.in_(comparison.quality))
    if comparison.metrics is not None:
        with performance_phase("db_fetch"):
            type_ids = resolve_metric_type_ids(db, comparison.metrics)
        filters.append(metric_filter(comparison.metrics, type_ids.values()))

    with performance_phase("db_fetch") as phase:
        rows = (
            scope_workspace_query(
                db.query(Measurement, MeasurementType),
                Measurement.workspace_id,
                actor,
            )
            .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
            .filter(*filters)
            .order_by(
                Measurement.run_id,
                metric_code_expression(),
                Measurement.time_hours,
            )
            .all()
        )
        phase.annotate(measurement_row_count=len(rows))

    transformation = performance_phase("python_transform")
    grouped_rows: dict[tuple[str, str], list] = {}
    metric_display_names: dict[str, str] = {}
    metric_units: dict[str, set[str]] = {}
    metric_run_ids: dict[str, set[str]] = {}
    run_index = {run_id: index for index, run_id in enumerate(comparison.run_ids)}
    metadata_incomplete_counts: dict[str, int] = {}
    legacy_metric_identity_counts: dict[tuple[str, str], int] = {}
    missing_time_counts: dict[tuple[str, str], int] = {}
    non_numeric_counts: dict[tuple[str, str], int] = {}
    metric_methods: dict[str, set[str]] = {}
    metric_bases: dict[str, set[str]] = {}

    for row in rows:
        measurement, metric = split_measurement_type_row(row)
        run_id = str(measurement.run_id)
        if comparison.phase_filter and not _measurement_in_phase(
            measurement,
            phases_by_run.get(run_id, []),
        ):
            continue
        identity = measurement_metric_identity(row)
        variable_name = identity.variable_name
        display_name = identity.variable_display_name
        unit = identity.unit
        if variable_name is None or display_name is None:
            metadata_incomplete_counts[run_id] = metadata_incomplete_counts.get(run_id, 0) + 1
            continue
        if identity.used_metadata_fallback:
            key = (run_id, variable_name)
            legacy_metric_identity_counts[key] = legacy_metric_identity_counts.get(key, 0) + 1
        if measurement.time_hours is None:
            key = (run_id, variable_name)
            missing_time_counts[key] = missing_time_counts.get(key, 0) + 1
            continue
        if measurement.value_numeric is None:
            key = (run_id, variable_name)
            non_numeric_counts[key] = non_numeric_counts.get(key, 0) + 1
            continue

        key = (run_id, variable_name)
        grouped_rows.setdefault(key, []).append(row)
        metric_display_names.setdefault(variable_name, display_name)
        metric_run_ids.setdefault(variable_name, set()).add(run_id)
        if unit is not None:
            metric_units.setdefault(variable_name, set()).add(unit)
        method = getattr(metric, "method", None)
        if isinstance(method, str) and method:
            metric_methods.setdefault(variable_name, set()).add(method)
        basis = getattr(metric, "basis", None)
        if isinstance(basis, str) and basis:
            metric_bases.setdefault(variable_name, set()).add(basis)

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
            "Using legacy metadata metric identity for comparison measurements",
            extra={
                "run_id": run_id,
                "variable_name": variable_name,
                "row_count": count,
            },
        )
        warnings.append(
            _comparison_warning(
                AnalysisWarningCode.LEGACY_METRIC_IDENTITY,
                f"Used metadata metric identity for {count} measurement row(s) "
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
    for (run_id, variable_name), variable_rows in sorted(
        grouped_rows.items(),
        key=lambda item: (
            run_index.get(item[0][0], len(run_index)),
            item[0][1],
        ),
    ):
        variable_rows = sorted(
            variable_rows,
            key=lambda row: split_measurement_type_row(row)[0].time_hours,
        )
        sampled_rows, downsampled, original_point_count = _downsample_rows(
            variable_rows,
            comparison.max_points_per_series,
        )
        _, display_name, unit = _row_variable_metadata(sampled_rows[0])
        points = [
            {
                "time_hours": (
                    (measurement.ts_utc - anchor_by_run[run_id]).total_seconds() / 3600
                    if run_id in anchor_by_run and measurement.ts_utc is not None
                    else measurement.time_hours
                ),
                "ts_utc": measurement.ts_utc,
                "value": measurement.value_numeric,
                "quality": measurement.quality,
            }
            for measurement, _ in (split_measurement_type_row(row) for row in sampled_rows)
        ]
        points.sort(key=lambda point: point["time_hours"])

        series.append(
            RunComparisonSeries(
                run_id=run_id,
                variable_name=variable_name,
                variable_display_name=display_name or variable_name,
                unit=unit,
                points=points,
                point_count=len(sampled_rows),
                original_point_count=original_point_count,
                downsampled=downsampled,
            )
        )

        if downsampled:
            warnings.append(
                _comparison_warning(
                    AnalysisWarningCode.SERIES_DOWNSAMPLED,
                    f"Series '{variable_name}' for run '{run_id}' was "
                    f"downsampled from {original_point_count} to "
                    f"{len(sampled_rows)} points.",
                    run_id=run_id,
                    variable_name=variable_name,
                    point_count=len(sampled_rows),
                    original_point_count=original_point_count,
                )
            )

        if comparison.alignment == "absolute" and any(
            split_measurement_type_row(row)[0].ts_utc is None for row in sampled_rows
        ):
            warnings.append(
                _comparison_warning(
                    AnalysisWarningCode.MISSING_ABSOLUTE_TIMESTAMPS,
                    "Absolute alignment uses persisted measurement ts_utc values; "
                    "some returned points only have relative time_hours.",
                    run_id=run_id,
                    variable_name=variable_name,
                )
            )
        if (
            comparison.event_anchor
            and run_id in anchor_by_run
            and any(split_measurement_type_row(row)[0].ts_utc is None for row in sampled_rows)
        ):
            warnings.append(
                _comparison_warning(
                    AnalysisWarningCode.MISSING_ABSOLUTE_TIMESTAMPS,
                    "Event-anchor alignment uses persisted measurement ts_utc values; "
                    "some returned points fell back to run-relative time_hours.",
                    run_id=run_id,
                    variable_name=variable_name,
                    event_anchor=comparison.event_anchor,
                )
            )

    metric_names = comparison.metrics or sorted(metric_display_names)
    missing_series = [
        RunComparisonMissingSeries(
            run_id=run_id,
            variable_name=variable_name,
            reason="no_numeric_measurements",
        )
        for run_id in comparison.run_ids
        for variable_name in metric_names
        if (run_id, variable_name) not in grouped_rows
    ]
    transformation.annotate(
        input_row_count=len(rows),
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

    # Emitted last, and after the strict gate: this is a diagnostic about the data
    # the runs hold, not a compatibility conflict between them.
    with performance_phase("db_fetch"):
        warnings.extend(
            _no_curated_measurement_warnings(
                db,
                actor,
                run_ids=comparison.run_ids,
                runs_with_points={run_id for run_id, _ in grouped_rows},
            )
        )

    with performance_phase("response_model_validation") as phase:
        response = RunComparisonResponse.model_validate(
            {
                "request": comparison,
                "alignment": RunComparisonAlignment(
                    mode=comparison.alignment,
                    x_field=(
                        "ts_utc" if comparison.alignment == "absolute" else "time_hours"
                    ),
                ),
                "runs": [
                    _run_summary_from_model(run)
                    for run in (runs_by_id[run_id] for run_id in comparison.run_ids)
                ],
                "metrics": [
                    RunComparisonMetric(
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
                "series": series,
                "missing_series": missing_series,
                "warnings": warnings,
            }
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
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Get detailed information about a specific run."""
    run = _get_scoped_run_or_404(db, run_id, actor)

    return _run_detail(run)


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
    """Rename a run, edit its description, or change its status.

    Archiving stays on the admin-gated DELETE, so no status here can archive.
    """
    run = _get_scoped_run_or_404(db, run_id, actor, for_update=True)
    before = _run_audit_payload(run)

    updates = run_update.model_dump(exclude_unset=True)
    for field_name, value in updates.items():
        setattr(run, field_name, value)
    after = _run_audit_payload(run)
    if after == before:
        # Same rule the archive follows: with no state change there is nothing to
        # audit, and a row whose before equals its after would claim a mutation
        # that never ran.
        return _run_detail(run)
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
        details={"workspace_id": str(run.workspace_id), "fields": sorted(updates)},
    )
    db.commit()
    db.refresh(run)

    return _run_detail(run)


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

    ``reason`` is the archiver's own words for why, and it is audit trail only:
    the run row is unchanged apart from its status, so a restore has nothing to
    undo. Optional on the wire because the route is idempotent and a client that
    predates the field still has to be able to archive; the UI asks for it and
    refuses to submit without one.
    """
    run = _get_scoped_run_or_404(db, run_id, actor, for_update=True)
    if run.status == ARCHIVED_RUN_STATUS:
        # Idempotent: with no state change there is nothing to audit, and a row
        # whose before equals its after would claim a mutation that never ran.
        return None

    # Carried on both sides so the pair stays a diff of the same shape: the
    # reason is part of what this event records, not a field of the run.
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


@router.get(
    "/runs/{run_id}/data",
    response_model=RunDataResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_data(
    request: Request,
    run_id: str,
    max_points: int = Query(1000, ge=10, le=10000),
    quality: str | None = Query(None, description="Comma-separated quality values."),
    metrics: Annotated[
        list[str] | None,
        Query(description="Repeat for each exact public metric identifier."),
    ] = None,
    start_hours: Annotated[float | None, Query()] = None,
    end_hours: Annotated[float | None, Query()] = None,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Get time-series data for a run."""
    with performance_phase("db_fetch"):
        run = _get_scoped_run_or_404(db, run_id, actor)

    try:
        allowed_qualities = parse_quality_filter(quality)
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

    filters = [Measurement.run_id == run_id]
    if allowed_qualities is not None:
        filters.append(Measurement.quality.in_(allowed_qualities))
    if selected_metrics is not None:
        bindable_metrics = [metric for metric in selected_metrics if "\x00" not in metric]
        filters.append(
            metric_code_expression().in_(bindable_metrics) if bindable_metrics else false()
        )
    if start_hours is not None:
        filters.append(Measurement.time_hours >= start_hours)
    if end_hours is not None:
        filters.append(Measurement.time_hours <= end_hours)

    with performance_phase("db_fetch") as phase:
        rows = (
            scope_workspace_query(
                db.query(Measurement, MeasurementType),
                Measurement.workspace_id,
                actor,
            )
            .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
            .filter(*filters)
            .order_by(
                metric_code_expression(),
                Measurement.time_hours,
                Measurement.id,
            )
            .all()
        )
        phase.annotate(row_count=len(rows))

    transformation = performance_phase("python_transform")
    variables_dict: dict = {}

    for row in rows:
        measurement, _ = split_measurement_type_row(row)
        if measurement.time_hours is None or measurement.value_numeric is None:
            continue

        identity = measurement_metric_identity(row)
        if identity.used_metadata_fallback:
            logger.warning(
                "Using legacy metadata metric identity for run data measurement",
                extra={
                    "run_id": run_id,
                    "measurement_id": str(getattr(measurement, "id", "")),
                    "variable_name": identity.variable_name,
                },
            )
        var_name = identity.variable_name
        display_name = identity.variable_display_name
        unit = identity.unit
        if not var_name:
            continue

        if var_name not in variables_dict:
            variables_dict[var_name] = {
                "variable_name": var_name,
                "variable_display_name": display_name or var_name,
                "unit": unit,
                "times": [],
                "values": [],
            }
        variables_dict[var_name]["times"].append(measurement.time_hours)
        variables_dict[var_name]["values"].append(measurement.value_numeric)

    # Each variable is decimated on its own axis: a sparsely sampled variable
    # must not lose points just because another variable on the run is dense.
    variables: list[RunDataVariable] = []
    time_set: set[float] = set()
    for v in variables_dict.values():
        kept_times, kept_values, original_count = downsample_series(
            v["times"],
            v["values"],
            max_points,
        )
        if not kept_times:
            continue
        time_set.update(kept_times)
        variables.append(
            RunDataVariable(
                variable_name=v["variable_name"],
                variable_display_name=v["variable_display_name"],
                unit=v["unit"],
                times=kept_times,
                values=kept_values,
                original_point_count=original_count,
                downsampled=original_count > len(kept_times),
            )
        )

    # The union of per-variable grids, so it can exceed max_points by design.
    unified_time = sorted(time_set)

    downsampled = any(variable.downsampled for variable in variables)
    transformation.annotate(
        input_row_count=len(rows),
        output_series_count=len(variables),
        output_point_count=sum(len(variable.times) for variable in variables),
    )
    transformation.finish()

    with performance_phase("response_model_validation"):
        return RunDataResponse.model_validate(
            {
                "run_id": str(run.id),
                "run_name": run.name,
                "unified_time": unified_time,
                "variables": variables,
                "metadata": run.run_metadata,
                "downsampled": downsampled,
                "downsample_method": "minmax" if downsampled else None,
            }
        )


@router.get(
    "/runs/{run_id}/export",
    response_class=StreamingResponse,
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
    """Stream a ZIP bundle of one run's data, provenance, and source files.

    `audit.jsonl` travels only for a workspace admin; every other caller gets the
    bundle without it and the manifest records why.
    """
    try:
        components = parse_bundle_components(include)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    run = _get_scoped_run_or_404(db, run_id, actor)

    # Pull the first chunk here: the status line is committed once streaming
    # starts, so a failure while opening the archive would otherwise reach the
    # client as an empty but successful download.
    bundle = iter_run_bundle(db, actor, run, components)
    head = next(bundle, b"")

    return StreamingResponse(
        chain([head], bundle),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{bundle_filename(run)}"',
        },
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
    response_model=RunEventSummary,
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
    db.commit()

    return RunEventSummary(
        id=str(db_event.id),
        event_type=db_event.event_type,
        event_ts_utc=db_event.event_ts_utc,
        time_source=db_event.time_source,
        description=db_event.description,
        created_at=db_event.created_at,
        created_by=db_event.created_by,
    )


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
    response_model=ProcessPhaseRead,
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
    db.commit()

    return _process_phase_read(db_phase)


@router.put(
    "/runs/{run_id}/phases/{phase_id}",
    response_model=ProcessPhaseRead,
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
    log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.PROCESS_PHASE,
        target_id=str(phase.id),
        before=before,
        after=_phase_audit_payload(phase),
        workspace_id=run.workspace_id,
    )
    db.commit()

    return _process_phase_read(phase)
