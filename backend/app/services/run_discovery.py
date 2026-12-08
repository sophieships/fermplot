"""Run discovery queries: list filters, sort order, facets and run-data warnings."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol, Self
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import (
    CTE,
    BigInteger,
    ColumnElement,
    Float,
    Numeric,
    Row,
    Select,
    SQLColumnExpression,
    String,
    and_,
    case,
    cast,
    func,
    literal,
    not_,
    nullslast,
    or_,
    select,
    true,
    type_coerce,
)
from sqlalchemy.dialects.postgresql import JSON, JSONB, JSONPATH
from sqlalchemy.orm import Query, Session
from sqlalchemy.sql.elements import Case, TypeCoerce, UnaryExpression
from sqlalchemy.types import TypeEngine

from app.core.authorization import scope_workspace_query
from app.core.duplicate_timestamps import DUPLICATE_TIME_DETAIL_LIMIT
from app.core.elapsed import InvalidRunFilter, parse_day_bound
from app.core.listing import escape_like
from app.core.run_status import ARCHIVED_RUN_STATUS, RunStatus
from app.models.domain import DataSource, Experiment, IngestionJob, Organism, Run
from app.schemas.auth import Principal
from app.schemas.runs import (
    MAX_SEED,
    MIN_SEED,
    RunDataDuplicateTime,
    RunDataUnresolvedUnit,
    RunDataWarning,
    RunSortField,
    RunSortOrder,
)
from app.services.flagged_channel_points import holds_flagged_point

DISCOVERY_STRING_FIELDS = (
    "program",
    "site",
    "product",
    "model_key",
    "anomaly_profile",
    "campaign",
)
DISCOVERY_FACET_FIELDS = (
    *DISCOVERY_STRING_FIELDS[:2],
    "scale_l",
    "organism",
    *DISCOVERY_STRING_FIELDS[2:],
    "operation_mode",
    "seed",
    "tags",
)
INTEGER_JSON_PATTERN = r"^-?[0-9]+$"
MAX_DOUBLE_PRECISION = "1.7976931348623157e308"


@dataclass(frozen=True)
class RunDiscoveryFilters:
    """Validated filters shared by run lists and facets."""

    statuses: tuple[RunStatus, ...]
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
    flagged: bool = False
    ids: tuple[UUID, ...] = ()


def validate_run_discovery_filters(
    *,
    status: list[RunStatus] | None = None,
    started_after: str | None = None,
    started_before: str | None = None,
    experiment_id: UUID | None = None,
    unassigned: bool = False,
    flagged: bool = False,
    ids: list[UUID] | None = None,
    search: str | None = None,
    program: str | None = None,
    site: str | None = None,
    organism: str | None = None,
    product: str | None = None,
    model_key: str | None = None,
    operation_mode: str | None = None,
    anomaly_profile: str | None = None,
    campaign: str | None = None,
    seed: int | None = None,
    scale_l_min: float | None = None,
    scale_l_max: float | None = None,
    tag: list[str] | None = None,
) -> RunDiscoveryFilters:
    """Validate the run list and facet filters into one filter set.

    Raises:
        Refusal: A value is blank, unparseable, non-finite or out of order.
    """
    if unassigned and experiment_id is not None:
        raise InvalidRunFilter("unassigned cannot be combined with experiment_id")
    after_bound = parse_day_bound(started_after, "started_after")
    before_bound = parse_day_bound(started_before, "started_before", end_of_day=True)
    # `>=`, not `>`: the upper bound is exclusive, so equal bounds are an empty window and
    # must be refused. `after=X&before=X` is still X's whole day: its upper bound is X+1.
    if after_bound is not None and before_bound is not None and after_bound >= before_bound:
        raise InvalidRunFilter("started_after must be earlier than started_before")
    normalized_tags: list[str] = []
    for raw_tag in tag or []:
        normalized = raw_tag.strip()
        if not normalized:
            raise InvalidRunFilter("tag values cannot be empty")
        if normalized not in normalized_tags:
            normalized_tags.append(normalized)
    if any(value is not None and not math.isfinite(value) for value in (scale_l_min, scale_l_max)):
        raise InvalidRunFilter("scale_l bounds must be finite")
    if scale_l_min is not None and scale_l_max is not None and scale_l_min > scale_l_max:
        raise InvalidRunFilter("scale_l_min must be less than or equal to scale_l_max")
    return RunDiscoveryFilters(
        statuses=tuple(dict.fromkeys(status or ())),
        experiment_id=experiment_id,
        unassigned=unassigned,
        flagged=flagged,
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


def _metadata_value(
    metadata: SQLColumnExpression[JsonValue],
    field: str,
) -> TypeCoerce[JsonValue]:
    # Read as JSON so the key renders as `->`: the runs metadata indexes are built on the
    # arrow form, and the planner does not match the JSONB subscript form to them.
    return type_coerce(type_coerce(metadata, JSON)[field], JSONB)


def _metadata_text_expression(
    metadata: SQLColumnExpression[JsonValue],
    field: str,
) -> Case[str | None]:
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


def _metadata_text(field: str) -> Case[str | None]:
    return _metadata_text_expression(Run.run_metadata, field)


def _metadata_number_expression[Number: int | float | Decimal](
    metadata: SQLColumnExpression[JsonValue],
    field: str,
    numeric_type: type[TypeEngine[Number]],
) -> Case[Number | None]:
    text_value = metadata[field].astext
    valid = func.jsonb_typeof(_metadata_value(metadata, field)) == "number"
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


def _metadata_number[Number: int | float | Decimal](
    field: str,
    numeric_type: type[TypeEngine[Number]],
) -> Case[Number | None]:
    return _metadata_number_expression(Run.run_metadata, field, numeric_type)


def _valid_string_array(value: SQLColumnExpression[JsonValue]) -> ColumnElement[bool]:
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


def _metadata_tags_expression(metadata: SQLColumnExpression[JsonValue]) -> Case[list[str] | None]:
    tags = metadata["tags"]
    return case(
        (_valid_string_array(tags), tags),
        else_=None,
    )


def _metadata_tags() -> Case[list[str] | None]:
    return _metadata_tags_expression(Run.run_metadata)


class _Filterable(Protocol):
    def filter(self, *criteria: ColumnElement[bool]) -> Self: ...


def apply_run_discovery_filters[Statement: _Filterable](
    query: Statement,
    filters: RunDiscoveryFilters,
) -> Statement:
    """Narrow a run query to the runs the filters select."""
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
    if filters.flagged:
        query = query.filter(holds_flagged_point())
    if filters.search is not None:
        pattern = f"%{escape_like(filters.search)}%"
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
    if filters.operation_mode is not None:
        query = query.filter(Run.operation_mode == filters.operation_mode)
    if filters.organism is not None:
        query = query.filter(
            Run.organism_code
            == select(Organism.code)
            .where(Organism.scientific_name == filters.organism)
            .scalar_subquery()
        )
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
    raw_tags = _metadata_value(Run.run_metadata, "tags")
    for tag in filters.tags:
        query = query.filter(
            _valid_string_array(raw_tags),
            raw_tags.contains([tag]),
        )
    return query


# `program`, `site` and `scale_l` sort by the same JSONB extraction the filters and summary
# columns use.
_RUN_SORT_EXPRESSIONS = {
    "name": Run.name,
    "status": Run.status,
    "start_time": Run.run_start_ts_utc,
    "end_time": Run.run_end_ts_utc,
    "duration_hours": Run.duration_hours,
    "created_at": Run.created_at,
    "program": _metadata_text("program"),
    "site": _metadata_text("site"),
    "scale_l": _metadata_number("scale_l", Float),
}
DEFAULT_RUN_SORT: RunSortField = "created_at"
DEFAULT_RUN_SORT_ORDER: RunSortOrder = "desc"


def run_sort_criteria(
    sort: RunSortField, order: RunSortOrder
) -> list[UnaryExpression[object] | UnaryExpression[UUID]]:
    """ORDER BY for the run list: the requested field, then `id DESC` as the tiebreaker.

    The tiebreaker is required: paging is offset-based, so ties must keep a stable order
    between requests. `nullslast` is required: Postgres puts NULLs first in a DESC sort.
    """
    expression = _RUN_SORT_EXPRESSIONS[sort]
    directed = expression.desc() if order == "desc" else expression.asc()
    return [nullslast(directed), Run.id.desc()]


def run_summary_query(db: Session) -> Query[Row[tuple[object, ...]]]:
    """Run-list rows with validated JSONB metadata fields and the experiment's name."""
    return (
        db.query(
            Run.id.label("id"),
            Run.name.label("name"),
            Run.status.label("status"),
            Run.data_revision.label("data_revision"),
            Run.timezone.label("timezone"),
            Run.origin_ts_utc.label("origin_ts_utc"),
            Run.origin_kind.label("origin_kind"),
            Run.run_start_ts_utc.label("run_start_ts_utc"),
            Run.run_end_ts_utc.label("run_end_ts_utc"),
            Run.duration_hours.label("duration_hours"),
            Run.created_at.label("created_at"),
            Run.experiment_id.label("experiment_id"),
            *(_metadata_text(field).label(field) for field in DISCOVERY_STRING_FIELDS),
            Run.operation_mode,
            Organism.scientific_name.label("organism"),
            _metadata_number("scale_l", Float).label("scale_l"),
            _metadata_number("seed", BigInteger).label("seed"),
            _metadata_tags().label("tags"),
            Experiment.name.label("experiment_name"),
        )
        .outerjoin(Experiment, Experiment.id == Run.experiment_id)
        .outerjoin(Organism, Organism.code == Run.organism_code)
    )


