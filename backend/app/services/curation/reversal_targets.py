"""The points affected by retiring a curation action."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.domain import CurationAction, ReplayOutcome
from app.services.curation.points import CurationPoint, lock_cell_sources, read_points
from app.services.curation_errors import CurationNotFoundError, CurationValidationError
from app.services.curation_replay_outcomes import replay_outcomes
from app.services.curation_target_identity import identity_cell


def reversal_targets(
    db: Session,
    action: CurationAction,
    *,
    affects_measurements: bool,
) -> list[CurationPoint]:
    """Read the action's points before retirement, with their sources held until commit.

    Raises:
        CurationValidationError: If a point action has no targets or a stored target
            identity is rejected.
        CurationNotFoundError: If a target on a source that did not orphan the action holds
            no point.
    """
    if not affects_measurements:
        return []
    identities = action.target_identity or []
    if not identities:
        raise CurationValidationError(f"CurationAction {action.id} has no measurement targets")
    cells = [identity_cell(identity) for identity in identities]
    lock_cell_sources(db, action.workspace_id, cells)
    orphaned_on = {
        outcome.data_source_id
        for outcome in replay_outcomes(
            db, workspace_id=action.workspace_id, action_ids=[action.id]
        ).get(action.id, [])
        if outcome.outcome is ReplayOutcome.ORPHANED
    }
    targets = [cell for cell in cells if cell.data_source_id not in orphaned_on]
    points = read_points(db, action.workspace_id, targets)
    if len(points) != len(set(targets)):
        raise CurationNotFoundError("Measurement", "stable correction targets")
    return [points[cell] for cell in targets]
