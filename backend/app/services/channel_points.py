"""Native channel point arrays and the individual observations they represent."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import numpy as np
from numpy.typing import NDArray

from app.core.elapsed import elapsed_hours
from app.core.quality import MeasurementQuality
from app.models.domain import CHANNEL_QUALITY_CODES
from app.services.acquisitions import source_cell_origin
from app.services.channel_fetch import EPOCH, MICROSECOND, NO_INSTANT


@dataclass(frozen=True)
class ChannelSource:
    """The generation and source column that hold a run of stored points."""

    ingestion_job_id: UUID
    data_source_id: UUID
    column_name: str
    source_unit_id: UUID | None = None
    source_row: str | None = None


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
    source_row: str | None = None

    @property
    def observation_origin(self) -> dict[str, str | int]:
        """Return the source coordinates of the point, stable across generations."""
        return source_cell_origin(
            self.data_source_id, self.row_index, self.column_name, self.source_row
        )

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
            source_row=source.source_row,
            row_index=int(self.row_index[position]),
            time_hours=float(self.time_hours[position]),
            ts_utc=None if instant == NO_INSTANT else EPOCH + instant * MICROSECOND,
            value=float(self.value[position]),
            quality=CHANNEL_QUALITY_CODES[int(self.quality[position])],
            unavailable=bool(self.unavailable[position]),
        )

    def origins(self, indices: NDArray[np.intp]) -> tuple[dict[str, str | int], ...]:
        """Return the retained source coordinates in display order."""
        columns = [(str(s.data_source_id), s.column_name, s.source_row) for s in self.sources]
        return tuple(
            source_cell_origin(columns[source][0], row, columns[source][1], columns[source][2])
            for source, row in zip(
                self.source[indices].tolist(), self.row_index[indices].tolist(), strict=True
            )
        )

    def timestamps(self, indices: NDArray[np.intp]) -> tuple[datetime | None, ...]:
        """Return stored UTC instants in display order."""
        return tuple(
            None if instant == NO_INSTANT else EPOCH + instant * MICROSECOND
            for instant in self.instants[indices].tolist()
        )
