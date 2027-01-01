"""Retained observations of a run's measured metric, read from its channel rows."""

from __future__ import annotations

import math
from collections.abc import Iterator, Set
from datetime import datetime
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import BigInteger, Select, cast, func, select
from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT, canonical_bytes
from app.models.domain import CHANNEL_QUALITY_CODES, MeasurementChannel, MeasurementType
from app.schemas.catalogue_readiness import PilotMetricApproval
from app.schemas.retained_inputs import ResolverReason, RetainedObservation
from app.schemas.retained_numbers import RetainedNumber
from app.services.acquisitions import source_cell_origin
from app.services.balance_clock import balance_hours
from app.services.channel_cells import NO_CELLS, point_reviews, read_channel_cells
from app.services.channel_fetch import (
    EPOCH,
    MICROSECOND,
    NO_INSTANT,
    StoredChannel,
)
from app.services.import_windows import ImportWindows
from app.services.reported_values import reported_values
from app.services.retained_reservation import text_bytes
from app.services.retained_snapshot import MAX_RECORD_BYTES, ORIGIN_ADAPTER, RecordContext
from app.services.retained_storage import RetainedStorageError

_BATCH = 65_536


class ChannelInputs:
    """The stored points of one run's metric, as the observations a scalar is prepared from.

    A point is one source cell of one ingestion generation: its record carries the
    generation, and its origin the data source, column and row index.
    """

    def __init__(
        self,
        db: Session,
        workspace_id: UUID,
        run_id: UUID,
        metric: MeasurementType,
        unit_fingerprints: dict[str, str],
    ) -> None:
        self._db = db
        self._workspace_id = workspace_id
        self._run_id = run_id
        self._metric_code = metric.code
        self._fingerprints = unit_fingerprints
        self._scope = (
            MeasurementChannel.workspace_id == workspace_id,
            MeasurementChannel.run_id == run_id,
            MeasurementChannel.measurement_type_id == metric.id,
        )
        self._cells = NO_CELLS
        self._prepared: list[_Prepared] = []
        self._exclusions: list[ResolverReason | None] = []

    def source_ids(self, limit: int) -> list[UUID]:
        """Return the data sources the points come from, in order, at most ``limit``."""
        return list(
            self._db.scalars(
                select(MeasurementChannel.data_source_id)
                .where(*self._scope)
                .distinct()
                .order_by(MeasurementChannel.data_source_id)
                .limit(limit)
            )
        )

    def acquisition_ids(self) -> Select[UUID]:
        """Select the acquisitions the points belong to."""
        return select(MeasurementChannel.acquisition_id).where(*self._scope).distinct()

    def mapping_ids(self) -> Select[UUID | None]:
        """Select the metric mappings the points were normalized by."""
        return select(MeasurementChannel.metric_mapping_id).where(
            *self._scope, MeasurementChannel.metric_mapping_id.is_not(None)
        )

    def exceeds(self, limit: int) -> bool:
        """Whether there are more than ``limit`` points, counted before any is read."""
        total = self._db.execute(
            select(func.coalesce(func.sum(MeasurementChannel.point_count), 0)).where(*self._scope)
        ).scalar_one()
        return total > limit

    def retained_size(self) -> tuple[int, int]:
        """Return the point count and the database bytes of what varies between their records."""
        channel = MeasurementChannel
        varying = (
            text_bytes(channel.column_name)
            + text_bytes(channel.unit_resolution)
            + text_bytes(channel.unit_evidence)
            + text_bytes(channel.unit_review)
        )
        points, size = self._db.execute(
            select(
                func.coalesce(func.sum(channel.point_count), 0),
                func.coalesce(func.sum(cast(channel.point_count, BigInteger) * varying), 0),
            ).where(*self._scope)
        ).one()
        return int(points), int(size)

    def exclude(
        self,
        approval: PilotMetricApproval,
        unavailable: set[UUID],
        log_incompatible: tuple[UUID, ...] = (),
    ) -> None:
        """Read the points and choose each one's primary resolver exclusion.

        Raises:
            RetainedStorageError: A channel row predates the writer of its mapping or of
                its reported values, so its points cannot be retained as ingestion read them.
        """
        self._cells = read_channel_cells(
            self._db,
            self._workspace_id,
            run_id=self._run_id,
            metric_code=self._metric_code,
            unit_fingerprints=self._fingerprints,
        )
        self._prepared = [_Prepared(stored) for stored in self._cells.channels]
        self._exclusions = []
        for stored in self._cells.channels:
            channel = stored.channel
            source = channel.source_unit_id
            if channel.unit_id != approval.canonical_unit_id or not approval.admits_source(source):
                exclusion = "source_unit_not_approved"
            elif source is not None and source in log_incompatible:
                exclusion = "log_unit_incompatible"
            elif not channel.column_name:
                exclusion = "observation_origin_unresolved"
            elif channel.data_source_id in unavailable:
                exclusion = "retained_source_unavailable"
            else:
                exclusion = None
            self._exclusions.append(exclusion)

    def eligible_acquisitions(self) -> tuple[int, UUID | None]:
        """Count the acquisitions holding an admitted point, and name the only one."""
        acquisitions = self.eligible_ids()
        return len(acquisitions), next(iter(acquisitions)) if len(acquisitions) == 1 else None

    def _admitted(self) -> NDArray[np.bool_]:
        excluded = np.array([item is not None for item in self._exclusions], dtype=np.bool_)
        return (self._cells.reasons == None) & ~excluded[self._cells.channel]  # noqa: E711 - elementwise comparison of an object array

    def eligible_ids(self) -> set[UUID]:
        """Name acquisitions with at least one resolver-eligible observation."""
        return {
            self._cells.channels[index].channel.acquisition_id
            for index in np.unique(self._cells.channel[self._admitted()]).tolist()
        }

    def eligible_spans(
        self, origin: datetime | None, absolute: Set[UUID]
    ) -> dict[UUID, tuple[float, float]]:
        """Find the timed coverage of each eligible acquisition before choosing one."""
        cells = self._cells
        admitted = self._admitted()
        spans: dict[UUID, tuple[float, float]] = {}
        for index in np.unique(cells.channel[admitted]).tolist():
            stored = cells.channels[index]
            identity = stored.channel.acquisition_id
            positions = cells.position[admitted & (cells.channel == index)]
            times = stored.time_hours[positions]
            bounds: list[float] = []
            if identity in absolute and origin is not None:
                instants = stored.instants[positions]
                timed = instants != NO_INSTANT
                times = times[~timed]
                if timed.any():
                    for instant in (instants[timed].min(), instants[timed].max()):
                        time = balance_hours(None, EPOCH + int(instant) * MICROSECOND, origin)
                        assert time is not None
                        bounds.append(time)
            finite = times[np.isfinite(times)]
            if finite.size:
                for bound in (finite.min(), finite.max()):
                    time = balance_hours(float(bound))
                    assert time is not None
                    bounds.append(time)
            if bounds:
                low, high = spans.get(identity, (math.inf, -math.inf))
                spans[identity] = min(low, *bounds), max(high, *bounds)
        return spans

    def apply_clock_gaps(self, start: float | None, end: float | None) -> None:
        """Choose the acquisition first, so phase and event times are on its clock."""
        gaps = ImportWindows(self._db, self._workspace_id)
        blocked = {
            row.channel.acquisition_id
            for row in self._cells.channels
            if row.import_gap
            and gaps.overlaps(
                self._run_id,
                row.channel.ingestion_job_id,
                row.channel.column_name,
                self._metric_code,
                start,
                end,
            )
        }
        for index, row in enumerate(self._cells.channels):
            if row.channel.acquisition_id in blocked:
                self._exclusions[index] = "import_gap"

    def records(self, context: RecordContext) -> Iterator[RetainedObservation]:
        """Yield every point's complete record in source-cell order."""
        cells = self._cells
        for start in range(0, cells.channel.size, _BATCH):
            batch = slice(start, start + _BATCH)
            for index, position, reason in zip(
                cells.channel[batch].tolist(),
                cells.position[batch].tolist(),
                cells.reasons[batch].tolist(),
                strict=True,
            ):
                context.checkpoint()
                yield self._prepared[index].record(
                    context, position, reason or self._exclusions[index]
                )


