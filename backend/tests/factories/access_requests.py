"""Committed sign-up requests and the rows an access-request decision may write."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.db.database import SessionLocal
from app.models.domain import (
    AccessRequest,
    AuditLog,
    ScientificStorageBudget,
    User,
    UserRole,
    Workspace,
    WorkspaceMembership,
)
from app.schemas.auth import Principal
from tests.factories.platform_admins import commit_platform_admin

APPROVE = "/api/access-requests/{}/approve"
DECLINE = "/api/access-requests/{}/decline"


@pytest.fixture
def admin(requires_postgres) -> Principal:
    """Commit a human platform administrator with a live session."""
    return commit_platform_admin("Platform Admin", human=True)


@pytest.fixture
def admin_client(api_client, admin):
    """Return a client acting as ``admin``."""
    return api_client(principal=admin)


@pytest.fixture
def mail():
    """Capture the invite email instead of sending it."""
    with patch("app.core.mail.send_email", return_value=True) as send:
        yield send


def commit_access_request(
    *,
    email: str = "ada@example.com",
    organization: str | None = "Analytical Engines",
    status: str = "pending",
) -> UUID:
    """Commit one sign-up request and return its id."""
    with SessionLocal() as db:
        request = AccessRequest(
            id=uuid4(),
            email=email,
            display_name="Ada Lovelace",
            organization=organization,
            reason="Evaluating for our lab",
            status=status,
            created_at=datetime.now(timezone.utc),
        )
        db.add(request)
        db.commit()
        return request.id


def commit_workspace(slug: str, name: str) -> UUID:
    """Commit one active workspace and return its id."""
    with SessionLocal() as db:
        workspace = Workspace(id=uuid4(), slug=slug, name=name, status="active")
        db.add(workspace)
        db.commit()
        return workspace.id


@dataclass(frozen=True)
class DecisionState:
    """The request's decision columns and the row counts a decision can change."""

    request: tuple
    users: int
    workspaces: int
    memberships: int
    user_roles: int
    budgets: int
    audit_rows: int


def decision_state(request_id: UUID | None) -> DecisionState:
    """Read what a decision of ``request_id`` would change, in a fresh session."""
    with SessionLocal() as db:
        row = db.get(AccessRequest, request_id) if request_id is not None else None

        def count(model) -> int:
            return db.scalar(select(func.count()).select_from(model))

        return DecisionState(
            request=(
                (row.status, row.decided_by_user_id, row.user_id) if row is not None else ()
            ),
            users=count(User),
            workspaces=count(Workspace),
            memberships=count(WorkspaceMembership),
            user_roles=count(UserRole),
            budgets=count(ScientificStorageBudget),
            audit_rows=count(AuditLog),
        )
