"""The current points a curation reversal restores, and the snapshot each one returns to."""

from __future__ import annotations

from typing import cast

from sqlalchemy.orm import Session

from app.models.domain import CurationAction, ReplayOutcome
from app.services.audit_snapshots import MeasurementSnapshot
from app.services.curation.points import (
    CurationPoint,
    channel_changed,
    lock_cell_sources,
    read_points,
    refuse_changed_channel,
)
from app.services.curation_errors import CurationNotFoundError, CurationValidationError
from app.services.curation_replay_outcomes import replay_outcomes
from app.services.curation_target_identity import identity_cell


def reversal_targets(
    db: Session,
    action: CurationAction,
    *,
    restores_measurements: bool,
    restores_value: bool,
) -> tuple[list[CurationPoint], list[MeasurementSnapshot]]:
    """Pair each point a reversal restores with its before-state.

    An orphan restores only the targets that still hold a point, and a value only to a
    point still on the metric and unit its before-state names; any other action needs all
    of them.

    Raises:
        CurationValidationError: If the action records no before-state for its targets, or
            a stored target identity is rejected.
        CurationNotFoundError: If a target of an action that is not an orphan holds no
            point.
        CurationConflictError: ``point_channel_changed`` if a value is restored to a point
            of an action that is not an orphan, and the point is now on another metric or
            unit.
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
    orphan = any(
        outcome.outcome is ReplayOutcome.ORPHANED
        for outcome in replay_outcomes(
            db, workspace_id=action.workspace_id, action_ids=[action.id]
        ).get(action.id, [])
    )
    if not orphan and len(points) != len(set(cells)):
        raise CurationNotFoundError("Measurement", "stable correction targets")
    present: list[tuple[CurationPoint, MeasurementSnapshot]] = []
    for cell, snapshot in zip(cells, snapshots, strict=True):
        point = points.get(cell)
        if point is None:
            continue
        if restores_value:
            if orphan and channel_changed(snapshot, point.measurement_type_id, point.unit):
                continue
            refuse_changed_channel(point, snapshot)
        present.append((point, snapshot))
    return [point for point, _ in present], [snapshot for _, snapshot in present]
