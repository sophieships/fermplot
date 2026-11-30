"""Persisted platform administrators with live sessions or API keys."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.models.domain import (
    Role,
    ServicePrincipal,
    ServicePrincipalRole,
    User,
    UserRole,
    UserSession,
    Workspace,
    WorkspaceMembership,
)
from app.schemas.auth import Principal, WorkspaceAccess


def _admin_role_id(db: Session):
    return db.execute(select(Role.id).where(Role.name == "admin")).scalar_one()


def create_platform_admin(db: Session, name: str) -> Principal:
    """Flush a user holding the platform-admin grant and a session; return its session principal."""
    user = User(id=uuid4(), email=f"{name}@example.test", display_name=name)
    session = UserSession(id=uuid4(), user_id=user.id, current_token_id=uuid4().hex)
    db.add(user)
    db.flush()
    db.add_all([UserRole(user_id=user.id, role_id=_admin_role_id(db)), session])
    db.flush()
    return Principal(
        id=user.id,
        display_name=name,
        principal_type="user",
        roles=["admin"],
        platform_roles=["admin"],
        credential_type="session",
        session_id=session.id,
        credential_expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )


def create_platform_admin_service(db: Session, name: str) -> Principal:
    """Flush a service principal holding the platform-admin grant; return its API-key principal."""
    api_key_hash = sha256_hex(f"{name}-{uuid4()}".encode())
    service = ServicePrincipal(id=uuid4(), name=name, api_key_hash=api_key_hash)
    db.add(service)
    db.flush()
    db.add(ServicePrincipalRole(service_principal_id=service.id, role_id=_admin_role_id(db)))
    db.flush()
    return Principal(
        id=service.id,
        display_name=name,
        principal_type="service",
        roles=["admin"],
        platform_roles=["admin"],
        credential_type="api_key",
        api_key_hash=api_key_hash,
    )


def commit_platform_admin(name: str, *, human: bool = False) -> Principal:
    """Commit a platform administrator through the application session; return its principal."""
    from app.db.database import SessionLocal

    with SessionLocal() as db:
        principal = (create_platform_admin if human else create_platform_admin_service)(db, name)
        db.commit()
    return principal


def commit_service_memberships(principal: Principal, count: int) -> Principal:
    """Commit ``count`` workspace memberships for a service principal; return it with no context.

    The returned principal is what admission builds for a request without ``X-Workspace-ID``.
    """
    from app.db.database import SessionLocal

    access = []
    with SessionLocal() as db:
        viewer = db.execute(select(Role.id).where(Role.name == "viewer")).scalar_one()
        for index in range(count):
            workspace = Workspace(id=uuid4(), slug=f"member-{uuid4().hex[:8]}", name=f"W{index}")
            db.add(workspace)
            db.flush()
            db.add(
                WorkspaceMembership(
                    workspace_id=workspace.id, service_principal_id=principal.id, role_id=viewer
                )
            )
            access.append(
                WorkspaceAccess(
                    id=workspace.id, slug=workspace.slug, name=workspace.name, role="viewer"
                )
            )
        db.commit()
    return principal.model_copy(
        update={"workspaces": access, "active_workspace": None, "context_required": count > 1}
    )
