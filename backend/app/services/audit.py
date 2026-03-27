"""Audit log write helpers shared by mutating endpoints and services."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from contextlib import nullcontext
from typing import Any

from fastapi import Request
from sqlalchemy import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.domain import AuditAction, AuditLog

logger = logging.getLogger(__name__)

MAX_PAYLOAD_BYTES = 10 * 1024

def _is_strict() -> bool:
    """Read AUDIT_STRICT on each call so the escape hatch works without restart."""
    return os.getenv("AUDIT_STRICT", "true").lower() in ("true", "1", "yes")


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
    preview_budget = MAX_PAYLOAD_BYTES - _json_size_bytes({**truncated, "preview": ""})
    if preview_budget <= 0:
        return truncated

    escaped_preview_size = max(_json_size_bytes(serialized) - _json_size_bytes(""), 1)
    preview_ratio = min(preview_budget / escaped_preview_size, 1.0)
    preview_length = max(int(len(serialized) * preview_ratio), 0)
    preview = serialized[:preview_length]
    truncated["preview"] = preview

    final_size = _json_size_bytes(truncated)
    if final_size > MAX_PAYLOAD_BYTES and preview:
        overflow_ratio = (final_size - MAX_PAYLOAD_BYTES) / max(final_size, 1)
        adjusted_length = max(int(len(preview) * (1 - overflow_ratio)) - 1, 0)
        if adjusted_length > 0:
            truncated["preview"] = preview[:adjusted_length]
        else:
            truncated.pop("preview", None)

    if _json_size_bytes(truncated) > MAX_PAYLOAD_BYTES:
        truncated.pop("preview", None)

    return truncated


def resolve_audit_actor_name(
    actor: object, *, context: str = "audit", strict: bool | None = None
) -> str:
    """Resolve an audit actor string; raises in strict mode when unresolvable.

    *actor* may be a ``Principal`` (resolved via ``display_name``) or a plain
    string.  When *strict* is ``None`` (default), the ``AUDIT_STRICT`` env var
    governs behaviour.  Pass ``strict=True`` to always raise (e.g. for revision
    snapshots that must never record ``"unknown"``).
    """
    display_name = getattr(actor, "display_name", None)
    if isinstance(display_name, str) and display_name:
        return display_name
    if isinstance(actor, str) and actor:
        return actor
    logger.error("Falling back to unknown %s actor for %r", context, actor)
    if strict if strict is not None else _is_strict():
        raise ValueError(f"Cannot resolve {context} actor from {actor!r}")
    return "unknown"


def _request_value(request: Request | None, attribute: str, fallback: Any = None) -> Any:
    """Read a value from request.state when available."""
    if request is None:
        return fallback
    state = getattr(request, "state", None)
    if state is None:
        return fallback
    return getattr(state, attribute, fallback)


def _request_client_host(request: Request | None) -> str | None:
    """Return the request client host when the object exposes one."""
    if request is None:
        return None
    client = getattr(request, "client", None)
    return getattr(client, "host", None)


def _request_user_agent(request: Request | None) -> str:
    """Return the User-Agent header or empty string if unavailable."""
    if request is None:
        return ""
    headers = getattr(request, "headers", None)
    if headers is None:
        return ""
    return headers.get("user-agent", "")


def _add_audit_log_row(db: Session, values: dict[str, Any]) -> bool:
    """Stage an audit insert for real sessions and supported lightweight test doubles."""
    if isinstance(db, Session):
        db.execute(insert(AuditLog).values(**values))
        return True

    if hasattr(db, "add"):
        db.add(AuditLog(**values))
        return True

    logger.warning(
        "Skipping audit log write because db object %s cannot stage inserts",
        type(db).__name__,
    )
    return False


def log_event(
    db: Session,
    *,
    actor: str,
    action: AuditAction,
    target_type: str,
    target_id: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    request: Request | None = None,
) -> bool:
    """Write an audit log row, raising on failure when strict mode is enabled.

    When ``AUDIT_STRICT`` is true (the default), audit failures propagate to the
    caller so that unauditable mutations are rejected.  Set the ``AUDIT_STRICT``
    environment variable to ``false`` as an emergency escape hatch when the audit
    infrastructure is degraded and business operations must continue.

    The database trigger on ``audit_logs`` computes both ``prev_hash`` and
    ``row_hash`` during INSERT. This helper only stages the non-computed columns.

    Returns ``True`` when the row was staged successfully, ``False`` when the
    failure was swallowed (non-strict mode only).
    """
    try:
        values = {
            "actor": actor,
            "action": action,
            "target_type": target_type,
            "target_id": target_id,
            "before_json": _normalize_json_payload(before),
            "after_json": _normalize_json_payload(after),
            "request_id": _request_value(request, "request_id"),
            "ip_address": _request_value(
                request,
                "client_ip",
                _request_client_host(request),
            ),
            "user_agent": _request_value(
                request,
                "user_agent",
                _request_user_agent(request),
            ),
        }
    except Exception:
        logger.error(
            "Failed to serialize audit payload for %s %s (%s)",
            action,
            target_type,
            target_id or "no-target-id",
            exc_info=True,
        )
        if _is_strict():
            raise
        return False

    try:
        nested = db.begin_nested() if hasattr(db, "begin_nested") else nullcontext()
        with nested:
            if not _add_audit_log_row(db, values):
                if _is_strict():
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
        if _is_strict():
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
        if _is_strict():
            raise
        return False

    return True
