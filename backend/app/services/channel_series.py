"""Native measurement series of selected runs, read from stored channel rows."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace
from app.core.elapsed import elapsed_hours
from app.core.quality import MeasurementQuality
from app.models.domain import CHANNEL_QUALITY_CODES
from app.schemas.auth import Principal
from app.schemas.series import AcquisitionRead, SeriesDescriptor, SeriesView
from app.services.acquisitions import (
    ChannelSeriesKey,
    SeriesEligibilityKey,
    SeriesEligibilityOrder,
    SeriesOrder,
    SeriesQualityKey,
    nulls_last,
    source_cell_origin,
)
from app.services.channel_fetch import (
    EPOCH,
    MICROSECOND,
    NO_INSTANT,
    StoredChannel,
    fetch_stored_channels,
)
from app.services.channel_windows import in_phase, phase_windows, within
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.stored_channel_eligibility import stored_channel_ineligibility


@dataclass(frozen=True)
class ChannelSeriesIdentity:
    """One native series; catalogue and view identity are supplied by its read snapshot."""

    run_id: str
    variable_name: str
    acquisition: AcquisitionRead
    measurement_type_id: UUID
    measurement_type_version: int | None
    unit_id: UUID | None
    unit: str | None
    method: str | None
    basis: str | None

    @property
    def key(self) -> ChannelSeriesKey[str]:
        """Return the partition that separates one native series from another."""
        return (
            self.run_id,
            self.acquisition.id,
            self.measurement_type_id,
            self.measurement_type_version,
            self.unit_id,
            self.unit,
        )

    def descriptor(self, catalog_fingerprint: str, view: SeriesView) -> SeriesDescriptor:
        """Freeze the series in the requested coordinate view."""
        return SeriesDescriptor(
            acquisition=self.acquisition,
            metric_id=self.measurement_type_id,
            metric_version=self.measurement_type_version,
            unit_id=self.unit_id,
            unit_symbol=self.unit,
            method=self.method,
            basis=self.basis,
            catalog_fingerprint=catalog_fingerprint,
            view=view,
        )


@dataclass(frozen=True)
class ChannelSource:
    """The generation and source column that hold a run of stored points."""

    ingestion_job_id: UUID
    data_source_id: UUID
    column_name: str
    source_unit_id: UUID | None = None


@dataclass(frozen=True)
class ChannelPoint:
    """One stored observation: its identity and its value before any decimation.

    Attributes:
        ingestion_job_id: Generation that stored the point.
        data_source_id: Source whose retained file holds the cell.
        column_name: Parser column of the cell.
        row_index: Source row of the cell.
        time_hours: Elapsed hours on the run's own clock.
        ts_utc: Observed UTC instant, None where time is projected.
        value: Value in the series' unit after point overrides, NaN where there is none.
        quality: Quality after point overrides.
        unavailable: Whether the source reported the point without a finite value.
    """

    ingestion_job_id: UUID
    data_source_id: UUID
    column_name: str
    row_index: int
    time_hours: float
    ts_utc: datetime | None
    value: float
    quality: MeasurementQuality
    unavailable: bool

    @property
    def observation_origin(self) -> dict[str, str | int]:
        """Return the source coordinates of the point, stable across generations."""
        return source_cell_origin(self.data_source_id, self.row_index, self.column_name)

    def view_hours(self, anchor_ts: datetime | None) -> float:
        """Return the point's run-relative or anchor-relative coordinate."""
        if anchor_ts is None:
            return self.time_hours
        if self.ts_utc is None:
            raise ValueError("an anchored series holds a point without a UTC instant")
        return elapsed_hours(self.ts_utc, anchor_ts)


