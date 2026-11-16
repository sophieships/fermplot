"""Stored points of one run's metric in source-cell order, read from channel rows."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementChannel
from app.services.channel_fetch import StoredChannel, fetch_stored_channels
from app.services.channel_series import point_reasons


@dataclass(frozen=True, eq=False)
class ChannelCells:
    """Every stored point of one run's metric, in the order of their source cells.

    Points are ordered by row index, then column in the database's collation, then data
    source: the order PostgreSQL gives their source-cell origins as ``jsonb``.

    Attributes:
        channels: The channel rows the points come from.
        channel: Position in ``channels`` of every point's channel row.
        position: Place of every point in its channel row's arrays.
        reasons: Unit-ineligibility reason of every point, None where admitted.
    """

    channels: tuple[StoredChannel, ...]
    channel: NDArray[np.intp]
    position: NDArray[np.intp]
    reasons: NDArray


NO_CELLS = ChannelCells((), np.empty(0, np.intp), np.empty(0, np.intp), np.empty(0, object))


def read_channel_cells(
    db: Session,
    workspace_id: UUID,
    *,
    run_id: UUID,
    metric_code: str,
    unit_fingerprints: dict[str, str],
) -> ChannelCells:
    """Read every stored point of one run's metric, after point overrides.

    Args:
        db: Session of the snapshot to read.
        workspace_id: Workspace that owns the run.
        run_id: Run to read.
        metric_code: Code of the metric to read.
        unit_fingerprints: Current catalogue fingerprint of each metric's unit evidence.
    """
    channels = fetch_stored_channels(
        db, workspace_id, run_ids=[run_id], metric_codes=[metric_code]
    )
    if not channels:
        return NO_CELLS
    columns = db.scalars(
        select(MeasurementChannel.column_name)
        .where(MeasurementChannel.id.in_([stored.channel.id for stored in channels]))
        .distinct()
        .order_by(MeasurementChannel.column_name)
    ).all()
    sources = sorted({stored.channel.data_source_id for stored in channels})
    sizes = [stored.row_index.size for stored in channels]
    channel = np.repeat(np.arange(len(channels), dtype=np.intp), sizes)
    column_rank = np.array([columns.index(stored.channel.column_name) for stored in channels])
    source_rank = np.array([sources.index(stored.channel.data_source_id) for stored in channels])
    order = np.lexsort(
        (
            source_rank[channel],
            column_rank[channel],
            np.concatenate([stored.row_index for stored in channels]),
        )
    )
    reasons = np.concatenate([point_reasons(stored, unit_fingerprints) for stored in channels])
    return ChannelCells(
        channels=tuple(channels),
        channel=channel[order],
        position=np.concatenate([np.arange(size, dtype=np.intp) for size in sizes])[order],
        reasons=reasons[order],
    )


def reported_values(stored: StoredChannel) -> NDArray[np.float64] | None:
    """Return every point's value as the source reported it, NaN where it held no number.

    A channel whose source unit differs from its unit stores the reported values; any other
    reports the value ingestion stored. None means the unit differs and the row predates
    the writer of reported values (``docs/contracts/measurement-rw.md``).
    """
    channel = stored.channel
    if channel.unit_id is not None and channel.source_unit_id not in (None, channel.unit_id):
        return stored.source_value
    return np.where(stored.unavailable, np.nan, stored.stored_value)


def point_reviews(stored: StoredChannel) -> tuple[tuple[dict, ...], NDArray[np.intp]]:
    """Return a channel's unit reviews and the review of every point, -1 for none.

    A review is its group's document without the group's row ranges.
    """
    groups = (stored.channel.unit_review or {}).get("groups", [])
    held = np.full(stored.row_index.size, -1, dtype=np.intp)
    for place, group in enumerate(groups):
        for first, last in group["rows"]:
            held[(stored.row_index >= first) & (stored.row_index <= last)] = place
    reviews = tuple({key: item for key, item in group.items() if key != "rows"} for group in groups)
    return reviews, held