class _Prepared:
    """What every point of one channel row shares, worked out once."""

    def __init__(self, stored: StoredChannel) -> None:
        channel = stored.channel
        reported = reported_values(stored)
        if reported is None or (
            channel.metric_mapping_id is None and (channel.unit_evidence or {}).get("mapping_id")
        ):
            raise RetainedStorageError("retained_channel_predates_writer")
        self.stored = stored
        self.reported = reported
        self.reviews, self.held = point_reviews(stored)
        self.sizes = [
            len(
                canonical_bytes(
                    {
                        "column_name": channel.column_name,
                        "evidence": channel.unit_evidence,
                        "review": review,
                    },
                    ASCII_COMPACT,
                )
            )
            for review in (None, *self.reviews)
        ]
        self.fields = {
            "acquisition_id": channel.acquisition_id,
            "nonnumeric_kind": None,
            "value_text": None,
            "assay_result_id": None,
            "sample_id": None,
            "assay_method": None,
            "metric_mapping_id": channel.metric_mapping_id,
            "ingestion_job_id": channel.ingestion_job_id,
            "data_source_id": channel.data_source_id,
            "metric_version": channel.measurement_type_version,
            "source_unit_id": channel.source_unit_id,
            "canonical_unit_id": channel.unit_id,
            "unit_resolution": channel.unit_resolution,
            "unit_evidence": channel.unit_evidence,
        }

    def record(
        self, context: RecordContext, position: int, exclusion: ResolverReason | None
    ) -> RetainedObservation:
        stored, channel = self.stored, self.stored.channel
        review = int(self.held[position])
        if self.sizes[review + 1] > MAX_RECORD_BYTES:
            raise RetainedStorageError("retained_record_limit")
        origin = (
            ORIGIN_ADAPTER.validate_python(
                source_cell_origin(
                    channel.data_source_id,
                    int(stored.row_index[position]),
                    channel.column_name,
                    stored.source_row,
                )
            )
            if channel.column_name
            else None
        )
        reported_value = float(self.reported[position])
        instant = int(stored.instants[position])
        return context.record(
            exclusion=exclusion,
            origin=origin,
            value=float(stored.value[position]),
            native=float(stored.time_hours[position]),
            timestamp=None if instant == NO_INSTANT else EPOCH + instant * MICROSECOND,
            censoring=None,
            reported_value=RetainedNumber.encode(
                None if math.isnan(reported_value) else reported_value
            ),
            normalized_value=RetainedNumber.encode(
                None if stored.unavailable[position] else float(stored.stored_value[position])
            ),
            quality=CHANNEL_QUALITY_CODES[int(stored.quality[position])],
            unit_review=None if review < 0 else self.reviews[review],
            **self.fields,
        )
