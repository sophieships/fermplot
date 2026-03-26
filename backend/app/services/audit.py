"""Audit log write helpers shared by mutating endpoints and services."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from contextlib import nullcontext
from typing import Any

from fastapi import Request
from sqlalchemy import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.domain import AuditLog

logger = logging.getLogger(__name__)

MAX_JSON_CHARS = 10 * 1024


def _normalize_json_payload(payload: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return a JSON-safe payload capped at the audit storage limit."""
    if payload is None:
        return None

    serialized = json.dumps(payload, default=str, sort_keys=True)
    if len(serialized) <= MAX_JSON_CHARS:
        return json.loads(serialized)

    truncated: dict[str, Any] = {
        "_truncated": True,
        "original_length": len(serialized),
        "preview": serialized,
    }

    while len(json.dumps(truncated, sort_keys=True)) > MAX_JSON_CHARS and truncated["preview"]:
        truncated["preview"] = truncated["preview"][:-256]

    if len(json.dumps(truncated, sort_keys=True)) > MAX_JSON_CHARS:
        truncated.pop("preview", None)

    return truncated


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
    """Return the request user agent when the object exposes headers."""
    if request is None:
        return ""
    headers = getattr(request, "headers", None)
    if headers is None:
        return ""
    return headers.get("user-agent", "")


def log_event(
    db: Session,
    *,
    actor: str,
    action: str,
    target_type: str,
    target_id: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    request: Request | None = None,
) -> None:
    """Best-effort audit write that never interrupts the caller.

    The database trigger on ``audit_logs`` computes both ``prev_hash`` and
    ``row_hash`` during INSERT. This helper only stages the payload columns.
    """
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

    try:
        nested = db.begin_nested() if hasattr(db, "begin_nested") else nullcontext()
        with nested:
            if hasattr(db, "execute"):
                db.execute(insert(AuditLog).values(**values))
            else:
                db.add(AuditLog(**values))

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
