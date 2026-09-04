"""Shared CurationAction persistence helpers."""

from __future__ import annotations

from collections.abc import Mapping
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.domain import AuditAction, CurationAction, Measurement, TargetType
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import (
    CurationAfterState,
    CurationBeforeState,
    JsonValue,
)
from app.services.curation.target_identity import TargetIdentity


def record_curation_action(
    db: Session,
    *,
    action_type: str,
    status: str = "applied",
    ctx: AuditContext,
    reason: str | None,
    note: str | None,
    measurements: list[Measurement],
    target_identity: list[TargetIdentity] | None = None,
    before_state: CurationBeforeState,
    after_state: CurationAfterState,
    selection_query: Mapping[str, JsonValue] | None = None,
    reversed_action_id: UUID | None = None,
    audit_metadata_extra: Mapping[str, JsonValue] | None = None,
    workspace_id: UUID | None = None,
    log_event_fn=log_event,
) -> CurationAction:
    """Persist and audit one curation action."""
    affected_ids = [str(measurement.id) for measurement in measurements]
    run_ids = sorted(
        {str(measurement.run_id) for measurement in measurements if measurement.run_id is not None}
    )
    file_ids = sorted(
        {
            str(measurement.file_id)
            for measurement in measurements
            if measurement.file_id is not None
        }
    )
    audit_target_metadata: dict[str, JsonValue] = {
        "measurement_count": len(affected_ids),
        "measurement_ids": affected_ids,
        "action_type": action_type,
        "run_ids": run_ids,
        "file_ids": file_ids,
    }
    if audit_metadata_extra:
        audit_target_metadata.update(dict(audit_metadata_extra))
    action = CurationAction(
        workspace_id=workspace_id,
        action_type=action_type,
        status=status,
        actor=ctx.actor_name,
        reason=reason,
        note=note,
        affected_measurement_ids=affected_ids,
        target_identity=target_identity,
        selection_query=dict(selection_query) if selection_query is not None else None,
        before_state=dict(before_state),
        after_state=dict(after_state),
        audit_target_metadata=audit_target_metadata,
        reversed_action_id=reversed_action_id,
    )
    db.add(action)
    db.flush()
    audit_written = log_event_fn(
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
    if not audit_written:
        raise RuntimeError("Curation action audit log write failed")
    return action
