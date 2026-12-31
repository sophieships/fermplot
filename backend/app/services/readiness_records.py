"""The scoped observations a unit-readiness inventory classifies."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import numpy as np
from numpy.typing import NDArray

from app.models.domain import Acquisition, AssayResult, DataSource, MetricMapping, UploadedFile
from app.services.channel_fetch import StoredChannel


@dataclass(frozen=True, eq=False)
class ChannelLineage:
    """One stored channel with the lineage and the reviews its points share.

    Attributes:
        stored: The channel row and its points.
        chunks: Every row of the same channel in the same fetch, this one included.
        mapping: Column mapping the generation was normalized by.
        source: Source whose retained file holds the channel.
        uploaded: Retained file of the source.
        reasons: Unit-ineligibility reason of every point, None where admitted.
        reviews: The channel's unit reviews.
        review_of: Position in ``reviews`` of every point's review, -1 for none.
    """

    stored: StoredChannel
    chunks: list[StoredChannel]
    mapping: MetricMapping | None
    source: DataSource
    uploaded: UploadedFile | None
    reasons: NDArray
    reviews: tuple[dict[str, object], ...]
    review_of: NDArray[np.intp]


@dataclass(frozen=True, eq=False)
class ReadinessRecord:
    """One scoped observation with its retained lineage and current unit admission."""

    run_id: UUID
    run_revision: int
    mapping: MetricMapping | None
    source: DataSource | None
    uploaded: UploadedFile | None
    acquisition: Acquisition | None
    unit_reason: str | None


@dataclass(frozen=True, eq=False)
class PointRecord(ReadinessRecord):
    """A measurement: the point at ``position`` of a stored channel."""

    lineage: ChannelLineage
    position: int

    @property
    def metric_id(self) -> UUID:
        """Return the metric the channel is stored under."""
        metric_id = self.lineage.stored.channel.measurement_type_id
        assert metric_id is not None
        return metric_id

    @property
    def unit_id(self) -> UUID | None:
        """Return the channel's stored unit."""
        return self.lineage.stored.channel.unit_id


@dataclass(frozen=True, eq=False)
class AssayRecord(ReadinessRecord):
    """An assay result."""

    assay: AssayResult

    @property
    def metric_id(self) -> UUID:
        """Return the metric the result is stored under."""
        return self.assay.measurement_type_id

    @property
    def unit_id(self) -> UUID | None:
        """Return the unit the source reported."""
        return self.assay.unit_id
