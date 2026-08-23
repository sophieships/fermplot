"""Central workspace and platform authorization dependencies."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Query, Session

from app.core.auth import (
    require_auth,
    resolve_workspace_context,
    workspace_enforcement_enabled,
)
from app.db.database import get_db
from app.schemas.auth import Principal, WorkspaceAccess

WORKSPACE_ROLE_LEVEL = {
    "viewer": 0,
    "technician": 1,
    "scientist": 2,
    "admin": 3,
}
ModelT = TypeVar("ModelT")


async def get_authorization_context(
    x_workspace_id: str | None = Header(None, alias="X-Workspace-ID"),
    principal: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> Principal:
    """Resolve workspace context only after staged enforcement is active."""
    if not workspace_enforcement_enabled():
        return principal
    return resolve_workspace_context(db, principal, x_workspace_id)


def _active_workspace(principal: Principal) -> WorkspaceAccess:
    """Require a registered principal with one validated active workspace."""
    if not principal.registered:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "workspace_not_found"},
        )
    if principal.context_required:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "workspace_context_required"},
        )
    if principal.active_workspace is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "workspace_not_found"},
        )
    return principal.active_workspace


def require_workspace_role(
    minimum_role: str,
) -> Callable[..., Principal]:
    """Build a dependency enforcing the minimum hierarchical workspace role."""
    required_level = WORKSPACE_ROLE_LEVEL[minimum_role]

    async def dependency(
        principal: Principal = Depends(get_authorization_context),
    ) -> Principal:
        if not workspace_enforcement_enabled():
            return principal
        workspace = _active_workspace(principal)
        actual_level = WORKSPACE_ROLE_LEVEL.get(workspace.role, -1)
        if actual_level < required_level:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "workspace_permission_denied"},
            )
        return principal

    dependency.__name__ = f"require_workspace_{minimum_role}"
    return dependency


require_workspace_viewer = require_workspace_role("viewer")
require_workspace_technician = require_workspace_role("technician")
require_workspace_scientist = require_workspace_role("scientist")
require_workspace_admin = require_workspace_role("admin")


async def require_platform_admin(
    principal: Principal = Depends(require_auth),
) -> Principal:
    """Require the platform-admin role once staged enforcement is active."""
    if not workspace_enforcement_enabled():
        return principal
    if not principal.registered or "admin" not in principal.platform_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "platform_admin_required"},
        )
    return principal


async def require_platform_admin_strict(
    principal: Principal = Depends(require_platform_admin),
) -> Principal:
    """Require the platform-admin role whatever the rollout flag says.

    ``require_platform_admin`` is staged: it returns any principal untouched
    while ``WORKSPACE_ENFORCEMENT_ENABLED`` is false, which is the default until
    the Wave 3 flip. A user-management surface cannot wait for a flag — it would
    be wide open in every deployment that has not flipped it yet — so this check
    runs unconditionally.

    It layers on the staged dependency rather than replacing it so a route
    classified ``platform_admin`` still resolves ``require_platform_admin`` in
    its dependency tree, which is what the route contract test looks for.

    "Unconditionally" is about the rollout flag, not about every deployment: in
    development with ``AUTH_MODE=disabled`` and the flag on, the seeded
    ``workspace-administrator`` persona is a registered platform admin, so an
    ``X-Dev-Persona`` header alone satisfies this check. ``get_auth_mode``
    refuses ``disabled`` outside development and personas are seeded only there,
    so that combination cannot exist in production.

    Raises:
        HTTPException: 403 ``platform_admin_required`` for any principal that is
            not a registered platform admin.
    """
    if not principal.registered or "admin" not in principal.platform_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "platform_admin_required"},
        )
    return principal


def active_workspace(principal: Principal) -> WorkspaceAccess:
    """Return the already-authorized active workspace."""
    return _active_workspace(principal)


def scope_workspace_query(
    query: Query,
    workspace_column: Any,
    principal: Principal,
) -> Query:
    """Constrain a direct-owner query to the authorized active workspace."""
    if not workspace_enforcement_enabled():
        return query
    return query.filter(workspace_column == active_workspace(principal).id)


def workspace_not_found(legacy_detail: Any) -> HTTPException:
    """Hide scoped object existence while preserving dormant rollout responses."""
    detail = (
        {"code": "not_found"}
        if workspace_enforcement_enabled()
        else legacy_detail
    )
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)


def get_scoped_object_or_404(
    db: Session,
    model: type[ModelT],
    object_id: Any,
    principal: Principal,
) -> ModelT:
    """Load a direct-owner object without revealing cross-workspace existence."""
    if not workspace_enforcement_enabled():
        result = db.get(model, object_id)
        if result is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "object_not_found"},
            )
        return result
    workspace = active_workspace(principal)
    result = (
        db.query(model)
        .filter(
            model.id == object_id,
            model.workspace_id == workspace.id,
        )
        .first()
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "object_not_found"},
        )
    return result
