"""Audit recording for completed export downloads."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from app.models.domain import AuditAction, TargetType
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.command_transactions import execute_bounded_command


def record_export_audit(
    bind: Engine | Connection,
    *,
    request: object,
    actor: object,
    target_type: TargetType,
    target_id: str,
    workspace_id: UUID | None,
    parameters: Mapping[str, Any],
) -> int:
    """Commit one strict export audit row in a bounded transaction and return its ID."""
    ctx = AuditContext.from_request(request, actor)
    payload: dict[str, Any] = dict(parameters)
    delegated = getattr(actor, "delegated", None)
    if delegated is not None:
        payload["delegated_credential_id"] = str(delegated.credential_id)
        payload["delegated_fingerprint"] = delegated.fingerprint
        payload["credential_type"] = getattr(actor, "credential_type", None) or "delegated"
    with Session(bind.engine) as audit_db:
        return execute_bounded_command(
            audit_db,
            lambda _deadline: stage_required_audit(
                audit_db,
                ctx=ctx,
                action=AuditAction.EXPORT,
                target_type=target_type,
                target_id=target_id,
                after=payload,
                workspace_id=workspace_id,
            ),
        )
