"""The current state of the points curation targets, read from channel rows."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

import numpy as np
from sqlalchemy import select, text, tuple_
from sqlalchemy.orm import Session

from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    DataSource,
    MeasurementChannel,
    MeasurementType,
)
from app.services.audit_snapshots import MeasurementSnapshot
from app.services.channel_fetch import fetch_stored_channels
from app.services.command_receipts import advisory_lock_key
from app.services.curation_errors import CurationConflictError
from app.services.curation_target_identity import SourceCell

_CORRECTION_LOCK = "curation-source-correction"


@dataclass(frozen=True)
class CurationPoint:
    """One stored point as the applied point overrides leave it.

    Attributes:
        cell: Source cell of the point.
        run_id: Run that owns the point's channel.
        measurement_type_id: Metric of the point's channel.
        measurement_type_version: Metric definition version of the channel's generation.
        unit: Symbol of the unit the channel's values are in, as the listing gives it.
        quality: Quality of the point.
        value: Value in the channel's canonical unit; None where the source reported no
            finite value.
    """

    cell: SourceCell
    run_id: UUID
    measurement_type_id: UUID
    measurement_type_version: int | None
    unit: str | None
    quality: str
    value: float | None

    def snapshot(self) -> MeasurementSnapshot:
        """Build the audit snapshot of the point."""
        return {
            "data_source_id": str(self.cell.data_source_id),
            "column_name": self.cell.column_name,
            "row_index": self.cell.row_index,
            "quality": self.quality,
            "value_numeric": self.value,
            "measurement_type_id": str(self.measurement_type_id),
            "measurement_type_version": self.measurement_type_version,
            "unit": self.unit,
        }


def channel_changed(
    seen: Mapping[str, object], measurement_type_id: UUID, unit: str | None
) -> bool:
    """Return whether a point on this metric and unit is on other ones than ``seen`` names.

    ``seen`` is the metric and unit a caller read for the point, or an action's snapshot of
    it. A snapshot recorded before snapshots held the unit names only the metric.
    """
    if seen.get("measurement_type_id") != str(measurement_type_id):
        return True
    return "unit" in seen and seen["unit"] != unit


def refuse_changed_channel(point: CurationPoint, seen: Mapping[str, object]) -> None:
    """Refuse a value write made against another metric or unit than the point's.

    Raises:
        CurationConflictError: ``point_channel_changed``, with the point's current metric
            and unit.
    """
    if channel_changed(seen, point.measurement_type_id, point.unit):
        raise CurationConflictError(
            "The point's metric or unit changed after it was read",
            "point_channel_changed",
            message=(
                "The metric or unit of this measurement changed after it was loaded. "
                "Review the measurement again before editing its value."
            ),
            measurement_type_id=str(point.measurement_type_id),
            unit=point.unit,
        )


def read_points(
    db: Session, workspace_id: UUID, cells: Sequence[SourceCell]
) -> dict[SourceCell, CurationPoint]:
    """Return the stored point of every cell that has one in the workspace."""
    columns = {(cell.data_source_id, cell.column_name) for cell in cells}
    if not columns:
        return {}
    held = db.execute(
        select(MeasurementChannel.run_id, MeasurementType.code)
        .join(MeasurementType, MeasurementType.id == MeasurementChannel.measurement_type_id)
        .where(
            MeasurementChannel.workspace_id == workspace_id,
            tuple_(MeasurementChannel.data_source_id, MeasurementChannel.column_name).in_(
                sorted(columns)
            ),
        )
        .distinct()
    ).all()
    if not held:
        return {}
    wanted: dict[tuple[UUID, str], list[int]] = {}
    for cell in cells:
        wanted.setdefault((cell.data_source_id, cell.column_name), []).append(cell.row_index)
    points: dict[SourceCell, CurationPoint] = {}
    for stored in fetch_stored_channels(
        db,
        workspace_id,
        run_ids=sorted({run_id for run_id, _ in held}),
        metric_codes=sorted({code for _, code in held}),
        include_source_value=False,
    ):
        channel = stored.channel
        rows = wanted.get((channel.data_source_id, channel.column_name))
        if rows is None:
            continue
        for position in np.flatnonzero(np.isin(stored.row_index, rows)):
            cell = SourceCell(
                channel.data_source_id, channel.column_name, int(stored.row_index[position])
            )
            points[cell] = CurationPoint(
                cell=cell,
                run_id=channel.run_id,
                measurement_type_id=channel.measurement_type_id,
                measurement_type_version=channel.measurement_type_version,
                unit=stored.unit,
                quality=CHANNEL_QUALITY_CODES[stored.quality[position]],
                value=None if stored.unavailable[position] else float(stored.value[position]),
            )
    return points


def lock_cell_sources(db: Session, workspace_id: UUID, cells: Sequence[SourceCell]) -> None:
    """Hold the cells' data sources against reprocesses and other corrections until commit."""
    source_ids = db.scalars(
        select(DataSource.id)
        .where(
            DataSource.id.in_({cell.data_source_id for cell in cells}),
            DataSource.workspace_id == workspace_id,
        )
        .order_by(DataSource.id)
        .with_for_update(read=True, of=DataSource)
    ).all()
    # Corrections wait for each other on an advisory lock, not a stronger row lock: the
    # measurements lineage trigger takes the source FOR SHARE, so a reprocess writing its
    # generation would wait for every correction, and each correction for the whole reprocess.
    for source_id in source_ids:
        db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": advisory_lock_key(_CORRECTION_LOCK, source_id)},
        )
