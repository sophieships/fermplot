"""Central workspace and platform authorization dependencies."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar
from uuid import UUID

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Query, Session

from app.core.auth import require_auth, resolve_workspace_context
from app.core.delegated_credentials import database_now, restrict_delegated_resources
from app.db.database import get_db
from app.kernel.roles import WORKSPACE_ROLES, role_at_least
from app.kernel.wire import WORKSPACE_ID_HEADER
from app.schemas.auth import Principal, WorkspaceAccess

# The credential kinds that carry their own expiry and must still be current when a
# command commits, however long the work between admission and publication took.
EXPIRING_CREDENTIALS = frozenset({"session", "delegated"})
ModelT = TypeVar("ModelT")


def get_authorization_context(
    x_workspace_id: str | None = Header(None, alias=WORKSPACE_ID_HEADER),
    principal: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> Principal:
    """Resolve the request's workspace context."""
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
    if minimum_role not in WORKSPACE_ROLES:
        raise ValueError(f"unknown workspace role: {minimum_role}")

    def dependency(
        principal: Principal = Depends(get_authorization_context),
    ) -> Principal:
        workspace = _active_workspace(principal)
        if not role_at_least(workspace.role, minimum_role):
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


def require_platform_admin(
    principal: Principal = Depends(require_auth),
) -> Principal:
    """Require the platform-admin role."""
    if not principal.registered or "admin" not in principal.platform_roles:
        raise _platform_admin_required()
    return principal


def _platform_admin_required() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN, detail={"code": "platform_admin_required"}
    )


def active_workspace(principal: Principal) -> WorkspaceAccess:
    """Return the already-authorized active workspace."""
    return _active_workspace(principal)


def scope_workspace_query(
    query: Query,
    workspace_column: Any,
    principal: Principal,
) -> Query:
    """Constrain a direct-owner query to the authorized active workspace and resource grant."""
    scoped = query.filter(workspace_column == active_workspace(principal).id)
    return restrict_delegated_resources(scoped, workspace_column, principal)


def workspace_not_found() -> HTTPException:
    """Hide scoped object existence."""
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "not_found"})


def parse_id_or_not_found(object_id: str | UUID) -> UUID:
    """Parse a requested object id, answering a malformed one as a hidden object."""
    if isinstance(object_id, UUID):
        return object_id
    try:
        return UUID(object_id)
    except ValueError as exc:
        # Unparsed, a malformed id reaches Postgres as an invalid uuid literal and 500s.
        raise workspace_not_found() from exc


