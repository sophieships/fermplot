"""Per-run summaries read from channel rows: quality counts, metric aggregates and sparklines."""

from dataclasses import dataclass
from uuid import UUID

import numpy as np
from sqlalchemy import SmallInteger, cast, func, literal, select
from sqlalchemy.orm import Session

from app.auth import active_workspace, scope_workspace_query
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    DataSource,
    MeasurementChannel,
    MetricMapping,
)
from app.schemas.auth import Principal
from app.schemas.run_summaries import (
    MAX_SUMMARY_COLUMNS,
    SPARKLINE_MAX_POINTS,
    RunSummaryAggregation,
    RunSummaryColumn,
    RunSummaryColumnSelection,
    RunSummaryEntry,
    RunSummaryMetric,
    RunSummaryMetricValue,
    RunSummaryQuality,
    RunSummaryResponse,
    RunSummarySparkline,
    RunSummaryUnavailableReason,
)
from app.services.acquisitions import ChannelSeriesKey
from app.services.channel_decimation import decimate_series
from app.services.channel_fetch import (
    ChannelStats,
    StoredChannel,
    applied_point_override,
    channel_stats,
    fetch_stored_channels,
)
from app.services.channel_series import point_reasons
from app.services.channel_summaries import summarize_readings
from app.services.scientific_catalog import unit_evidence_fingerprints

_BAD = CHANNEL_QUALITY_CODES.index("bad")
INVALID_RUN_SUMMARY_REQUEST = "invalid_run_summary_request"


def summary_request_refusal(message: str) -> Refusal:
    """Refuse a run summary request with ``422 invalid_run_summary_request`` and this message."""
    return Refusal(RefusalKind.INVALID, INVALID_RUN_SUMMARY_REQUEST, message=message)


def parse_summary_columns(
    columns: list[str] | None,
) -> list[RunSummaryColumnSelection]:
    """Parse `metric:<code>:<aggregation>` column specs into (code, aggregation) pairs."""
    parsed: list[RunSummaryColumnSelection] = []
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
        pair = RunSummaryColumnSelection(code.strip(), aggregation)
        if pair not in parsed:
            parsed.append(pair)
    if len(parsed) > MAX_SUMMARY_COLUMNS:
        raise summary_request_refusal(f"at most {MAX_SUMMARY_COLUMNS} metric columns per request")
    return parsed


def _summary_quality(
    db: Session, actor: Principal, run_ids: list[UUID]
) -> tuple[dict[str, dict[str, int]], dict[UUID, StoredChannel], set[UUID]]:
    """Stored point counts per run and quality, after point overrides.

    A channel's sparse quality array is counted where it is stored. Only a channel with an
    applied quality override is fetched, so its points are counted as the override left them.
    """
    workspace_id = active_workspace(actor).id
    rows = db.execute(
        select(
            MeasurementChannel.id,
            MeasurementChannel.run_id,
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
            applied_point_override(quality_only=True),
        ).where(
            MeasurementChannel.workspace_id == workspace_id,
            MeasurementChannel.run_id.in_(run_ids),
        )
    ).all()
    curated = [row for row in rows if row[-1]]
    curated_channels = (
        {
            stored.channel.id: stored
            for stored in fetch_stored_channels(
                db,
                workspace_id,
                run_ids=sorted({row.run_id for row in curated}),
                channel_ids=[row.id for row in curated],
                include_source_value=False,
            )
        }
        if curated
        else {}
    )
    counts: dict[str, dict[str, int]] = {}
    all_bad = set()
    for channel_id, run_id, point_count, *by_code, _overridden in rows:
        if channel_id in curated_channels:
            by_code = np.bincount(
                curated_channels[channel_id].quality, minlength=len(CHANNEL_QUALITY_CODES)
            ).tolist()
        else:
            by_code[0] = point_count - sum(by_code[1:])
        if by_code[_BAD] == point_count:
            all_bad.add(channel_id)
        run = counts.setdefault(str(run_id), {})
        for name, count in zip(CHANNEL_QUALITY_CODES, by_code, strict=True):
            run[name] = run.get(name, 0) + int(count)
    return counts, curated_channels, all_bad


def summary_mappings_to_review(
    db: Session, actor: Principal, run_ids: list[UUID]
) -> dict[str, int]:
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
            DataSource.removed_at.is_(None),
            DataSource.run_id.in_(run_ids),
            MetricMapping.is_confirmed.is_(False),
        )
        .group_by(DataSource.run_id)
        .all()
    )
    return {str(run_id): count for run_id, count in rows}


