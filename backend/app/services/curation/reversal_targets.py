"""The current rows a curation reversal restores, and the snapshot each one returns to."""

from __future__ import annotations

from typing import cast

from sqlalchemy.orm import Session

from app.models.domain import CurationAction, Measurement
from app.services.audit_snapshots import MeasurementSnapshot
from app.services.curation_errors import CurationNotFoundError, CurationValidationError
from app.services.curation_replay import (
    resolve_current_measurement_targets,
    resolve_present_measurement_targets,
)
from app.services.curation_replay_outcomes import latest_replay_outcomes


def reversal_targets(
    db: Session,
    action: CurationAction,
    *,
    restores_measurements: bool,
) -> tuple[list[Measurement], list[MeasurementSnapshot]]:
    """Pair each row a reversal restores with its before-state.

    An orphan restores only the targets that still resolve; any other action needs all of
    them.

    Raises:
        CurationValidationError: If the action records no before-state for its targets.
        CurationNotFoundError: If a target of an action that is not an orphan does not
            resolve.
    """
    if not restores_measurements:
        return [], []
    snapshots = cast(
        list[MeasurementSnapshot],
        (action.before_state or {}).get("measurements", []),
    )
    identities = action.target_identity or []
    if not snapshots:
        raise CurationValidationError(
            f"CurationAction {action.id} has no reversible measurement state"
        )
    outcomes = latest_replay_outcomes(
        db, workspace_id=action.workspace_id, action_ids=[action.id]
    )
    if outcomes.get(action.id) == "orphaned":
        if len(identities) != len(snapshots):
            raise CurationValidationError(
                f"CurationAction {action.id} has no reversible measurement state"
            )
        present = resolve_present_measurement_targets(
            db,
            identities=identities,
            workspace_id=action.workspace_id,
        )
        return (
            [measurement for _, measurement in present],
            [snapshots[index] for index, _ in present],
        )
    measurements = resolve_current_measurement_targets(
        db,
        identities=identities,
        workspace_id=action.workspace_id,
    )
    if len(measurements) != len(snapshots):
        raise CurationNotFoundError("Measurement", "stable correction targets")
    return measurements, snapshots
