"""Audit log write helpers shared by mutating endpoints and services."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from contextlib import nullcontext
from typing import Any
from uuid import UUID, uuid4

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
    "hash_version",
    "row_hash",
    "prev_hash",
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
        "hash_version": log.hash_version,
        "row_hash": log.row_hash,
        "prev_hash": log.prev_hash,
    }


def _add_audit_log_row(db: Session, values: dict[str, Any]) -> bool:
    """Stage an audit insert through the same trigger-backed path as production."""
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
                return True
        execute(insert(AuditLog).values(**values))
        return True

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
    """Stage an audit log row; the ``audit_logs`` trigger computes ``prev_hash`` and ``row_hash``.

    Returns:
        ``True`` when staged, ``False`` when the failure was swallowed, which
        only happens in non-strict mode. ``strict`` overrides the environment
        for callers whose publication requires an audit row.
    """
    strict_mode = _is_strict() if strict is None else strict
    try:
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
        }
    except Exception:
        logger.error(
            "Failed to build audit payload values for %s %s (%s)",
            action,
            target_type,
            target_id or "no-target-id",
            exc_info=True,
        )
        if strict_mode:
            raise
        return False

    try:
        nested = db.begin_nested() if hasattr(db, "begin_nested") else nullcontext()
        with nested:
            if not _add_audit_log_row(db, values):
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
    except Exception:
        logger.error(
            "Unexpected error writing audit log for %s %s (%s)",
            action,
            target_type,
            target_id or "no-target-id",
            exc_info=True,
        )
        if strict_mode:
            raise
        return False

    return True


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
) -> int:
    """Stage one strict audit row and return its identifier for a compact reference.

    Raises:
        RuntimeError: The row was not staged; the caller's publication must abort.
    """
    marker = str(uuid4())
    payload = {**(after or {}), "audit_event_id": marker}
    if (
        log_event(
            db,
            ctx=ctx,
            action=action,
            target_type=target_type,
            target_id=target_id,
            before=before,
            after=payload,
            workspace_id=workspace_id,
            strict=True,
        )
        is not True
    ):
        raise RuntimeError("Required audit event was not staged")
    audit_id = db.execute(
        select(AuditLog.id).where(
            AuditLog.target_type == TargetType(target_type).value,
            AuditLog.target_id == target_id,
            AuditLog.after_json["audit_event_id"].astext == marker,
        )
    ).scalar_one_or_none()
    if audit_id is None:
        raise RuntimeError("Required audit reference is missing")
    return audit_id
