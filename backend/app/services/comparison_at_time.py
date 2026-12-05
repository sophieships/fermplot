"""Full-resolution cohort summary readings for comparison time columns."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from math import inf, isfinite
from operator import itemgetter
from uuid import UUID

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.core.elapsed import elapsed_hours, exact_time_distance
from app.core.quality import MeasurementQuality
from app.models.domain import Acquisition, AssayResult, MeasurementType, ProcessPhase, Sample, Unit
from app.schemas.runs import (
    RunComparisonMetric,
    RunComparisonTimeRequest,
    RunComparisonTimeResult,
)
from app.schemas.series import SeriesView
from app.services.assay_reads import assay_projection
from app.services.channel_series import ChannelSeries, ChannelSeriesIdentity
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import run_assay_ineligibility_reason


@dataclass
class _TimedSeries:
    acquisition_id: UUID
    unit: str | None
    tolerance_hours: int
    readings: list[tuple[float, float]] = field(default_factory=list)

    def fill_nearest(self, result: RunComparisonTimeResult) -> None:
        result.acquisition_id = self.acquisition_id
        result.unit = self.unit
        if not self.readings:
            return

        time_of = itemgetter(0)
        at = result.requested_hours
        target = Fraction(at)
        right = bisect_left(self.readings, at, key=time_of)
        neighbors = self.readings[max(0, right - 1) : right + 1]
        distances = [exact_time_distance(hours, target) for hours, _ in neighbors]
        distance = min(distances)
        winners = [
            reading
            for reading, delta in zip(neighbors, distances, strict=True)
            if delta == distance
        ]
        observation_hours, value = winners[0]
        result.observation_hours = observation_hours
        try:
            result.distance_hours = float(distance)
        except OverflowError:
            result.distance_hours = str(Decimal(distance.numerator) / Decimal(distance.denominator))
        if distance <= self.tolerance_hours:
            result.tie_count = sum(
                bisect_right(self.readings, hours, key=time_of)
                - bisect_left(self.readings, hours, key=time_of)
                for hours, _ in winners
            )
            if result.tie_count == 1:
                result.value = value


class ComparisonAtTimes:
    """Collect eligible observations by native series and resolve the requested cells."""

    def __init__(self, columns: list[RunComparisonTimeRequest]) -> None:
        self.columns = columns
        self.metric_codes = {column.metric_code for column in columns}
        self._series: dict[tuple[str, str], dict[tuple, _TimedSeries]] = defaultdict(dict)

    def register_channel(self, identity: ChannelSeriesIdentity) -> _TimedSeries:
        """Retain the channel identity even when the selection has no usable reading."""
        series = self._series[identity.run_id, identity.variable_name]
        return series.setdefault(
            ("measurements", identity.key), _TimedSeries(identity.acquisition.id, identity.unit, 1)
        )

    def read_channel(self, series: ChannelSeries, anchor_ts: datetime | None) -> None:
        """Collect eligible channel readings before chart decimation."""
        readings = self.register_channel(series.identity).readings
        for position in series.points.plottable.nonzero()[0]:
            point = series.points.point(int(position))
            if point.quality != "bad" and isfinite(point.value):
                readings.append((point.view_hours(anchor_ts), point.value))

    def read_assays(
        self,
        db: Session,
        views: dict[str, SeriesView],
        qualities: tuple[MeasurementQuality, ...],
        phase_filter: str | None,
    ) -> None:
        """Collect independent canonical assay values at their sample collection times."""
        if not views:
            return
        query = _eligible_assays(db, list(views)).where(MeasurementType.code.in_(self.metric_codes))
        if phase_filter is not None:
            query = query.where(
                select(ProcessPhase.id)
                .where(
                    ProcessPhase.run_id == AssayResult.run_id,
                    ProcessPhase.phase_type == phase_filter,
                    or_(
                        ProcessPhase.start_time_hours.is_(None),
                        Sample.sample_time_hours >= ProcessPhase.start_time_hours,
                    ),
                    or_(
                        ProcessPhase.end_time_hours.is_(None),
                        Sample.sample_time_hours <= ProcessPhase.end_time_hours,
                    ),
                    or_(
                        ProcessPhase.start_ts_utc.is_(None),
                        Sample.sample_ts_utc >= ProcessPhase.start_ts_utc,
                    ),
                    or_(
                        ProcessPhase.end_ts_utc.is_(None),
                        Sample.sample_ts_utc <= ProcessPhase.end_ts_utc,
                    ),
                )
                .exists()
            )
        rows = db.execute(query.execution_options(yield_per=1000))
        for row in rows:
            run_id = str(row.run_id)
            view = views[run_id]
            key = (
                "assay_results",
                row.acquisition_id,
                row.measurement_type_version,
                row.canonical_unit_id,
                row.effective_method,
            )
            series = self._series[run_id, row.code].setdefault(
                key, _TimedSeries(row.acquisition_id, row.symbol, 4)
            )
            if row.quality == "bad" or row.quality not in qualities:
                continue
            hours, instant = row.sample_time_hours, row.sample_ts_utc
            if view.frame == "anchor_relative":
                if instant is None or view.anchor_ts_utc is None:
                    continue
                hours = elapsed_hours(instant, view.anchor_ts_utc)
            elif view.frame == "absolute" and instant is None:
                continue
            if hours is not None and isfinite(hours):
                series.readings.append((hours, row.canonical_value_numeric))

    def results(self, run_ids: list[str]) -> list[RunComparisonTimeResult]:
        """Return one cell per run and request, withholding cells with multiple series."""
        for series in self._series.values():
            if len(series) == 1:
                next(iter(series.values())).readings.sort(key=itemgetter(0))
        cells = []
        for column in self.columns:
            for run_id in run_ids:
                series = self._series.get((run_id, column.metric_code), {})
                result = RunComparisonTimeResult(
                    run_id=run_id, series_count=len(series), **column.model_dump()
                )
                if len(series) == 1:
                    next(iter(series.values())).fill_nearest(result)
                cells.append(result)
        return cells


def _eligible_assays(db: Session, run_ids: list[str]) -> Select:
    return (
        select(
            AssayResult.run_id,
            AssayResult.acquisition_id,
            AssayResult.measurement_type_version,
            AssayResult.canonical_unit_id,
            AssayResult.canonical_value_numeric,
            AssayResult.quality,
            func.coalesce(AssayResult.method, MeasurementType.method).label("effective_method"),
            MeasurementType.code,
            Unit.symbol,
            Sample.sample_time_hours,
            Sample.sample_ts_utc,
        )
        .select_from(AssayResult)
        .join(MeasurementType, AssayResult.measurement_type_id == MeasurementType.id)
        .join(Unit, AssayResult.canonical_unit_id == Unit.id)
        .outerjoin(Acquisition, Acquisition.id == AssayResult.acquisition_id)
        .join(Sample, Sample.id == AssayResult.sample_id)
        .where(
            AssayResult.run_id.in_(run_ids),
            ~assay_projection(),
            run_assay_ineligibility_reason(
                AssayResult, MeasurementType, unit_fingerprints=unit_evidence_fingerprints(db)
            ).is_(None),
            AssayResult.canonical_value_numeric > -inf,
            AssayResult.canonical_value_numeric < inf,
        )
    )


def comparison_assay_metrics(db: Session, run_ids: list[str]) -> list[RunComparisonMetric]:
    """List the metrics with eligible timed independent assays for the column picker."""
    rows = (
        _eligible_assays(db, run_ids)
        .with_only_columns(
            MeasurementType.code, MeasurementType.name, Unit.symbol, AssayResult.run_id
        )
        .where(
            AssayResult.quality.in_(("good", "suspect")),
            or_(Sample.sample_time_hours.isnot(None), Sample.sample_ts_utc.isnot(None)),
        )
        .distinct()
        .order_by(MeasurementType.code, Unit.symbol, AssayResult.run_id)
    )
    metrics = {}
    for code, name, unit, run_id in db.execute(rows):
        metric = metrics.setdefault(
            code,
            RunComparisonMetric(
                variable_name=code, variable_display_name=name, units=[], run_ids=[]
            ),
        )
        if unit not in metric.units:
            metric.units.append(unit)
        if str(run_id) not in metric.run_ids:
            metric.run_ids.append(str(run_id))
    return list(metrics.values())
