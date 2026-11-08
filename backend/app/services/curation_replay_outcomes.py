"""Each curation action's outcome on the latest reprocess that replayed it."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.domain import AuditLog, TargetType
from app.schemas.curation import CurationReplayOutcome

REPLAY_OUTCOMES: dict[str, CurationReplayOutcome] = {
    "curation_replayed": "replayed",
    "curation_orphaned": "orphaned",
}


def latest_replay_outcomes(
    db: Session,
    *,
    workspace_id: UUID,
    action_ids: Sequence[UUID],
) -> dict[UUID, CurationReplayOutcome]:
    """Return each action's outcome on the latest reprocess that replayed or orphaned it."""
    if not action_ids:
        return {}
    event = AuditLog.after_json["event"].astext
    rows = (
        db.query(AuditLog.target_id, event)
        .filter(
            AuditLog.workspace_id == workspace_id,
            AuditLog.target_type == TargetType.CURATION_ACTION.value,
            AuditLog.target_id.in_([str(action_id) for action_id in action_ids]),
            event.in_(REPLAY_OUTCOMES),
        )
        .distinct(AuditLog.target_id)
        .order_by(AuditLog.target_id, AuditLog.id.desc())
        .all()
    )
    return {UUID(target_id): REPLAY_OUTCOMES[name] for target_id, name in rows}
