"""Point overrides: what a curation action set on each source cell it targets."""

from __future__ import annotations

import math
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import CurationAction, MeasurementPointOverride
from app.services.audit_snapshots import MeasurementSnapshot

_SETS_QUALITY = frozenset({"mark_invalid", "mark_suspect", "restore_quality"})
_SETS_VALUE = frozenset({"edit_value"})


def sets_quality(action_type: str | None) -> bool:
    """Return whether an action of this type sets the quality of its points."""
    return action_type in _SETS_QUALITY


def sets_value(action_type: str | None) -> bool:
    """Return whether an action of this type sets the value of its points."""
    return action_type in _SETS_VALUE


def applied_action_type(db: Session, action: CurationAction) -> str | None:
    """Return the type whose fields the action sets: a reversal's is its reversed action's."""
    if action.action_type != "reverse_action":
        return action.action_type
    return db.scalar(
        select(CurationAction.action_type).where(CurationAction.id == action.reversed_action_id)
    )


def write_point_overrides(
    db: Session,
    *,
    action: CurationAction,
    snapshots: Sequence[MeasurementSnapshot],
) -> None:
    """Insert the action's override of every target point.

    A reversal overrides the fields the action it reversed set, and no other.

    Args:
        db: Session of the transaction that applies or replays the action.
        action: Flushed action that holds none of these rows yet.
        snapshots: After-state of each target point, which names its source cell.
    """
    action_type = applied_action_type(db, action)
    quality_set = sets_quality(action_type)
    value_set = sets_value(action_type)
    if not (quality_set or value_set):
        return
    for snapshot in snapshots:
        quality = snapshot.get("quality") if quality_set else None
        value = _finite(snapshot.get("value_numeric")) if value_set else None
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