@dataclass(frozen=True, eq=False)
class ChannelPoints:
    """The points of one native series as equal-length arrays, in series order.

    Points are ordered by time, then data source, row index and column.

    Attributes:
        sources: The generations and columns the points come from.
        source: Position in ``sources`` of every point's source.
        row_index: Source row of every point.
        time_hours: Elapsed hours of every point.
        value: Value of every point, NaN where there is no number.
        quality: Index of every point's quality in ``CHANNEL_QUALITY_CODES``.
        unavailable: Which points the source reported without a finite value.
        instants: Microseconds since 2000-01-01 UTC, ``NO_INSTANT`` where not stored.
    """

    sources: tuple[ChannelSource, ...]
    source: NDArray[np.intp]
    row_index: NDArray[np.int64]
    time_hours: NDArray[np.float64]
    value: NDArray[np.float64]
    quality: NDArray[np.int16]
    unavailable: NDArray[np.bool_]
    instants: NDArray[np.int64]

    def __len__(self) -> int:
        """Count the points."""
        return int(self.time_hours.size)

    @property
    def plottable(self) -> NDArray[np.bool_]:
        """Mark the points that hold a usable number."""
        return ~self.unavailable & ~np.isnan(self.value)

    @property
    def missing_instant_count(self) -> int:
        """Count the plottable points that have no stored UTC instant."""
        return int((self.plottable & (self.instants == NO_INSTANT)).sum())

    def point(self, position: int) -> ChannelPoint:
        """Return the point at ``position`` with its observation identity."""
        source = self.sources[int(self.source[position])]
        instant = int(self.instants[position])
        return ChannelPoint(
            ingestion_job_id=source.ingestion_job_id,
            data_source_id=source.data_source_id,
            column_name=source.column_name,
            row_index=int(self.row_index[position]),
            time_hours=float(self.time_hours[position]),
            ts_utc=None if instant == NO_INSTANT else EPOCH + instant * MICROSECOND,
            value=float(self.value[position]),
            quality=CHANNEL_QUALITY_CODES[int(self.quality[position])],
            unavailable=bool(self.unavailable[position]),
        )


@dataclass(frozen=True, eq=False)
class ChannelSeries:
    """One native series of the selection and the counts of its selected points.

    Attributes:
        identity: Scientific identity of the series.
        variable_display_name: The metric's catalog name, else the source column label of the
            series' earliest point that holds a number.
        points: Eligible points whose quality is selected, plus the eligible points the
            source reported unavailable, which mark a break whatever their quality.
        selected_count: Points whose quality is selected, eligible or not.
        eligible: Whether a point whose quality is selected is eligible.
        non_numeric_count: Points whose quality is selected that hold no number.
        plottable_count: Eligible points whose quality is selected that hold a number.
    """

    identity: ChannelSeriesIdentity
    variable_display_name: str
    points: ChannelPoints
    selected_count: int
    eligible: bool
    non_numeric_count: int
    plottable_count: int


@dataclass(frozen=True)
class ChannelQualityExclusion:
    """The eligible points of one native series that the quality selection left out."""

    identity: ChannelSeriesIdentity
    quality: str
    count: int


@dataclass(frozen=True)
class ChannelSeriesRead:
    """Every native series the selection holds, with what it withheld.

    Attributes:
        series: Series holding a point whose quality is selected, ordered by run, metric
            code, acquisition, metric version and unit.
        quality_exclusions: Counts of eligible points per series and unselected quality.
        eligibility_exclusions: Counts of ineligible points per run, acquisition, metric,
            unit and reason, whatever their quality.
    """

    series: tuple[ChannelSeries, ...]
    quality_exclusions: tuple[ChannelQualityExclusion, ...]
    eligibility_exclusions: tuple[dict[str, Any], ...]

    def for_metrics(self, codes: Sequence[str]) -> ChannelSeriesRead:
        """Keep only the series and exclusions that belong to the selected metrics."""
        selected = set(codes)
        return ChannelSeriesRead(
            tuple(item for item in self.series if item.identity.variable_name in selected),
            tuple(
                item for item in self.quality_exclusions if item.identity.variable_name in selected
            ),
            tuple(
                item for item in self.eligibility_exclusions if item["variable_name"] in selected
            ),
        )


@dataclass
class _Gathered:
    identity: ChannelSeriesIdentity
    order: SeriesOrder
    display_names: list[tuple[float, str]] = field(default_factory=list)
    sources: list[ChannelSource] = field(default_factory=list)
    parts: list[tuple[NDArray, ...]] = field(default_factory=list)
    selected_count: int = 0
    eligible: bool = False
    non_numeric_count: int = 0
    plottable_count: int = 0


def point_reasons(stored: StoredChannel, unit_fingerprints: dict[str, str]) -> NDArray:
    """Return the unit-ineligibility reason of every point of a channel, None where admitted."""
    ineligibility = stored_channel_ineligibility(
        stored.channel, unit_fingerprints=unit_fingerprints
    )
    reasons = np.full(stored.row_index.size, ineligibility.reason, dtype=object)
    for first, last, reason in ineligibility.reviewed:
        reasons[(stored.row_index >= first) & (stored.row_index <= last)] = reason
    return reasons


