"""The current points a curation reversal restores, and the snapshot each one returns to."""

from __future__ import annotations

from typing import cast

from sqlalchemy.orm import Session

from app.models.domain import CurationAction, ReplayOutcome
from app.services.audit_snapshots import MeasurementSnapshot
from app.services.curation.points import (
    CurationPoint,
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

    A target on a data source whose latest reprocess orphaned the action restores nothing,
    since the orphan holds no override there. Every other target must hold a point, and a
    value is restored only to a point still on the metric and unit its before-state names.

    Raises:
        CurationValidationError: If the action records no before-state for its targets, or
            a stored target identity is rejected.
        CurationNotFoundError: If a target on a source that did not orphan the action holds
            no point.
        CurationConflictError: ``point_channel_changed`` if a value is restored to a point
            now on another metric or unit.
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
    orphaned_on = {
        outcome.data_source_id
        for outcome in replay_outcomes(
            db, workspace_id=action.workspace_id, action_ids=[action.id]
        ).get(action.id, [])
        if outcome.outcome is ReplayOutcome.ORPHANED
    }
    targets = [
        (cell, snapshot)
        for cell, snapshot in zip(cells, snapshots, strict=True)
        if cell.data_source_id not in orphaned_on
    ]
    points = read_points(db, action.workspace_id, [cell for cell, _ in targets])
    if len(points) != len({cell for cell, _ in targets}):
        raise CurationNotFoundError("Measurement", "stable correction targets")
    if restores_value:
        for cell, snapshot in targets:
            refuse_changed_channel(points[cell], snapshot)
    return [points[cell] for cell, _ in targets], [snapshot for _, snapshot in targets]
