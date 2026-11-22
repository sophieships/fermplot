"""Per-run summaries read from channel rows: quality counts, metric aggregates and sparklines."""

import math
from dataclasses import dataclass, replace
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import SmallInteger, cast, func, literal, select
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace, scope_workspace_query
from app.core.quality import DEFAULT_QUALITY_FILTER
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    CurationAction,
    DataSource,
    MeasurementChannel,
    MeasurementPointOverride,
    MeasurementType,
    MetricMapping,
)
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
    RunSummaryUnavailableReason,
)
from app.services.channel_decimation import decimate_series
from app.services.channel_fetch import fetch_stored_channels
from app.services.channel_series import ChannelSeries, read_channel_series

_SELECTED_CODES = [CHANNEL_QUALITY_CODES.index(name) for name in DEFAULT_QUALITY_FILTER]
INVALID_RUN_SUMMARY_REQUEST = "invalid_run_summary_request"


def summary_request_refusal(message: str) -> Refusal:
    """Refuse a run summary request with ``422 invalid_run_summary_request`` and this message."""
    return Refusal(
        RefusalKind.INVALID, INVALID_RUN_SUMMARY_REQUEST, text=message, message=message
    )


def parse_summary_columns(
    columns: list[str] | None,
) -> list[tuple[str, RunSummaryAggregation]]:
    """Parse `metric:<code>:<aggregation>` column specs into (code, aggregation) pairs."""
    parsed: list[tuple[str, RunSummaryAggregation]] = []
    allowed: tuple[RunSummaryAggregation, ...] = ("last", "mean", "min", "max")
    for spec in columns or []:
        parts = spec.split(":")
        if len(parts) != 3 or parts[0] != "metric":
            raise summary_request_refusal(
                "columns entries must look like metric:<code>:<aggregation>"
            )
        _, code, aggregation = parts
        if not code.strip():
            raise summary_request_refusal("columns entries need a metric code")
        if aggregation not in allowed:
            raise summary_request_refusal(f"aggregation must be one of: {', '.join(allowed)}")
        pair: tuple[str, RunSummaryAggregation] = (code.strip(), aggregation)
        if pair not in parsed:
            parsed.append(pair)
    if len(parsed) > MAX_SUMMARY_COLUMNS:
        raise summary_request_refusal(
            f"at most {MAX_SUMMARY_COLUMNS} metric columns per request"
        )
    return parsed


def summary_quality_counts(db: Session, actor: Principal, run_ids: list) -> dict:
    """Stored point counts per run and quality, after point overrides.

    A channel's sparse quality array is counted where it is stored. Only a channel with an
    applied quality override is fetched, so its points are counted as the override left them.
    """
    workspace_id = active_workspace(actor).id
    overridden = (
        select(literal(1))
        .select_from(MeasurementPointOverride)
        .join(CurationAction, CurationAction.id == MeasurementPointOverride.curation_action_id)
        .where(
            MeasurementPointOverride.workspace_id == MeasurementChannel.workspace_id,
            MeasurementPointOverride.data_source_id == MeasurementChannel.data_source_id,
            MeasurementPointOverride.column_name == MeasurementChannel.column_name,
            MeasurementPointOverride.quality.isnot(None),
            CurationAction.status == "applied",
        )
        .exists()
    )
    rows = db.execute(
        select(
            MeasurementChannel.id,
            MeasurementChannel.run_id,
            MeasurementType.code,
            MeasurementChannel.point_count,
            *(
                func.coalesce(
                    func.cardinality(
                        func.array_positions(
                            MeasurementChannel.quality, cast(literal(code), SmallInteger)
                        )
                    ),
                    0,
                )
                for code in range(len(CHANNEL_QUALITY_CODES))
            ),
            overridden,
        )
        .join(MeasurementType, MeasurementType.id == MeasurementChannel.measurement_type_id)
        .where(
            MeasurementChannel.workspace_id == workspace_id,
            MeasurementChannel.run_id.in_(run_ids),
        )
    ).all()
    curated = [row for row in rows if row[-1]]
    overridden_quality = (
        {
            stored.channel.id: stored.quality
            for stored in fetch_stored_channels(
                db,
                workspace_id,
                run_ids=sorted({row.run_id for row in curated}),
                metric_codes=sorted({row.code for row in curated}),
            )
        }
        if curated
        else {}
    )
    counts: dict[str, dict[str, int]] = {}
    for channel_id, run_id, _code, point_count, *by_code, _overridden in rows:
        if channel_id in overridden_quality:
            by_code = np.bincount(
                overridden_quality[channel_id], minlength=len(CHANNEL_QUALITY_CODES)
            ).tolist()
        else:
            by_code[0] = point_count - sum(by_code[1:])
        run = counts.setdefault(str(run_id), {})
        for name, count in zip(CHANNEL_QUALITY_CODES, by_code, strict=True):
            run[name] = run.get(name, 0) + int(count)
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


