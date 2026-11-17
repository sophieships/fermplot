"""The current points a curation reversal restores, and the snapshot each one returns to."""

from __future__ import annotations

from typing import cast

from sqlalchemy.orm import Session

from app.models.domain import CurationAction
from app.services.audit_snapshots import MeasurementSnapshot
from app.services.curation.points import CurationPoint, lock_cell_sources, read_points
from app.services.curation_errors import CurationNotFoundError, CurationValidationError
from app.services.curation_replay_outcomes import latest_replay_outcomes
from app.services.curation_target_identity import identity_cell


def reversal_targets(
    db: Session,
    action: CurationAction,
    *,
    restores_measurements: bool,
) -> tuple[list[CurationPoint], list[MeasurementSnapshot]]:
    """Pair each point a reversal restores with its before-state.

    An orphan restores only the targets that still hold a point; any other action needs
    all of them.

    Raises:
        CurationValidationError: If the action records no before-state for its targets, or
            a stored target identity is rejected.
        CurationNotFoundError: If a target of an action that is not an orphan holds no
            point.
    """
    if not restores_measurements:
        return [], []
    snapshots = cast(
        list[MeasurementSnapshot],
        (action.before_state or {}).get("measurements", []),
    )
    identities = action.target_identity or []
    if not snapshots or len(identities) != len(snapshots):
        raise CurationValidationError(
            f"CurationAction {action.id} has no reversible measurement state"
        )
    cells = [identity_cell(identity) for identity in identities]
    lock_cell_sources(db, action.workspace_id, cells)
    points = read_points(db, action.workspace_id, cells)
    outcomes = latest_replay_outcomes(
        db, workspace_id=action.workspace_id, action_ids=[action.id]
    )
    if outcomes.get(action.id) != "orphaned" and len(points) != len(set(cells)):
        raise CurationNotFoundError("Measurement", "stable correction targets")
    present = [
        (points[cell], snapshot)
        for cell, snapshot in zip(cells, snapshots, strict=True)
        if cell in points
    ]
    return [point for point, _ in present], [snapshot for _, snapshot in present]