@dataclass(frozen=True)
class MetricSummary:
    """A run's eligible series and the requested values when one series is unambiguous."""

    series_count: int
    numeric_observation_count: int
    excluded_observation_count: int
    unavailable_reason: RunSummaryUnavailableReason | None
    unit: str | None = None
    min: float | None = None
    max: float | None = None
    mean: float | None = None
    last: float | None = None
    last_tie_count: int | None = None
    skipped_readings: int = 0
    sparkline: RunSummarySparkline | None = None


def _series_key(part: ChannelStats) -> ChannelSeriesKey[UUID]:
    row = part.channel
    return (
        row.run_id,
        row.acquisition_id,
        row.measurement_type_id,
        row.measurement_type_version,
        row.unit_id,
        part.unit,
    )


def _stored_summary(
    chunks: list[ChannelStats], all_bad: set[UUID], need_points: bool
) -> MetricSummary | None:
    if any(part.import_gap for part in chunks):
        return MetricSummary(0, 0, sum(part.channel.point_count for part in chunks), "import_gap")
    if any(part.eligibility.reviewed for part in chunks):
        return None
    eligible = [part for part in chunks if part.eligibility.reason is None]
    excluded = sum(
        part.channel.point_count for part in chunks if part.eligibility.reason is not None
    )
    if not eligible:
        return MetricSummary(0, 0, excluded, "no_eligible_series")
    series = {_series_key(part) for part in eligible}
    if all(part.channel.id in all_bad or part.channel.max_value is None for part in eligible):
        if len(series) > 1:
            return MetricSummary(len(series), 0, excluded, "multiple_series")
        return MetricSummary(
            1, 0, excluded, "no_numeric_measurements", unit=eligible[0].unit, last_tie_count=0
        )
    if any(not part.complete for part in eligible):
        return None
    size = sum(part.channel.point_count for part in eligible)
    if len(series) > 1:
        return MetricSummary(len(series), size, excluded, "multiple_series")
    if need_points:
        return None
    latest = max(part.channel.last_time_hours for part in eligible)
    final = [part for part in eligible if part.channel.last_time_hours == latest]
    ties = sum(part.last_ties for part in final)
    return MetricSummary(
        1,
        size,
        excluded,
        None,
        unit=eligible[0].unit,
        min=min(value for part in eligible if (value := part.channel.min_value) is not None),
        max=max(value for part in eligible if (value := part.channel.max_value) is not None),
        last=final[0].channel.last_value if ties == 1 else None,
        last_tie_count=ties,
    )


def _point_summary(
    chunks: list[ChannelStats],
    stored: dict[UUID, StoredChannel],
    fingerprints: dict[str, str],
    trend: bool,
) -> MetricSummary:
    excluded = 0
    skipped = 0
    last_unread = -np.inf
    series: set[ChannelSeriesKey[UUID]] = set()
    parts = []
    for part in chunks:
        if part.eligibility.reason is not None and not part.eligibility.reviewed:
            excluded += part.channel.point_count
            continue
        item = stored[part.channel.id]
        mask = item.quality != _BAD
        if part.eligibility.reviewed:
            admitted = point_reasons(item, fingerprints) == None  # noqa: E711 - elementwise
            excluded += int((~admitted).sum())
            if not admitted.any():
                continue
            mask &= admitted
        unread = mask & np.isnan(item.value)
        if unread.any():
            skipped += int(unread.sum())
            last_unread = max(last_unread, float(item.time_hours[unread].max()))
        mask &= ~item.unavailable & ~unread
        series.add(_series_key(part))
        if mask.any():
            parts.append((item, mask))
    size = sum(int(mask.sum()) for _, mask in parts)
    if len(series) != 1:
        reason = "multiple_series" if series else "no_eligible_series"
        return MetricSummary(len(series), size, excluded, reason)
    unit = next(iter(series))[-1]
    if not size:
        return MetricSummary(1, 0, excluded, "no_numeric_measurements", unit=unit, last_tie_count=0)

    times = np.concatenate([item.time_hours[mask] for item, mask in parts])
    values = np.concatenate([item.value[mask] for item, mask in parts])
    if np.any(times[1:] <= times[:-1]):
        # Equal times retain the native series order by source, row, then column.
        sources = sorted({item.channel.data_source_id for item, _ in parts})
        columns = sorted({item.channel.column_name for item, _ in parts})
        counts = [mask.sum() for _, mask in parts]
        source = np.repeat(
            [sources.index(item.channel.data_source_id) for item, _ in parts], counts
        )
        column = np.repeat([columns.index(item.channel.column_name) for item, _ in parts], counts)
        rows = np.concatenate([item.row_index[mask] for item, mask in parts])
        order = np.lexsort((column, rows, source, times))
        times, values = times[order], values[order]
    result = summarize_readings(times, values, last_unread=last_unread)
    assert result is not None
    sparkline = None
    if trend:
        reduced = decimate_series(times, values, SPARKLINE_MAX_POINTS)
        sparkline = RunSummarySparkline(
            times=times[reduced.indices].tolist(),
            values=values[reduced.indices].tolist(),
            original_point_count=reduced.original_point_count,
        )
    return MetricSummary(
        1,
        size,
        excluded,
        None,
        unit=unit,
        min=result.min,
        max=result.max,
        mean=result.mean,
        last=result.last,
        last_tie_count=result.last_tie_count,
        skipped_readings=skipped,
        sparkline=sparkline,
    )


