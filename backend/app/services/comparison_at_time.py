"""Full-resolution cohort summary readings for comparison time columns."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from fractions import Fraction
from math import inf, isfinite
from typing import Literal, NamedTuple
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.elapsed import exact_time_distance
from app.core.quality import MeasurementQuality
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    Acquisition,
    AssayResult,
    MeasurementType,
    Sample,
    Unit,
)
from app.schemas.run_comparison_treatments import ComparisonTimeReason
from app.schemas.runs import RunComparisonTimeRequest, RunComparisonTimeResult
from app.schemas.series import SeriesView
from app.services.acquisitions import ChannelSeriesKey
from app.services.assay_reads import AssayReadings, assay_projection
from app.services.channel_fetch import EPOCH, MICROSECOND
from app.services.channel_series import (
    ChannelSeries,
    ChannelSeriesIdentity,
    ChannelSeriesRead,
)
from app.services.run_companions import assay_effective_unit, sample_in_phase
from app.services.run_frame_hours import place_sample
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import RESULT_CENSORED, run_assay_ineligibility_reason


def _offset_hours(offset: np.int64) -> float:
    return (int(offset) / 1_000_000) / 3600.0


@dataclass(frozen=True)
class _Readings:
    hours: NDArray[np.float64]
    values: NDArray[np.float64]
    distant_offsets: NDArray[np.int64] | None = None

    def neighbors(self, requested: float) -> list[tuple[float, float, int]]:
        right = int(self.hours.searchsorted(requested))
        candidates = []
        for position in range(max(0, right - 1), min(right + 1, self.hours.size)):
            if self.distant_offsets is None:
                hours = float(self.hours[position])
                count = int(self.hours.searchsorted(hours, side="right")) - int(
                    self.hours.searchsorted(hours)
                )
            else:
                hours = _offset_hours(self.distant_offsets[position])
                count = bisect_right(self.distant_offsets, hours, key=_offset_hours) - bisect_left(
                    self.distant_offsets, hours, key=_offset_hours
                )
            candidates.append((hours, float(self.values[position]), count))
        return candidates


type TimeSeriesIdentity = tuple[
    Literal["timeseries", "assay"], int | None, UUID | None, str | None, str | None
]


@dataclass
class _TimedSeries:
    acquisition_id: UUID | None
    unit: str | None
    tolerance_hours: int
    identity: TimeSeriesIdentity
    assay_readings: AssayReadings = field(default_factory=AssayReadings)
    readings: _Readings | None = None
    # The plot leaves out a series with any sample it cannot place, so its cells do too.
    unplaced: ComparisonTimeReason | None = None
    # Counts selected bad readings, which the plot draws and a cell never reports.
    plotted: bool = False

    @property
    def usable(self) -> bool:
        return self.plotted and self.unplaced is None

    def order_assays(self) -> None:
        if self.unplaced is None and self.assay_readings.hours:
            hours, values = self.assay_readings.columns()
            order = hours.argsort(kind="stable")
            self.readings = _Readings(hours[order], values[order])
            self.assay_readings = AssayReadings()

    def fill_nearest(self, result: RunComparisonTimeResult) -> None:
        result.acquisition_id = self.acquisition_id
        result.unit = self.unit
        if self.readings is None:
            result.reason = self.unplaced or "no_value"
            return

        at = result.requested_hours
        target = Fraction(at)
        neighbors = self.readings.neighbors(at)
        distances = [exact_time_distance(hours, target) for hours, _, _ in neighbors]
        distance = min(distances)
        winners = [
            reading
            for reading, delta in zip(neighbors, distances, strict=True)
            if delta == distance
        ]
        observation_hours, value, _ = winners[0]
        result.observation_hours = observation_hours
        result.distance_hours = float(distance)
        result.tie_count = sum(count for _, _, count in winners)
        if result.tie_count > 1:
            result.reason = "tie"
        elif distance > self.tolerance_hours:
            result.reason = "out_of_tolerance"
        elif not isfinite(value):
            result.reason = "no_value"
        else:
            result.value = value


type _ComparisonSeriesKey = (
    tuple[Literal["measurements"], ChannelSeriesKey[str]]
    | tuple[Literal["assay_results"], UUID | None, int | None, UUID | None, str | None]
)


class TimeCell(NamedTuple):
    """A resolved cell and, when it has a value, the identity that lets it be pooled."""

    result: RunComparisonTimeResult
    identity: TimeSeriesIdentity | None


class ComparisonAtTimes:
    """Collect eligible observations by native series and resolve the requested cells."""

    def __init__(self, columns: list[RunComparisonTimeRequest]) -> None:
        self.columns = columns
        self.metric_codes = {column.metric_code for column in columns}
        self._series: dict[tuple[str, str], dict[_ComparisonSeriesKey, _TimedSeries]] = defaultdict(
            dict
        )
        self._anchored_runs: set[str] | None = None

    def _register_channel(self, identity: ChannelSeriesIdentity) -> _TimedSeries:
        series = self._series[identity.run_id, identity.variable_name]
        return series.setdefault(
            ("measurements", identity.key),
            _TimedSeries(
                identity.acquisition.id,
                identity.unit,
                1,
                (
                    "timeseries",
                    identity.measurement_type_version,
                    identity.unit_id,
                    identity.method,
                    identity.basis,
                ),
            ),
        )

    def _candidates(self, run_id: str, metric_code: str) -> list[_TimedSeries]:
        """Return the series the plot can use, or every registered series when it can use none."""
        registered = list(self._series.get((run_id, metric_code), {}).values())
        return [item for item in registered if item.usable] or registered

    def withhold(self, identity: ChannelSeriesIdentity) -> None:
        """A competing acquisition with a gap must still block a nearest-time value."""
        self._register_channel(identity).plotted = True

    def read_channels(
        self,
        result: ChannelSeriesRead,
        anchors: dict[str, datetime],
        *,
        anchored: bool,
        absolute: bool,
    ) -> None:
        """Register each requested channel identity and collect its placeable readings."""
        self._anchored_runs = set(anchors) if anchored else None
        for exclusion in result.quality_exclusions:
            if exclusion.identity.variable_name in self.metric_codes:
                self._register_channel(exclusion.identity)
        for series in result.series:
            identity = series.identity
            if identity.variable_name not in self.metric_codes:
                continue
            channel = self._register_channel(identity)
            anchor = anchors.get(identity.run_id) if anchored else None
            if anchored and anchor is None:
                continue
            if (anchored or absolute) and series.points.missing_instant_count:
                channel.unplaced = "missing_absolute_timestamps"
                continue
            channel.plotted = bool(series.points.plottable.any())
            channel.readings = self._channel_readings(series, anchor)

    def _channel_readings(
        self, series: ChannelSeries, anchor_ts: datetime | None
    ) -> _Readings | None:
        points = series.points
        selected = points.quality != CHANNEL_QUALITY_CODES.index("bad")
        values = np.where(points.unavailable[selected], np.nan, points.value[selected])
        if not values.size:
            return None
        if anchor_ts is None:
            return _Readings(points.time_hours[selected], values)

        offsets = points.instants[selected] - (anchor_ts - EPOCH) // MICROSECOND
        if (offsets[:-1] > offsets[1:]).any():
            order = offsets.argsort(kind="stable")
            offsets, values = offsets[order], values[order]
        hours = (offsets / 1_000_000) / 3600.0
        # The request bounds keep search positions exact. Distant samples can still need
        # integer division to avoid rounding their offsets before measuring distance.
        distant = offsets if max(abs(int(offsets[0])), abs(int(offsets[-1]))) > 2**53 else None
        return _Readings(hours, values, distant)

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
            query = query.where(sample_in_phase(phase_filter))
        rows = db.execute(query.execution_options(yield_per=1000))
        for row in rows:
            run_id = str(row.run_id)
            view = views[run_id]
            key: _ComparisonSeriesKey = (
                "assay_results",
                row.acquisition_id,
                row.measurement_type_version,
                row.canonical_unit_id,
                row.effective_method,
            )
            series = self._series[run_id, row.code]
            if key not in series:
                series[key] = _TimedSeries(
                    row.acquisition_id,
                    row.symbol,
                    4,
                    (
                        "assay",
                        row.measurement_type_version,
                        row.canonical_unit_id,
                        row.effective_method,
                        row.basis,
                    ),
                )
            if row.quality not in qualities:
                continue
            placement = place_sample(row.sample_time_hours, row.sample_ts_utc, view)
            if placement.missing is not None:
                series[key].unplaced = placement.missing
            elif placement.view_hours is None:
                series[key].unplaced = "missing_relative_time"
            else:
                series[key].plotted = True
                if row.quality != "bad":
                    series[key].assay_readings.append(
                        placement.view_hours,
                        row.canonical_value_numeric
                        if row.canonical_value_numeric is not None and row.censoring is None
                        else np.nan,
                    )

    def results(self, run_ids: list[str]) -> list[TimeCell]:
        """Return one cell per run and request; a cell without a value names the reason."""
        for key in self._series:
            series = self._candidates(*key)
            if len(series) == 1:
                series[0].order_assays()
        cells = []
        for column in self.columns:
            for run_id in run_ids:
                series = self._candidates(run_id, column.metric_code)
                result = RunComparisonTimeResult(
                    run_id=run_id, series_count=len(series), **column.model_dump()
                )
                if len(series) == 1:
                    series[0].fill_nearest(result)
                elif any(item.usable for item in series):
                    result.reason = "multiple_series"
                else:
                    result.reason = next(
                        (item.unplaced for item in series if item.unplaced), "no_value"
                    )
                if self._anchored_runs is not None and run_id not in self._anchored_runs:
                    result.reason = "missing_anchor"
                identity = series[0].identity if result.value is not None else None
                cells.append(TimeCell(result, identity))
        return cells


def _eligible_assays(
    db: Session, run_ids: list[str]
) -> Select[
    UUID,
    UUID | None,
    int | None,
    UUID | None,
    float | None,
    str,
    str,
    str | None,
    str,
    str,
    *tuple[object, ...],
]:
    reason = run_assay_ineligibility_reason(
        AssayResult, MeasurementType, unit_fingerprints=unit_evidence_fingerprints(db)
    )
    return (
        select(
            AssayResult.run_id,
            AssayResult.acquisition_id,
            AssayResult.measurement_type_version,
            assay_effective_unit().label("canonical_unit_id"),
            AssayResult.canonical_value_numeric,
            AssayResult.quality,
            func.coalesce(AssayResult.method, MeasurementType.method).label("effective_method"),
            MeasurementType.basis,
            MeasurementType.code,
            Unit.symbol,
            Sample.sample_time_hours,
            Sample.sample_ts_utc,
            AssayResult.censoring,
        )
        .select_from(AssayResult)
        .join(MeasurementType, AssayResult.measurement_type_id == MeasurementType.id)
        .join(Unit, assay_effective_unit() == Unit.id)
        .outerjoin(Acquisition, Acquisition.id == AssayResult.acquisition_id)
        .join(Sample, Sample.id == AssayResult.sample_id)
        .where(
            AssayResult.run_id.in_(run_ids),
            ~assay_projection(),
            reason.is_(None) | (reason == RESULT_CENSORED),
            AssayResult.value_text.is_not(None)
            | (
                (AssayResult.canonical_value_numeric > -inf)
                & (AssayResult.canonical_value_numeric < inf)
            ),
        )
    )
