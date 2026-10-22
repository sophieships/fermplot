"""Per-run summary queries: quality counts, metric aggregates and headline sparklines."""

from collections.abc import Iterable
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Float, and_, case, cast, func, literal, null, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import Session

from app.core.authorization import scope_workspace_query
from app.core.measurement_identity import metric_filter
from app.core.quality import DEFAULT_QUALITY_FILTER
from app.models.domain import DataSource, Measurement, MeasurementType, MetricMapping
from app.schemas.auth import Principal
from app.schemas.run_summaries import (
    MAX_SUMMARY_COLUMNS,
    SPARKLINE_MAX_POINTS,
    RunSummaryAggregation,
    RunSummaryColumn,
    RunSummaryEntry,
    RunSummaryMetric,
    RunSummaryMetricValue,
    RunSummaryQuality,
    RunSummaryResponse,
    RunSummarySparkline,
)
from app.services.retained_measurements import (
    ORIGIN_COLUMNS,
    SERIES_COLUMNS,
    measurement_series_statement,
    retained_cte,
)
from app.services.scientific_catalog import unit_evidence_fingerprints


def parse_summary_columns(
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


def summary_quality_counts(db: Session, actor: Principal, run_ids: list) -> dict:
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


def summary_mappings_to_review(db: Session, actor: Principal, run_ids: list) -> dict:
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


def summary_metric_aggregates(
    db: Session,
    actor: Principal,
    run_ids: list,
    codes: list[str],
    measurement_type_ids: Iterable[UUID],
    unit_fingerprints: dict[str, str],
) -> dict:
    """Every requested aggregation of every requested metric, in one grouped scan."""
    if not codes:
        return {}
    measured = measurement_series_statement(
        [
            _summary_measurement_query(
                db, actor, run_ids, codes, measurement_type_ids, quality_filter=False
            ).whereclause,
        ],
        unit_fingerprints=unit_fingerprints,
    ).cte("summary_measurement_domain")

    def usable(columns):
        return and_(
            columns.value_numeric.isnot(None),
            columns.value_numeric != cast(literal("NaN"), Float),
            columns.quality.in_(DEFAULT_QUALITY_FILTER),
        )

    series = (
        *(measured.c[name] for name in SERIES_COLUMNS),
        measured.c.variable_name,
        measured.c.ineligibility_reason,
    )
    domain = select(
        measured,
        func.max(measured.c.time_hours)
        .filter(usable(measured.c))
        .over(partition_by=series)
        .label("final_time"),
    ).cte("summary_final_time")
    tie_count = func.count().filter(
        usable(domain.c), domain.c.time_hours == domain.c.final_time
    )
    native = (
        select(
            *(domain.c[name] for name in SERIES_COLUMNS),
            domain.c.variable_name,
            domain.c.ineligibility_reason,
            func.count().label("row_count"),
            func.count().filter(usable(domain.c)).label("value_count"),
            func.min(domain.c.value_numeric).filter(usable(domain.c)).label("min"),
            func.max(domain.c.value_numeric).filter(usable(domain.c)).label("max"),
            func.avg(domain.c.value_numeric).filter(usable(domain.c)).label("mean"),
            # Rows tied at the final time have no last value, matching last:v1.
            case(
                (tie_count > 1, null()),
                else_=func.array_agg(
                    aggregate_order_by(
                        domain.c.value_numeric,
                        domain.c.time_hours.desc(),
                        *(domain.c[name] for name in ORIGIN_COLUMNS),
                    )
                ).filter(usable(domain.c))[1],
            ).label("last"),
            tie_count.label("last_tie_count"),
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
            for name in ("min", "max", "mean", "last", "last_tie_count", "unit")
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
            "last_tie_count": row.last_tie_count,
            "unit": row.unit,
            "series_count": row.series_count,
            "numeric_observation_count": row.value_count,
            "unavailable_reason": reason,
            "excluded_observation_count": row.excluded_count,
        }
    return aggregates


def summary_metric_reference(db: Session, codes: list[str]) -> tuple[dict, dict]:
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


def summary_sparklines(
    db: Session,
    actor: Principal,
    run_ids: list,
    code: str,
    measurement_type_ids: Iterable[UUID],
    unit_fingerprints: dict[str, str],
) -> dict:
    """Load SQL-decimated headline series for a page of runs in one statement."""
    filtered = measurement_series_statement(
        [
            _summary_measurement_query(
                db, actor, run_ids, [code], measurement_type_ids
            ).whereclause,
        ],
        unit_fingerprints=unit_fingerprints,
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


def summarize_runs(
    db: Session,
    actor: Principal,
    visible: list[UUID],
    requested: list[tuple[str, RunSummaryAggregation]],
    candidates: list[str],
) -> RunSummaryResponse:
    """Quality counts, the headline trend and every requested metric column for visible runs."""
    unit_fingerprints = unit_evidence_fingerprints(db)
    quality = summary_quality_counts(db, actor, visible)
    mappings = summary_mappings_to_review(db, actor, visible)
    codes = sorted({code for code, _ in requested} | set(candidates))
    type_ids, names = summary_metric_reference(db, codes)
    aggregates = summary_metric_aggregates(
        db, actor, visible, codes, type_ids.values(), unit_fingerprints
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
        summary_sparklines(
            db, actor, eligible_headline_runs, headline, headline_type_ids, unit_fingerprints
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
                        tie_count=aggregates.get((key, code), {}).get("last_tie_count")
                        if aggregation == "last"
                        else None,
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
