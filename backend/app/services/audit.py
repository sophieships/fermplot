"""Audit log write helpers shared by mutating endpoints and services."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from contextlib import nullcontext
from typing import Any
from uuid import UUID

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.domain import AuditAction, AuditIdempotencyKey, AuditLog, TargetType
from app.services.audit_context import (
    AuditContext,
    is_audit_strict,
    resolve_audit_actor_name as resolve_audit_actor_name,
)

logger = logging.getLogger(__name__)

MAX_PAYLOAD_BYTES = 10 * 1024

AUDIT_EXPORT_FIELDS = (
    "id",
    "event_time",
    "actor",
    "action",
    "target_type",
    "target_id",
    "before_json",
    "after_json",
    "request_id",
    "ip_address",
    "user_agent",
    "workspace_id",
)

_is_strict = is_audit_strict


def _json_size_bytes(value: Any) -> int:
    """Return the UTF-8 encoded size of a JSON-serializable value."""
    return len(json.dumps(value, sort_keys=True).encode("utf-8"))


def _normalize_json_payload(payload: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return a JSON-safe payload capped at the audit storage limit."""
    if payload is None:
        return None

    serialized = json.dumps(payload, default=str, sort_keys=True)
    serialized_size = len(serialized.encode("utf-8"))
    if serialized_size <= MAX_PAYLOAD_BYTES:
        return json.loads(serialized)

    truncated: dict[str, Any] = {
        "_truncated": True,
        "original_length": serialized_size,
    }

    low = 0
    high = len(serialized)
    best_preview = ""
    while low <= high:
        candidate_length = (low + high) // 2
        candidate = serialized[:candidate_length]
        candidate_size = _json_size_bytes({**truncated, "preview": candidate})
        if candidate_size <= MAX_PAYLOAD_BYTES:
            best_preview = candidate
            low = candidate_length + 1
        else:
            high = candidate_length - 1

    if best_preview:
        truncated["preview"] = best_preview

    return truncated


def audit_log_export_payload(log: AuditLog) -> dict[str, Any]:
    """Return one audit row as JSON-native values keyed by AUDIT_EXPORT_FIELDS."""
    return {
        "id": log.id,
        "event_time": log.event_time.isoformat(),
        "actor": log.actor,
        "action": log.action,
        "target_type": log.target_type,
        "target_id": log.target_id,
        "before_json": log.before_json,
        "after_json": log.after_json,
        "request_id": log.request_id,
        "ip_address": log.ip_address,
        "user_agent": log.user_agent,
        "workspace_id": str(log.workspace_id) if log.workspace_id else None,
    }


def savepoint(db: Session):
    """Open a savepoint on ``db``, or a no-op context for a test double without one."""
    return db.begin_nested() if hasattr(db, "begin_nested") else nullcontext()


def _add_audit_log_row(db: Session, values: dict[str, Any]) -> Any:
    """Stage an audit insert, reserving its idempotency key first when it has one.

    Returns:
        ``False`` when ``db`` cannot stage inserts; otherwise the statement result
        whose scalar is the new row's id, or the id of the row already holding the key.
    """
    execute = getattr(db, "execute", None)
    if callable(execute):
        idempotency_key = values.get("idempotency_key")
        if idempotency_key is not None:
            reservation = (
                postgresql_insert(AuditIdempotencyKey)
                .values(idempotency_key=idempotency_key)
                .on_conflict_do_nothing(
                    index_elements=[AuditIdempotencyKey.idempotency_key]
                )
                .returning(AuditIdempotencyKey.idempotency_key)
            )
            result = execute(reservation)
            scalar_one_or_none = getattr(result, "scalar_one_or_none", None)
            if callable(scalar_one_or_none) and scalar_one_or_none() is None:
                return execute(
                    select(AuditLog.id)
                    .where(AuditLog.idempotency_key == idempotency_key)
                    .order_by(AuditLog.id)
                    .limit(1)
                )
        return execute(insert(AuditLog).values(**values).returning(AuditLog.id))

    logger.warning(
        "Skipping audit log write because db object %s cannot stage inserts",
        type(db).__name__,
    )
    return False