def get_scoped_object_or_404(
    db: Session,
    model: type[ModelT],
    object_id: Any,
    principal: Principal,
) -> ModelT:
    """Load a direct-owner object without revealing cross-workspace existence."""
    workspace = active_workspace(principal)
    result = (
        restrict_delegated_resources(db.query(model), model.workspace_id, principal)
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


def _lock_live_credential(db: Session, principal: Principal, workspace_id: UUID | None) -> None:
    """Share-lock the live identity, then its session or delegated credential row."""
    from app.core.auth import AuthMode, get_auth_mode
    from app.models.domain import DelegatedCredential, ServicePrincipal, User, UserSession

    identity_model = User if principal.principal_type == "user" else ServicePrincipal
    identity = (
        db.query(identity_model)
        .filter(identity_model.id == principal.id)
        .populate_existing()
        .with_for_update(read=True)
        .first()
    )
    if identity is None or not identity.is_active:
        raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
    if principal.credential_type == "session":
        if principal.principal_type != "user" or principal.session_id is None:
            raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
        session = (
            db.query(UserSession)
            .filter(UserSession.id == principal.session_id)
            .populate_existing()
            .with_for_update(read=True)
            .first()
        )
        if (
            session is None
            or session.user_id != principal.id
            or session.revoked_at is not None
        ):
            raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
        assert_command_credential_current(principal)
    elif principal.credential_type == "api_key":
        if (
            principal.principal_type != "service"
            or not principal.api_key_hash
            or identity.api_key_hash != principal.api_key_hash
        ):
            raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
    elif principal.credential_type == "delegated":
        grant = principal.delegated
        if principal.principal_type != "user" or grant is None:
            raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
        credential = (
            db.query(DelegatedCredential)
            .filter(DelegatedCredential.id == grant.credential_id)
            .populate_existing()
            .with_for_update(read=True)
            .first()
        )
        if (
            credential is None
            or credential.user_id != principal.id
            or credential.workspace_id != workspace_id
            or credential.revoked_at is not None
            # Database wall time, and the locked row's own expiry: an application host
            # that lags the database would otherwise publish under a lapsed delegation.
            or credential.expires_at <= database_now(db)
        ):
            raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
    elif get_auth_mode() != AuthMode.DISABLED or not principal.registered:
        raise HTTPException(status_code=401, detail={"code": "credential_revoked"})


def assert_live_workspace_authority(db: Session, principal: Principal, minimum_role: str) -> None:
    """Protect live workspace, identity, credential and membership authority until commit.

    A delegated credential locks its own row where a human session locks its session row,
    so the command holds the same three-step order and a revocation racing a command waits
    for the commit rather than landing inside it.
    """
    from app.models.domain import Role, Workspace, WorkspaceMembership

    workspace_id = active_workspace(principal).id
    workspace = (
        db.query(Workspace.status)
        .filter(Workspace.id == workspace_id)
        .with_for_update(read=True)
        .first()
    )
    if workspace is None or workspace.status != "active":
        raise workspace_not_found()
    _lock_live_credential(db, principal, workspace_id)
    principal_column = (
        WorkspaceMembership.user_id
        if principal.principal_type == "user"
        else WorkspaceMembership.service_principal_id
    )
    membership = (
        db.query(WorkspaceMembership.is_active, Role.name)
        .join(Role, Role.id == WorkspaceMembership.role_id)
        .filter(WorkspaceMembership.workspace_id == workspace_id, principal_column == principal.id)
        .with_for_update(read=True, of=WorkspaceMembership)
        .first()
    )
    if membership is None or not membership.is_active:
        raise workspace_not_found()
    allowed = role_at_least(membership.name, minimum_role)
    if principal.delegated is not None:
        # The dependency clamps the request role to min(live, ceiling); this final check
        # would otherwise read the unclamped membership and admit a command whose
        # minimum_role sits above the ceiling the credential was issued with.
        allowed = allowed and role_at_least(principal.delegated.role_ceiling, minimum_role)
    if not allowed:
        raise HTTPException(status_code=403, detail={"code": "workspace_permission_denied"})


def assert_live_platform_admin(db: Session, principal: Principal) -> None:
    """Protect live identity, credential and platform-admin grant until commit.

    The ``roles`` row is never locked: deactivating an account locks it ``FOR UPDATE``.
    """
    from app.models.domain import Role, ServicePrincipalRole, UserRole

    if principal.credential_type == "delegated":
        raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
    _lock_live_credential(db, principal, None)
    grant_model, grant_column = (
        (UserRole, UserRole.user_id)
        if principal.principal_type == "user"
        else (ServicePrincipalRole, ServicePrincipalRole.service_principal_id)
    )
    grant = (
        db.query(grant_column)
        .join(Role, Role.id == grant_model.role_id)
        .filter(grant_column == principal.id, Role.name == "admin")
        .with_for_update(read=True, of=grant_model)
        .first()
    )
    if grant is None:
        raise _platform_admin_required()


def assert_command_credential_current(principal: Principal) -> None:
    """Reject an expiring credential that ran out before command publication.

    A session and an agent's delegation both carry their own expiry, and deferred work
    can reach publication long after either ran out. This compares against the
    application host's clock; the live delegated path in ``assert_live_workspace_authority``
    reads the credential row against database wall time instead.
    """
    from datetime import datetime, timezone

    if principal.credential_type in EXPIRING_CREDENTIALS and (
        principal.credential_expires_at is None
        or principal.credential_expires_at <= datetime.now(timezone.utc)
    ):
        raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
