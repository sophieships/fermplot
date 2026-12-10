"""Public interface for request authentication and authorization."""

from app.auth.authorization import (
    active_workspace,
    assert_admitted_workspace_role,
    assert_live_response_authority,
    assert_live_system_authority,
    assert_live_workspace_authority,
    get_authorization_context,
    parse_id_or_not_found,
    require_platform_admin,
    require_workspace_admin,
    require_workspace_role,
    require_workspace_scientist,
    require_workspace_technician,
    require_workspace_viewer,
    scope_workspace_query,
    system_scope_refused,
    workspace_not_found,
)
from app.auth.capabilities import (
    PLANNING_LIMITS,
    configured_capabilities,
    require_capability_enabled,
    session_capabilities,
)
from app.auth.commands import (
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
    "PLANNING_LIMITS",
    "active_workspace",
    "apply_receipt_headers",
    "assert_admitted_workspace_role",
    "assert_live_response_authority",
    "assert_live_system_authority",
    "assert_live_workspace_authority",
    "assert_record_revision",
    "configured_capabilities",
    "enforce_delegated_policy",
    "get_authorization_context",
    "optional_idempotency_key",
    "parse_id_or_not_found",
    "presented_delegated_secret",
    "require_capability_enabled",
    "require_idempotency_key",
    "require_platform_admin",
    "require_workspace_admin",
    "require_workspace_role",
    "require_workspace_scientist",
    "require_workspace_technician",
    "require_workspace_viewer",
    "resolve_delegated_request",
    "scope_workspace_query",
    "selects_delegated_authentication",
    "session_capabilities",
    "system_scope_refused",
    "workspace_not_found",
]