type _FacetStatement = (
    Select[tuple[str, str, int, bool]] | Select[tuple[str, str | None, int, bool]]
)


def facet_statements(filtered_runs: CTE) -> list[_FacetStatement]:
    """One grouped count and one missing count per facet field over the filtered runs."""
    statements = []
    metadata = filtered_runs.c.metadata
    for field in DISCOVERY_FACET_FIELDS[:-1]:
        if field == "scale_l":
            grouped_value = _metadata_number_expression(metadata, field, Numeric)
        elif field == "seed":
            grouped_value = _metadata_number_expression(metadata, field, BigInteger)
        elif field in {"organism", "operation_mode"}:
            grouped_value = filtered_runs.c[field]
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


def facet_value(field: str, value: str) -> str | float | int:
    """Convert a facet value read back as text to the field's JSON type."""
    if field == "scale_l":
        return float(value)
    if field == "seed":
        return int(value)
    return value


def _canonical_job_step_details(
    db: Session,
    actor: Principal,
    run_id: str,
) -> list[dict[str, Any]]:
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


def _duplicate_time_warnings(job_details: Sequence[dict[str, Any]]) -> list[RunDataWarning]:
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


def _unresolved_unit_warnings(job_details: Sequence[dict[str, Any]]) -> list[RunDataWarning]:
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


def run_data_warnings(db: Session, actor: Principal, run_id: str) -> list[RunDataWarning]:
    """Collect every run-level warning about the curated rows behind a data response."""
    job_details = _canonical_job_step_details(db, actor, run_id)
    return _duplicate_time_warnings(job_details) + _unresolved_unit_warnings(job_details)
