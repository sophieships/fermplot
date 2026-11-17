"""Point overrides: what a curation action set on each source cell it targets."""

from __future__ import annotations

import math
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.domain import CurationAction, MeasurementPointOverride
from app.services.audit_snapshots import MeasurementSnapshot

_SETS_QUALITY = frozenset({"mark_invalid", "mark_suspect", "restore_quality", "reverse_action"})
_SETS_VALUE = frozenset({"edit_value", "reverse_action"})


def write_point_overrides(
    db: Session,
    *,
    action: CurationAction,
    snapshots: Sequence[MeasurementSnapshot],
) -> None:
    """Insert the action's override of every target point.

    Args:
        db: Session of the transaction that applies or replays the action.
        action: Flushed action that holds none of these rows yet.
        snapshots: After-state of each target point, which names its source cell.
    """
    sets_quality = action.action_type in _SETS_QUALITY
    sets_value = action.action_type in _SETS_VALUE
    if not (sets_quality or sets_value):
        return
    for snapshot in snapshots:
        quality = snapshot.get("quality") if sets_quality else None
        value = _finite(snapshot.get("value_numeric")) if sets_value else None
        if quality is None and value is None:
            continue
        db.add(
            MeasurementPointOverride(
                curation_action_id=action.id,
                workspace_id=action.workspace_id,
                data_source_id=UUID(snapshot["data_source_id"]),
                column_name=snapshot["column_name"],
                row_index=snapshot["row_index"],
                quality=quality,
                value=value,
            )
        )


def clear_source_overrides(db: Session, *, action: CurationAction, data_source_id: UUID) -> None:
    """Delete the overrides the action holds on one data source's cells."""
    db.query(MeasurementPointOverride).filter(
        MeasurementPointOverride.curation_action_id == action.id,
        MeasurementPointOverride.data_source_id == data_source_id,
    ).delete(synchronize_session="fetch")


def _finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None
