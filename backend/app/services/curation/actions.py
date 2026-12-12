"""Shared CurationAction persistence helpers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.clock import clock_time
from app.models.domain import AuditAction, CurationAction, TargetType
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import (
    CurationAfterState,
    CurationBeforeState,
    JsonValue,
)
from app.services.curation.points import CurationPoint
from app.services.curation_errors import CurationConflictError
from app.services.curation_target_identity import TargetIdentity, cell_target_identities


def require_latest_remap(db: Session, action: CurationAction) -> None:
    """Refuse reversal if a later applied remap owns the same source column."""
    candidates = db.query(CurationAction).filter(
        CurationAction.workspace_id == action.workspace_id,
        CurationAction.action_type == "remap_metric",
        CurationAction.status == "applied",
        CurationAction.target_identity == action.target_identity,
        CurationAction.created_at >= action.created_at,
    )
    action_order = (action.created_at, action.id)
    if any((candidate.created_at, candidate.id) > action_order for candidate in candidates.all()):
        raise CurationConflictError(
            "Reverse the newer remap on this column before reversing this action.",
            "curation_remap_superseded",
        )


def record_curation_action(
    db: Session,
    *,
    action_type: str,
    status: str = "applied",
    ctx: AuditContext,
    reason: str | None,
    note: str | None,
    points: Sequence[CurationPoint] = (),
    target_identity: list[TargetIdentity] | None = None,
    before_state: CurationBeforeState,
    after_state: CurationAfterState,
    selection_query: Mapping[str, JsonValue] | None = None,
    reversed_action_id: UUID | None = None,
    audit_metadata_extra: Mapping[str, JsonValue] | None = None,
    workspace_id: UUID | None = None,
) -> CurationAction:
    """Persist and audit one curation action.

    The action's target identity is the source cell of each point, unless one is given.
    """
    audit_target_metadata: dict[str, JsonValue] = {
        "measurement_count": len(points),
        "action_type": action_type,
        "run_ids": sorted({str(point.run_id) for point in points}),
    }
    if audit_metadata_extra is not None and audit_metadata_extra:
        audit_target_metadata.update(dict(audit_metadata_extra))
    action = CurationAction(
        workspace_id=workspace_id,
        action_type=action_type,
        status=status,
        actor=ctx.actor_name,
        reason=reason,
        note=note,
        target_identity=target_identity
        or cell_target_identities([point.cell for point in points])
        or None,
        selection_query=dict(selection_query) if selection_query is not None else None,
        before_state=dict(before_state),
        after_state=dict(after_state),
        audit_target_metadata=audit_target_metadata,
        reversed_action_id=reversed_action_id,
        # The column default is the transaction's start, which predates a wait for the
        # sources; readers order overrides by this stamp, so it is the apply instant.
        created_at=clock_time(),
    )
    db.add(action)
    db.flush()
    stage_required_audit(
        db,
        ctx=ctx,
        action=AuditAction.CREATE,
        target_type=TargetType.CURATION_ACTION,
        target_id=str(action.id),
        before=dict(before_state),
        after={
            **after_state,
            "curation_action": {
                "id": str(action.id),
                "action_type": action.action_type,
                "status": action.status,
                "reason": action.reason,
                "note": action.note,
                "target_identity": action.target_identity,
                "reversed_action_id": (
                    str(action.reversed_action_id)
                    if action.reversed_action_id is not None
                    else None
                ),
            },
        },
        workspace_id=workspace_id,
    )
    return action