def _ordered_points(gathered: _Gathered) -> ChannelPoints:
    if gathered.parts:
        source, row_index, time_hours, value, quality, unavailable, instants = (
            np.concatenate(arrays) for arrays in zip(*gathered.parts, strict=True)
        )
    else:
        source = np.empty(0, dtype=np.intp)
        row_index = instants = np.empty(0, dtype=np.int64)
        time_hours = value = np.empty(0, dtype=np.float64)
        quality = np.empty(0, dtype=np.int16)
        unavailable = np.empty(0, dtype=np.bool_)
    data_sources = sorted({str(item.data_source_id) for item in gathered.sources})
    columns = sorted({item.column_name for item in gathered.sources})
    source_rank = np.array(
        [data_sources.index(str(item.data_source_id)) for item in gathered.sources], dtype=np.intp
    )
    column_rank = np.array(
        [columns.index(item.column_name) for item in gathered.sources], dtype=np.intp
    )
    order = np.lexsort((column_rank[source], row_index, source_rank[source], time_hours))
    return ChannelPoints(
        sources=tuple(gathered.sources),
        source=source[order],
        row_index=row_index[order],
        time_hours=time_hours[order],
        value=value[order],
        quality=quality[order],
        unavailable=unavailable[order],
        instants=instants[order],
    )


