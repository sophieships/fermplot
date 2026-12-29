"""Transport-neutral audit actor and request metadata."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from uuid import UUID

from app.core.env import env_bool

if TYPE_CHECKING:
    from app.models.domain import ChangeReason, Job

logger = logging.getLogger(__name__)


def is_audit_strict() -> bool:
    """Read AUDIT_STRICT on each call; non-strict mode requires ENV=development.

    Raises:
        RuntimeError: If AUDIT_STRICT evaluates to false when ENV is not development.
    """
    strict = env_bool(
        "AUDIT_STRICT",
        default=True,
        minimum=None,
        blank="parse",
        true_values={"true", "1", "yes"},
    )
    if not strict and os.getenv("ENV", "production") != "development":
        raise RuntimeError("AUDIT_STRICT=false only allowed when ENV=development")
    return strict


def resolve_audit_actor_name(
    actor: object, *, context: str = "audit", strict: bool | None = None
) -> str:
    """Resolve an audit actor string; raises in strict mode when unresolvable."""
    display_name = getattr(actor, "display_name", None)
    if isinstance(display_name, str) and display_name:
        return display_name
    if isinstance(actor, str) and actor:
        return actor
    logger.error("Falling back to unknown %s actor for %r", context, actor)
    if strict if strict is not None else is_audit_strict():
        raise ValueError(f"Cannot resolve {context} actor from {actor!r}")
    return "unknown"


def _principal_id(actor: object) -> UUID | None:
    value = getattr(actor, "id", None)
    return value if isinstance(value, UUID) else None


def _state_value(source: object, attribute: str, fallback: str | None = None) -> str | None:
    state = getattr(source, "state", None)
    if state is None:
        return fallback
    value = getattr(state, attribute, fallback)
    return value if isinstance(value, str) else fallback


def _client_host(source: object) -> str | None:
    client = getattr(source, "client", None)
    host = getattr(client, "host", None)
    return host if isinstance(host, str) else None


def _header_value(source: object, key: str) -> str | None:
    headers = getattr(source, "headers", None)
    if headers is None:
        return None
    value = headers.get(key)
    return value if isinstance(value, str) else None


@dataclass(frozen=True)
class AuditContext:
    """Resolved actor, principal, receipt and transport metadata for audit writes."""

    actor_name: str
    source: Literal["http", "worker", "system", "test"]
    ip_address: str | None = None
    user_agent: str | None = None
    request_id: str | None = None
    principal_id: UUID | None = None
    receipt_id: UUID | None = None
    change_reason: ChangeReason | None = None
    change_reason_note: str | None = None

    @classmethod
    def from_request(
        cls,
        request: object,
        actor: object,
        *,
        change_reason: ChangeReason | None = None,
        change_reason_note: str | None = None,
    ) -> AuditContext:
        """Build audit context from an HTTP request-like object and its authenticated actor."""
        return cls(
            actor_name=resolve_audit_actor_name(actor),
            source="http",
            ip_address=_state_value(request, "client_ip", _client_host(request)),
            user_agent=_state_value(request, "user_agent", _header_value(request, "user-agent")),
            request_id=_state_value(request, "request_id"),
            principal_id=_principal_id(actor),
            change_reason=change_reason,
            change_reason_note=change_reason_note,
        )

    @classmethod
    def from_worker(
        cls,
        actor: object,
        *,
        job_id: UUID,
        source: Literal["worker"] = "worker",
    ) -> AuditContext:
        """Build audit context for background worker execution."""
        return cls(
            actor_name=resolve_audit_actor_name(actor, context="worker"),
            source=source,
            request_id=f"worker:{job_id}",
        )

    @classmethod
    def from_job(cls, actor: object, job: Job) -> AuditContext:
        """Build audit context for work on ``job``, naming the principal and receipt behind it."""
        return cls(
            actor_name=resolve_audit_actor_name(actor, context="worker"),
            source="worker",
            request_id=f"worker:{job.id}",
            principal_id=job.principal_id,
            receipt_id=job.receipt_id,
        )

    @classmethod
    def system(cls) -> AuditContext:
        """Build audit context for system-owned operations."""
        return cls(actor_name="system", source="system")

    @classmethod
    def test(cls, actor: object = "test") -> AuditContext:
        """Build audit context for unit tests and lightweight fakes."""
        return cls(
            actor_name=resolve_audit_actor_name(actor, context="test"),
            source="test",
        )