@dataclass(frozen=True)
class MetricSummary:
    """One metric of one run: its eligible series and, when there is one, its aggregations.

    Attributes:
        series_count: Eligible native series of the metric.
        numeric_observation_count: Usable points across the eligible series.
        excluded_observation_count: Points withheld as ineligible, whatever their quality.
        unavailable_reason: Why no aggregation is given, None when one is.
        series: The one eligible series, None unless there is exactly one.
        unit: Unit of the one eligible series.
        min: Smallest usable value of the one eligible series.
        max: Largest usable value.
        mean: Exactly rounded mean of the usable values.
        last: Usable value at the final usable time, None when that time is tied.
        last_tie_count: Usable points at the final usable time.
    """

    series_count: int
    numeric_observation_count: int
    excluded_observation_count: int
    unavailable_reason: RunSummaryUnavailableReason | None
    series: ChannelSeries | None = None
    unit: str | None = None
    min: float | None = None
    max: float | None = None
    mean: float | None = None
    last: float | None = None
    last_tie_count: int | None = None


def _usable(series: ChannelSeries) -> NDArray[np.bool_]:
    return series.points.plottable & np.isin(series.points.quality, _SELECTED_CODES)


def _summary(eligible: list[ChannelSeries], excluded: int) -> MetricSummary:
    summary = MetricSummary(
        series_count=len(eligible),
        numeric_observation_count=sum(int(_usable(item).sum()) for item in eligible),
        excluded_observation_count=excluded,
        unavailable_reason="multiple_series" if eligible else "no_eligible_series",
    )
    if len(eligible) != 1:
        return summary
    series = eligible[0]
    usable = _usable(series)
    values = series.points.value[usable]
    if not values.size:
        return replace(
            summary,
            unavailable_reason="no_numeric_measurements",
            series=series,
            unit=series.identity.unit,
            last_tie_count=0,
        )
    times = series.points.time_hours[usable]
    final = times == times.max()
    tie_count = int(final.sum())
    return replace(
        summary,
        unavailable_reason=None,
        series=series,
        unit=series.identity.unit,
        min=float(values.min()),
        max=float(values.max()),
        mean=math.fsum(values.tolist()) / values.size,
        # Points tied at the final time have no last value, matching last:v1.
        last=float(values[final][0]) if tie_count == 1 else None,
        last_tie_count=tie_count,
    )


def summary_metric_aggregates(
    db: Session, actor: Principal, run_ids: list, codes: list[str]
) -> dict[tuple[str, str], MetricSummary]:
    """Summarise every requested metric of every run that holds a point of it, in one read."""
    if not codes:
        return {}
    read = read_channel_series(db, actor, run_ids=run_ids, metric_codes=codes)
    excluded: dict[tuple[str, str], int] = {}
    for exclusion in read.eligibility_exclusions:
        key = (str(exclusion["run_id"]), exclusion["variable_name"])
        excluded[key] = excluded.get(key, 0) + exclusion["count"]
    eligible: dict[tuple[str, str], list[ChannelSeries]] = {key: [] for key in excluded}
    for series in read.series:
        held = eligible.setdefault((series.identity.run_id, series.identity.variable_name), [])
        if series.eligible:
            held.append(series)
    return {key: _summary(items, excluded.get(key, 0)) for key, items in eligible.items()}