def read_channel_series(
    db: Session,
    actor: Principal,
    *,
    run_ids: Sequence[str | UUID],
    metric_codes: Sequence[str] | None = None,
    acquisition_ids: Sequence[UUID] | None = None,
    qualities: Sequence[str] | None = None,
    start_hours: float | None = None,
    end_hours: float | None = None,
    phase_type: str | None = None,
) -> ChannelSeriesRead:
    """Read the native series of the actor's runs from channel rows, without decimation.

    Segments and chunks of one acquisition, metric, metric version and unit are stitched
    into one series. Point overrides are applied before any filter, so a curated quality
    or value is the one filtered and returned. The hour window and the phase bound the
    points on the run's own clock, before eligibility and quality are counted.

    Args:
        db: Session of the snapshot to read.
        actor: Principal whose active workspace owns the runs.
        run_ids: Runs to read.
        metric_codes: Metric codes to keep; None keeps every metric.
        acquisition_ids: Acquisitions to keep; None keeps every acquisition.
        qualities: Qualities to keep; None keeps every quality.
        start_hours: Earliest elapsed hour to keep.
        end_hours: Latest elapsed hour to keep.
        phase_type: Keep only the points inside a declared phase of this type.
    """
    channels = fetch_stored_channels(
        db,
        active_workspace(actor).id,
        run_ids=run_ids,
        metric_codes=metric_codes,
        acquisition_ids=acquisition_ids,
        start_hours=start_hours,
        end_hours=end_hours,
    )
    unit_fingerprints = unit_evidence_fingerprints(db)
    windows = None if phase_type is None else phase_windows(db, run_ids, phase_type)
    selected_codes = (
        None
        if qualities is None
        else [code for code, name in enumerate(CHANNEL_QUALITY_CODES) if name in qualities]
    )
    descriptors: dict[UUID, AcquisitionRead] = {}
    gathered: dict[ChannelSeriesKey[str], _Gathered] = {}
    excluded: dict[SeriesQualityKey, int] = {}
    ineligible: dict[SeriesEligibilityKey, int] = {}
    ineligible_order: dict[SeriesEligibilityKey, SeriesEligibilityOrder]
    ineligible_order = {}

    for stored in channels:
        channel = stored.channel
        if channel.acquisition_id not in descriptors:
            descriptors[channel.acquisition_id] = AcquisitionRead.model_validate(stored.acquisition)
        identity = ChannelSeriesIdentity(
            run_id=str(channel.run_id),
            variable_name=stored.metric_code,
            acquisition=descriptors[channel.acquisition_id],
            measurement_type_id=channel.measurement_type_id,
            measurement_type_version=channel.measurement_type_version,
            unit_id=channel.unit_id,
            unit=stored.unit,
            method=stored.method,
            basis=stored.basis,
        )
        key = identity.key
        inside = within(stored.time_hours, start_hours, end_hours)
        if windows is not None:
            inside &= in_phase(stored, windows.get(channel.run_id, []))
        if not inside.any():
            continue
        reasons = point_reasons(stored, unit_fingerprints)[inside]
        value = stored.value[inside]
        quality = stored.quality[inside]
        unavailable = stored.unavailable[inside]
        admitted = reasons == None  # noqa: E711 - elementwise comparison of an object array
        selected = (
            np.ones(value.size, dtype=np.bool_)
            if selected_codes is None
            else np.isin(quality, selected_codes)
        )
        missing = np.isnan(value)

        for reason in {reason for reason in reasons.tolist() if reason is not None}:
            group = (
                channel.run_id,
                channel.acquisition_id,
                channel.measurement_type_id,
                stored.metric_code,
                channel.unit_id,
                stored.unit,
                reason,
            )
            ineligible[group] = ineligible.get(group, 0) + int((reasons == reason).sum())
            ineligible_order[group] = (
                channel.run_id,
                stored.metric_code_rank,
                channel.acquisition_id,
                reason,
                channel.measurement_type_id,
                nulls_last(channel.unit_id),
                nulls_last(stored.unit),
            )
        for code in np.unique(quality[admitted & ~selected]).tolist():
            group = (*key, CHANNEL_QUALITY_CODES[code])
            excluded[group] = excluded.get(group, 0) + int(
                (admitted & ~selected & (quality == code)).sum()
            )

        series = gathered.setdefault(
            key,
            _Gathered(
                identity=identity,
                order=(
                    channel.run_id,
                    stored.metric_code_rank,
                    channel.acquisition_id,
                    nulls_last(channel.measurement_type_version),
                    nulls_last(channel.unit_id),
                    nulls_last(stored.unit),
                ),
            ),
        )
        series.selected_count += int(selected.sum())
        series.eligible = series.eligible or bool((selected & admitted).any())
        series.non_numeric_count += int((selected & missing).sum())
        series.plottable_count += int((selected & admitted & ~missing).sum())
        kept = admitted & (selected | unavailable) & (~missing | unavailable)
        if not kept.any():
            continue
        time_hours = stored.time_hours[inside][kept]
        numbered = ~missing[kept] & ~unavailable[kept]
        if numbered.any():
            series.display_names.append(
                (
                    float(time_hours[numbered].min()),
                    stored.metric_name or channel.variable_display_name or stored.metric_code,
                )
            )
        series.parts.append(
            (
                np.full(time_hours.size, len(series.sources), dtype=np.intp),
                stored.row_index[inside][kept],
                time_hours,
                value[kept],
                quality[kept],
                unavailable[kept],
                stored.instants[inside][kept],
            )
        )
        series.sources.append(
            ChannelSource(
                ingestion_job_id=channel.ingestion_job_id,
                data_source_id=channel.data_source_id,
                column_name=channel.column_name,
                source_unit_id=channel.source_unit_id,
            )
        )

    identities = {key: item.identity for key, item in gathered.items()}
    return ChannelSeriesRead(
        series=tuple(
            ChannelSeries(
                identity=item.identity,
                variable_display_name=min(item.display_names, key=lambda name: name[0])[1]
                if item.display_names
                else item.identity.variable_name,
                points=_ordered_points(item),
                selected_count=item.selected_count,
                eligible=item.eligible,
                non_numeric_count=item.non_numeric_count,
                plottable_count=item.plottable_count,
            )
            for item in sorted(gathered.values(), key=lambda item: item.order)
            if item.selected_count
        ),
        quality_exclusions=tuple(
            ChannelQualityExclusion(identity=identities[group[:-1]], quality=group[-1], count=count)
            for group, count in sorted(
                excluded.items(),
                key=lambda item: (
                    UUID(item[0][0]),
                    *item[0][1:3],
                    *(nulls_last(value) for value in item[0][3:6]),
                    item[0][6],
                ),
            )
        ),
        eligibility_exclusions=tuple(
            {
                "run_id": run_id,
                "acquisition_id": acquisition_id,
                "measurement_type_id": metric_id,
                "variable_name": variable_name,
                "unit_id": unit_id,
                "unit": unit,
                "ineligibility_reason": reason,
                "count": count,
            }
            for (
                run_id,
                acquisition_id,
                metric_id,
                variable_name,
                unit_id,
                unit,
                reason,
            ), count in sorted(ineligible.items(), key=lambda item: ineligible_order[item[0]])
        ),
    )