def _summaries(
    db: Session,
    actor: Principal,
    visible: list[UUID],
    requested: list[RunSummaryColumnSelection],
    candidates: list[str],
    stored: dict[UUID, StoredChannel],
    all_bad: set[UUID],
) -> tuple[dict[str, str], dict[tuple[str, str], MetricSummary], str | None]:
    columns = {code for code, _ in requested}
    codes = columns | set(candidates)
    if not codes:
        return {}, {}, None
    workspace = active_workspace(actor).id
    fingerprints = unit_evidence_fingerprints(db)
    names, groups = channel_stats(
        db,
        workspace,
        visible,
        sorted(codes),
        [code for code, aggregation in requested if aggregation == "last"],
        fingerprints,
    )
    means = {code for code, aggregation in requested if aggregation == "mean"}
    results: dict[tuple[str, str], MetricSummary] = {}
    present = {code for _, code in groups}
    priority = dict.fromkeys(code for code in candidates if code in present)
    for candidate in priority or [None]:
        pending = {}
        for key, chunks in groups.items():
            code = key[1]
            if code not in columns and code != candidate:
                continue
            summary = _stored_summary(chunks, all_bad, code in means or code == candidate)
            if summary is None:
                pending[key] = chunks
            else:
                results[key] = summary
        if pending:
            ids = [
                part.channel.id
                for chunks in pending.values()
                for part in chunks
                if part.channel.id not in stored
                and (part.eligibility.reason is None or part.eligibility.reviewed)
            ]
            if ids:
                for item in fetch_stored_channels(
                    db,
                    workspace,
                    run_ids=visible,
                    channel_ids=ids,
                    include_source_value=False,
                ):
                    stored[item.channel.id] = item
            for key, chunks in pending.items():
                results[key] = _point_summary(chunks, stored, fingerprints, key[1] == candidate)
        if candidate is None or any(
            code == candidate and summary.numeric_observation_count
            for (_, code), summary in results.items()
        ):
            return names, results, candidate
        columns.clear()
    return names, results, None


def summarize_metric_columns(
    db: Session,
    actor: Principal,
    visible: list[UUID],
    requested: list[RunSummaryColumnSelection],
) -> dict[tuple[str, str], MetricSummary]:
    """Read selected channel summaries without scanning unrelated runs-list quality arrays."""
    _, results, _ = _summaries(db, actor, visible, requested, [], {}, set())
    return results


def _single_unit(summaries: list[MetricSummary]) -> str | None:
    units = {summary.unit for summary in summaries}
    return units.pop() if len(units) == 1 else None


def summarize_runs(
    db: Session,
    actor: Principal,
    visible: list[UUID],
    requested: list[RunSummaryColumnSelection],
    candidates: list[str],
) -> RunSummaryResponse:
    """Quality counts, the headline trend and every requested metric column for visible runs."""
    quality, stored, all_bad = _summary_quality(db, actor, visible)
    mappings = summary_mappings_to_review(db, actor, visible)
    names, aggregates, headline = _summaries(
        db, actor, visible, requested, candidates, stored, all_bad
    )

    entries: list[RunSummaryEntry] = []
    for run_id in visible:
        key = str(run_id)
        counts = quality.get(key, {})
        trend = aggregates.get((key, headline)) if headline is not None else None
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
                    skipped_readings=summary.skipped_readings,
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
                sparkline=trend.sparkline if trend is not None else None,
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
            if headline is not None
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
