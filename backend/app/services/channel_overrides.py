"""Read point corrections and apply them in action order to stored channel arrays."""

from typing import NamedTuple
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import CHANNEL_QUALITY_CODES, CurationAction, MeasurementPointOverride


class _PointOverride(NamedTuple):
    row_index: int
    quality: str | None
    value: float | None
    action_id: UUID


def read_overrides(
    db: Session, workspace_id: UUID, columns: set[tuple[UUID, str]]
) -> dict[tuple[UUID, str], list[_PointOverride]]:
    by_column: dict[tuple[UUID, str], list[_PointOverride]] = {}
    if not columns:
        return by_column
    for source_id, column_name, row_index, quality, value, action_id in db.execute(
        select(
            MeasurementPointOverride.data_source_id,
            MeasurementPointOverride.column_name,
            MeasurementPointOverride.row_index,
            MeasurementPointOverride.quality,
            MeasurementPointOverride.value,
            MeasurementPointOverride.curation_action_id,
        )
        .join(CurationAction, CurationAction.id == MeasurementPointOverride.curation_action_id)
        .where(
            MeasurementPointOverride.workspace_id == workspace_id,
            MeasurementPointOverride.data_source_id.in_(sorted({source for source, _ in columns})),
            MeasurementPointOverride.column_name.in_(sorted({name for _, name in columns})),
            CurationAction.status == "applied",
        )
        .order_by(CurationAction.created_at, CurationAction.id)
    ):
        if (source_id, column_name) in columns:
            by_column.setdefault((source_id, column_name), []).append(
                _PointOverride(row_index, quality, value, action_id)
            )
    return by_column


def apply_overrides(
    overrides: list[_PointOverride],
    row_index: NDArray[np.int64],
    quality: NDArray[np.int16],
    values: NDArray[np.float64],
) -> None:
    """Lay the overrides over one chunk in action order, so the latest one wins a field."""
    if not overrides or not row_index.size:
        return
    order = np.argsort(row_index, kind="stable")
    ordered_rows = row_index[order]
    rows = np.fromiter(
        (entry.row_index for entry in overrides), dtype=np.int64, count=len(overrides)
    )
    slots = np.minimum(np.searchsorted(ordered_rows, rows), ordered_rows.size - 1)
    held = ordered_rows[slots] == rows
    for entry, slot in zip(
        (override for override, here in zip(overrides, held, strict=True) if here),
        slots[held],
        strict=True,
    ):
        position = order[slot]
        if entry.quality is not None:
            quality[position] = CHANNEL_QUALITY_CODES.index(entry.quality)
        if entry.value is not None:
            values[position] = entry.value
