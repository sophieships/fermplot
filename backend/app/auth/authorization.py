"""Central workspace and platform authorization dependencies."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Query, Session

from app.auth.authentication import require_auth, resolve_workspace_context, session_is_live
from app.auth.delegated_credentials import (
    delegated_credential_is_live,
    restrict_delegated_resources,
)
from app.core.system_identity import is_system_principal
from app.db.database import get_db
from app.kernel.roles import WORKSPACE_ROLES, role_at_least
from app.kernel.wire import WORKSPACE_ID_HEADER
from app.schemas.auth import Principal, WorkspaceAccess


def get_authorization_context(
    x_workspace_id: str | None = Header(None, alias=WORKSPACE_ID_HEADER),
    principal: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> Principal:
    """Resolve the request's workspace context."""
    return resolve_workspace_context(db, principal, x_workspace_id)


def _active_workspace(principal: Principal) -> WorkspaceAccess:
    """Require one validated active workspace."""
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
    if minimum_role not in WORKSPACE_ROLES:
        raise ValueError(f"unknown workspace role: {minimum_role}")

    def dependency(
        principal: Principal = Depends(get_authorization_context),
    ) -> Principal:
        reject_system_principal(principal)
        assert_admitted_workspace_role(principal, minimum_role)
        return principal

    dependency.__name__ = f"require_workspace_{minimum_role}"
    return dependency


require_workspace_viewer = require_workspace_role("viewer")
require_workspace_technician = require_workspace_role("technician")
require_workspace_scientist = require_workspace_role("scientist")
require_workspace_admin = require_workspace_role("admin")


def require_platform_admin(
    principal: Principal = Depends(require_auth),
) -> Principal:
    """Require the platform-admin role."""
    reject_system_principal(principal)
    if "admin" not in principal.platform_roles:
        raise _platform_admin_required()
    return principal


def _platform_admin_required() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN, detail={"code": "platform_admin_required"}
    )


def active_workspace(principal: Principal) -> WorkspaceAccess:
    """Return the already-authorized active workspace."""
    return _active_workspace(principal)


def assert_admitted_workspace_role(principal: Principal, minimum_role: str) -> None:
    """Require the command's role using the workspace access resolved at admission."""
    if not role_at_least(active_workspace(principal).role, minimum_role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "workspace_permission_denied"},
        )


def scope_workspace_query[RowT](
    query: Query[RowT],
    workspace_column: Any,
    principal: Principal,
) -> Query[RowT]:
    """Constrain a direct-owner query to the authorized active workspace and resource grant."""
    reject_system_principal(principal)
    scoped = query.filter(workspace_column == active_workspace(principal).id)
    return restrict_delegated_resources(scoped, workspace_column, principal)


def workspace_not_found() -> HTTPException:
    """Hide scoped object existence."""
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "not_found"})


def system_scope_refused() -> HTTPException:
    """Refuse use of the reserved system authority outside response work."""
    return HTTPException(status_code=403, detail={"code": "system_scope_refused"})


def reject_system_principal(principal: Principal) -> None:
    """Require an identity other than the reserved system actor."""
    if is_system_principal(principal):
        raise system_scope_refused()


def parse_id_or_not_found(object_id: str | UUID) -> UUID:
    """Parse a requested object id, answering a malformed one as a hidden object."""
    if isinstance(object_id, UUID):
        return object_id
    try:
        return UUID(object_id)
    except ValueError as exc:
        # Unparsed, a malformed id reaches Postgres as an invalid uuid literal and 500s.
        raise workspace_not_found() from exc


def _assert_live_credential(db: Session, principal: Principal, workspace_id: UUID) -> None:
    from app.core.auth_config import AuthMode, get_auth_mode
    from app.models.domain import ServicePrincipal, User

    identity_model = User if principal.principal_type == "user" else ServicePrincipal
    if not db.query(identity_model.is_active).filter(identity_model.id == principal.id).scalar():
        raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
    if principal.credential_type == "session":
        if principal.principal_type != "user" or not session_is_live(
            db, principal.session_id, principal.id
        ):
            raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
    elif principal.credential_type == "delegated":
        grant = principal.delegated
        if (
            principal.principal_type != "user"
            or grant is None
            or not delegated_credential_is_live(
                db, grant.credential_id, holder=(principal.id, workspace_id)
            )
        ):
            raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
    elif get_auth_mode() != AuthMode.DISABLED:
        raise HTTPException(status_code=401, detail={"code": "credential_revoked"})


def _assert_active_workspace(db: Session, workspace_id: UUID) -> None:
    from app.models.domain import Workspace

    if db.query(Workspace.status).filter(Workspace.id == workspace_id).scalar() != "active":
        raise workspace_not_found()


def assert_live_system_authority(db: Session, principal: Principal) -> None:
    """Require an active workspace and the live system identity."""
    from app.kernel.system_identity import SYSTEM_PRINCIPAL_ID
    from app.models.domain import ServicePrincipal

    if (
        principal.id != SYSTEM_PRINCIPAL_ID
        or principal.credential_type != "system"
        or principal.principal_type != "service"
    ):
        raise system_scope_refused()
    _assert_active_workspace(db, active_workspace(principal).id)
    active = (
        db.query(ServicePrincipal.is_active)
        .filter(ServicePrincipal.id == principal.id, ServicePrincipal.kind == "system")
        .scalar()
    )
    if not active:
        raise HTTPException(status_code=401, detail={"code": "credential_revoked"})


def assert_live_response_authority(db: Session, principal: Principal) -> None:
    """Check current authority at a response job's preparation, storage or publication."""
    if is_system_principal(principal):
        assert_live_system_authority(db, principal)
    else:
        assert_live_workspace_authority(db, principal, "scientist")


def assert_live_workspace_authority(db: Session, principal: Principal, minimum_role: str) -> None:
    """Require current workspace, credential and membership authority for deferred work."""
    from app.models.domain import Role, WorkspaceMembership

    reject_system_principal(principal)
    workspace_id = active_workspace(principal).id
    _assert_active_workspace(db, workspace_id)
    _assert_live_credential(db, principal, workspace_id)
    principal_column = (
        WorkspaceMembership.user_id
        if principal.principal_type == "user"
        else WorkspaceMembership.service_principal_id
    )
    membership = (
        db.query(WorkspaceMembership.is_active, Role.name)
        .join(Role, Role.id == WorkspaceMembership.role_id)
        .filter(WorkspaceMembership.workspace_id == workspace_id, principal_column == principal.id)
        .first()
    )
    if membership is None or not membership.is_active:
        raise workspace_not_found()
    allowed = role_at_least(membership.name, minimum_role)
    if principal.delegated is not None:
        allowed = allowed and role_at_least(principal.delegated.role_ceiling, minimum_role)
    if not allowed:
        raise HTTPException(status_code=403, detail={"code": "workspace_permission_denied"})