def warn_if_audit_not_staged(
    result: bool | None,
    *,
    action: AuditAction,
    target_type: TargetType,
    target_id: str | None,
    operation: str,
    details: Mapping[str, Any] | None = None,
) -> None:
    """Warn at mutation call sites when non-strict audit mode drops an event."""
    if result is not False:
        return

    target = TargetType(target_type)
    logger.warning(
        "Audit event was not staged for %s %s (%s) during %s",
        action.value,
        target.value,
        target_id or "no-target-id",
        operation,
        extra={
            "audit_action": action.value,
            "audit_target_type": target.value,
            "audit_target_id": target_id,
            "audit_operation": operation,
            "audit_drop_details": dict(details or {}),
        },
    )


def log_event(
    db: Session,
    *,
    ctx: AuditContext,
    action: AuditAction,
    target_type: TargetType,
    target_id: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    workspace_id: UUID | None = None,
    idempotency_key: str | None = None,
    strict: bool | None = None,
) -> bool:
    """Stage an audit log row in the caller's transaction.

    Returns:
        ``True`` when staged, ``False`` when a database failure was dropped in
        non-strict mode. ``strict`` overrides the environment for callers whose
        publication requires an audit row. Every other failure propagates.
    """
    return (
        _stage_audit_row(
            db,
            ctx=ctx,
            action=action,
            target_type=target_type,
            target_id=target_id,
            before=before,
            after=after,
            workspace_id=workspace_id,
            idempotency_key=idempotency_key,
            strict_mode=_is_strict() if strict is None else strict,
        )
        is not False
    )


def _stage_audit_row(
    db: Session,
    *,
    ctx: AuditContext,
    action: AuditAction,
    target_type: TargetType,
    target_id: str | None,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    workspace_id: UUID | None,
    idempotency_key: str | None,
    strict_mode: bool,
) -> Any:
    """Stage one audit row; return ``_add_audit_log_row``'s result, or ``False`` when dropped."""
    target = TargetType(target_type)
    values = {
        "actor": ctx.actor_name,
        "action": action,
        "target_type": target.value,
        "target_id": target_id,
        "before_json": _normalize_json_payload(before),
        "after_json": _normalize_json_payload(after),
        "request_id": ctx.request_id,
        "ip_address": ctx.ip_address,
        "user_agent": ctx.user_agent,
        "workspace_id": workspace_id,
        "idempotency_key": idempotency_key,
        "principal_id": ctx.principal_id,
        "receipt_id": ctx.receipt_id,
    }

    try:
        with savepoint(db):
            staged = _add_audit_log_row(db, values)
            if staged is False:
                if strict_mode:
                    raise RuntimeError(
                        f"Audit log write rejected: unsupported db object {type(db).__name__}"
                    )
                return False

            if hasattr(db, "flush"):
                db.flush()
    except SQLAlchemyError:
        logger.error(
            "Failed to write audit log for %s %s (%s)",
            action,
            target_type,
            target_id or "no-target-id",
            exc_info=True,
        )
        if strict_mode:
            raise
        return False

    return staged


def stage_required_audit(
    db: Session,
    *,
    ctx: AuditContext,
    action: AuditAction,
    target_type: TargetType,
    target_id: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    workspace_id: UUID | None = None,
    idempotency_key: str | None = None,
) -> int:
    """Stage one strict audit row and return its identifier for a compact reference.

    A repeated ``idempotency_key`` stages nothing and returns the id of the row
    that already holds the key.

    Raises:
        RuntimeError: No row holds the event; the caller's publication must abort.
    """
    staged = _stage_audit_row(
        db,
        ctx=ctx,
        action=action,
        target_type=target_type,
        target_id=target_id,
        before=before,
        after=after,
        workspace_id=workspace_id,
        idempotency_key=idempotency_key,
        strict_mode=True,
    )
    audit_id = staged.scalar_one_or_none()
    if audit_id is None:
        raise RuntimeError("Required audit reference is missing")
    return audit_id