def summary_metric_names(db: Session, codes: list[str]) -> dict:
    """Display names for requested codes, in one reference query."""
    if not codes:
        return {}
    return {
        code: name
        for code, name in db.execute(
            select(MeasurementType.code, MeasurementType.name).where(
                MeasurementType.code.in_(codes)
            )
        )
    }


def summary_sparkline(series: ChannelSeries) -> RunSummarySparkline | None:
    """Decimate the usable points of one eligible series for the headline mark."""
    usable = _usable(series)
    if not usable.any():
        return None
    times = series.points.time_hours[usable]
    values = series.points.value[usable]
    decimated = decimate_series(times, values, SPARKLINE_MAX_POINTS)
    return RunSummarySparkline(
        times=times[decimated.indices].tolist(),
        values=values[decimated.indices].tolist(),
        original_point_count=decimated.original_point_count,
    )


def _single_unit(summaries: list[MetricSummary]) -> str | None:
    units = {summary.unit for summary in summaries}
    return units.pop() if len(units) == 1 else None


def summarize_runs(
    db: Session,
    actor: Principal,
    visible: list[UUID],
    requested: list[tuple[str, RunSummaryAggregation]],
    candidates: list[str],
) -> RunSummaryResponse:
    """Quality counts, the headline trend and every requested metric column for visible runs."""
    quality = summary_quality_counts(db, actor, visible)
    mappings = summary_mappings_to_review(db, actor, visible)
    codes = sorted({code for code, _ in requested} | set(candidates))
    names = summary_metric_names(db, codes)
    aggregates = summary_metric_aggregates(db, actor, visible, codes)
    present_codes = {
        code for (_, code), summary in aggregates.items() if summary.numeric_observation_count
    }
    headline = next((code for code in candidates if code in present_codes), None)

    entries: list[RunSummaryEntry] = []
    for run_id in visible:
        key = str(run_id)
        counts = quality.get(key, {})
        trend = aggregates.get((key, headline)) if headline else None
        metrics = []
        for code, aggregation in requested:
            summary = aggregates.get((key, code))
            metrics.append(
                RunSummaryMetricValue(
                    code=code, aggregation=aggregation, unavailable_reason="no_eligible_series"
                )
                if summary is None
                else RunSummaryMetricValue(
                    code=code,
                    aggregation=aggregation,
                    value=getattr(summary, aggregation),
                    unit=summary.unit,
                    series_count=summary.series_count,
                    unavailable_reason=summary.unavailable_reason,
                    excluded_observation_count=summary.excluded_observation_count,
                    tie_count=summary.last_tie_count if aggregation == "last" else None,
                )
            )
        entries.append(
            RunSummaryEntry(
                run_id=key,
                quality=RunSummaryQuality(
                    good=counts.get("good", 0),
                    suspect=counts.get("suspect", 0),
                    bad=counts.get("bad", 0),
                ),
                mappings_to_review=mappings.get(key, 0),
                sparkline=summary_sparkline(trend.series)
                if trend is not None and trend.series is not None
                else None,
                sparkline_series_count=trend.series_count if trend is not None else 0,
                sparkline_unavailable_reason=trend.unavailable_reason
                if trend is not None
                else None,
                metrics=metrics,
            )
        )

    def present(code: str) -> list[MetricSummary]:
        return [
            aggregates[(str(run_id), code)]
            for run_id in visible
            if (str(run_id), code) in aggregates
        ]

    return RunSummaryResponse(
        sparkline_metric=(
            RunSummaryMetric(
                code=headline,
                name=names.get(headline, headline),
                unit=_single_unit(present(headline)),
            )
            if headline
            else None
        ),
        columns=[
            RunSummaryColumn(
                code=code,
                name=names.get(code, code),
                aggregation=aggregation,
                unit=_single_unit(present(code)),
            )
            for code, aggregation in requested
        ],
        runs=entries,
    )
