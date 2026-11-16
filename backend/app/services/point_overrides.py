"""Point overrides: what a curation action set on each source cell it targets."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, cast
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.domain import CurationAction, MeasurementPointOverride
from app.services.audit_snapshots import MeasurementSnapshot
from app.services.curation_target_identity import TargetIdentity

_SETS_QUALITY = frozenset({"mark_invalid", "mark_suspect", "restore_quality", "reverse_action"})
_SETS_VALUE = frozenset({"edit_value", "reverse_action"})


def write_point_overrides(
    db: Session,
    *,
    action: CurationAction,
    identities: Sequence[TargetIdentity],
    snapshots: Sequence[MeasurementSnapshot],
) -> None:
    """Insert the action's override of every target point that has a source cell.

    Args:
        db: Session of the transaction that applies or replays the action.
        action: Flushed action that holds none of these rows yet.
        identities: Current stable identity of each target point, whose primary identity
            is its source cell.
        snapshots: After-state of each target point, in the order of ``identities``.
    """
    sets_quality = action.action_type in _SETS_QUALITY
    sets_value = action.action_type in _SETS_VALUE
    if not (sets_quality or sets_value):
        return
    for identity, snapshot in zip(identities, snapshots, strict=True):
        cell = _source_cell(identity)
        quality = snapshot.get("quality") if sets_quality else None
        value = _finite(snapshot.get("value_numeric")) if sets_value else None
        if cell is None or (quality is None and value is None):
            continue
        data_source_id, column_name, row_index = cell
        db.add(
            MeasurementPointOverride(
                curation_action_id=action.id,
                workspace_id=action.workspace_id,
                data_source_id=data_source_id,
                column_name=column_name,
                row_index=row_index,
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


def _source_cell(identity: TargetIdentity) -> tuple[UUID, str, int] | None:
    primary = cast(Mapping[str, Any] | None, identity.get("primary"))
    if primary is None:
        return None
    return UUID(primary["data_source_id"]), primary["column_name"], primary["row_index"]


def _finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None
