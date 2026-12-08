"""Central workspace and platform authorization dependencies."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Query, Session

from app.core.auth import require_auth, resolve_workspace_context, session_is_live
from app.core.delegated_credentials import (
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
        reject_system_principal(principal)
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
    reject_system_principal(principal)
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


def _lock_live_credential(db: Session, principal: Principal, workspace_id: UUID | None) -> None:
    """Share-lock the live identity, then its session or delegated credential row."""
    from app.core.auth_config import AuthMode, get_auth_mode
    from app.models.domain import ServicePrincipal, User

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
        _assert_session_live(db, principal)
    elif principal.credential_type == "api_key":
        if (
            principal.principal_type != "service"
            or principal.api_key_hash in (None, "")
            or identity.api_key_hash != principal.api_key_hash
        ):
            raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
    elif principal.credential_type == "delegated":
        if not _delegation_live(db, principal, workspace_id, share_lock=True):
            raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
    elif get_auth_mode() != AuthMode.DISABLED or not principal.registered:
        raise HTTPException(status_code=401, detail={"code": "credential_revoked"})


def _lock_active_workspace(db: Session, workspace_id: UUID) -> None:
    from app.models.domain import Workspace

    workspace = (
        db.query(Workspace.status)
        .filter(Workspace.id == workspace_id)
        .with_for_update(read=True)
        .first()
    )
    if workspace is None or workspace.status != "active":
        raise workspace_not_found()


def assert_live_system_authority(db: Session, principal: Principal) -> None:
    """Share-lock the active workspace and system identity until the transaction ends."""
    from app.kernel.system_identity import SYSTEM_PRINCIPAL_ID
    from app.models.domain import ServicePrincipal

    if (
        principal.id != SYSTEM_PRINCIPAL_ID
        or principal.credential_type != "system"
        or principal.principal_type != "service"
    ):
        raise system_scope_refused()
    _lock_active_workspace(db, active_workspace(principal).id)
    active = (
        db.query(ServicePrincipal.is_active)
        .filter(ServicePrincipal.id == principal.id, ServicePrincipal.kind == "system")
        .with_for_update(read=True)
        .scalar()
    )
    if not active:
        raise HTTPException(status_code=401, detail={"code": "credential_revoked"})


def assert_live_response_authority(db: Session, principal: Principal) -> None:
    """Protect authority for the preparation, storage and publication of a response job."""
    if is_system_principal(principal):
        assert_live_system_authority(db, principal)
    else:
        assert_live_workspace_authority(db, principal, "scientist")


def assert_live_workspace_authority(db: Session, principal: Principal, minimum_role: str) -> None:
    """Protect live workspace, identity, credential and membership authority until commit.

    A delegated credential locks its own row where a human session locks its session row,
    so the command holds the same three-step order and a revocation racing a command waits
    for the commit rather than landing inside it.
    """
    from app.models.domain import Role, WorkspaceMembership

    reject_system_principal(principal)
    workspace_id = active_workspace(principal).id
    _lock_active_workspace(db, workspace_id)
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

    reject_system_principal(principal)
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


def _assert_session_live(db: Session, principal: Principal) -> None:
    """Share-lock a session credential's family until commit, refusing it unless it is live."""
    if principal.principal_type != "user" or not session_is_live(
        db, principal.session_id, principal.id, share_lock=True
    ):
        raise HTTPException(status_code=401, detail={"code": "credential_revoked"})


def _delegation_live(
    db: Session, principal: Principal, workspace_id: UUID | None, *, share_lock: bool = False
) -> bool:
    grant = principal.delegated
    return (
        principal.principal_type == "user"
        and grant is not None
        and workspace_id is not None
        and delegated_credential_is_live(
            db, grant.credential_id, holder=(principal.id, workspace_id), share_lock=share_lock
        )
    )


def assert_command_credential_current(db: Session, principal: Principal) -> None:
    """Reject a delegation that stopped being live before the command it admitted commits.

    A session is decided once, at admission, under a share lock held until commit, so the
    command's own writes may end it and still commit. A delegation carries its own expiry,
    so it is judged again here, against the credential row on the database clock.
    """
    workspace = principal.active_workspace
    if principal.credential_type == "delegated" and not _delegation_live(
        db, principal, workspace.id if workspace else None
    ):
        raise HTTPException(status_code=401, detail={"code": "credential_revoked"})


def assert_deferred_credential_current(db: Session, principal: Principal) -> None:
    """Reject a credential that stopped being current before deferred work publishes.

    Deferred work publishes in a transaction other than the one that admitted it. A session
    is current while its family is live on the database clock, however long ago the access
    token that admitted the work expired.
    """
    if principal.credential_type == "session":
        _assert_session_live(db, principal)
    assert_command_credential_current(db, principal)
