"""The after-state a replayed curation action sets on the rows of a replacement generation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

from sqlalchemy import null

from app.models.domain import CurationAction, Measurement
from app.services.audit_snapshots import MeasurementSnapshot

QUALITY_ACTIONS = frozenset({"mark_invalid", "mark_suspect", "restore_quality"})


def after_snapshots(
    action: CurationAction,
    target_indexes: Sequence[int],
) -> list[MeasurementSnapshot] | None:
    """Return the action's after-state of each indexed target, or None where one is missing."""
    snapshots = (action.after_state or {}).get("measurements")
    affected_ids = action.affected_measurement_ids or []
    identities = action.target_identity or []
    if not isinstance(snapshots, list) or len(affected_ids) != len(identities):
        return None
    snapshots_by_id = {
        snapshot.get("id"): snapshot
        for snapshot in snapshots
        if isinstance(snapshot, Mapping) and isinstance(snapshot.get("id"), str)
    }
    ordered_snapshots = [snapshots_by_id.get(str(affected_ids[index])) for index in target_indexes]
    if any(snapshot is None for snapshot in ordered_snapshots):
        return None
    return cast(list[MeasurementSnapshot], ordered_snapshots)


def apply_after_snapshots(
    action: CurationAction,
    measurements: Sequence[Measurement],
    snapshots: Sequence[MeasurementSnapshot],
) -> bool:
    """Set on each row the fields the action's type sets; False when a snapshot cannot apply."""
    for measurement, snapshot in zip(measurements, snapshots, strict=True):
        if action.action_type in QUALITY_ACTIONS:
            quality = snapshot.get("quality")
            if not isinstance(quality, str):
                return False
            measurement.quality = quality
        elif action.action_type == "edit_value":
            measurement.value_numeric = snapshot.get("value_numeric")
            measurement.value_text = snapshot.get("value_text")
            value_json = snapshot.get("value_json")
            measurement.value_json = value_json if value_json is not None else null()
        elif action.action_type == "reverse_action":
            quality = snapshot.get("quality")
            if not isinstance(quality, str):
                return False
            measurement.quality = quality
            measurement.value_numeric = snapshot.get("value_numeric")
            measurement.value_text = snapshot.get("value_text")
            value_json = snapshot.get("value_json")
            measurement.value_json = value_json if value_json is not None else null()
            measurement.measurement_metadata = snapshot.get("measurement_metadata")
        else:
            return False
    return True
