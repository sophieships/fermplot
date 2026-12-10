"""Public interface for request authentication and authorization."""

from app.auth.capabilities import (
    PLANNING_LIMITS,
    configured_capabilities,
    require_capability_enabled,
    session_capabilities,
)
from app.auth.commands import (
    IDEMPOTENCY_KEY_HEADER,
    apply_receipt_headers,
    assert_record_revision,
    optional_idempotency_key,
    require_idempotency_key,
)
from app.auth.delegated_policy import (
    enforce_delegated_policy,
    presented_delegated_secret,
    resolve_delegated_request,
    selects_delegated_authentication,
)

__all__ = [
    "IDEMPOTENCY_KEY_HEADER",
    "PLANNING_LIMITS",
    "apply_receipt_headers",
    "assert_record_revision",
    "configured_capabilities",
    "enforce_delegated_policy",
    "optional_idempotency_key",
    "presented_delegated_secret",
    "require_capability_enabled",
    "require_idempotency_key",
    "resolve_delegated_request",
    "selects_delegated_authentication",
    "session_capabilities",
]
