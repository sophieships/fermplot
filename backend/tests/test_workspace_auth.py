"""Workspace principal context, development persona, and seed coverage."""

from __future__ import annotations

from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.auth import (
    DEV_PRINCIPAL_ID,
    dev_persona_selection_enabled,
    get_current_actor,
    require_auth,
    resolve_workspace_context,
)
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
    DEVELOPER_USER_ID,
    WORKSPACE_ADMIN_USER_ID,
)
from app.models.domain import (
    Role,
    ServicePrincipal,
    User,
    UserRole,
    Workspace,
    WorkspaceMembership,
)
from app.schemas.auth import Principal


def _request(persona: str | None = None):
    return MagicMock(
        headers={"X-Dev-Persona": persona} if persona is not None else {},
        cookies={},
        client=MagicMock(host="127.0.0.1"),
    )


def _principal(*, registered: bool = True) -> Principal:
    return Principal(
        id=uuid4(),
        display_name="Test Principal",
        principal_type="user",
        roles=[],
        registered=registered,
    )


def _workspace(workspace_id: UUID, name: str) -> Workspace:
    return Workspace(
        id=workspace_id,
        slug=name.lower().replace(" ", "-"),
        name=name,
        status="active",
    )


def _context_db(rows: list[tuple[Workspace, str]]) -> MagicMock:
    db = MagicMock()
    query = MagicMock()
    result = query.join.return_value.join.return_value.filter.return_value.order_by.return_value
    result.all.return_value = rows
    db.query.return_value = query
    return db


def _dev_db(user: User, platform_roles: list[str] | None = None) -> MagicMock:
    db = MagicMock()
    user_query = MagicMock()
    user_query.filter.return_value.first.return_value = user
    role_query = MagicMock()
    role_query.join.return_value.filter.return_value.order_by.return_value.all.return_value = [
        (role_name,) for role_name in (platform_roles or [])
    ]
    db.query.side_effect = [user_query, role_query]
    return db


@pytest.mark.parametrize(
    ("env", "auth_mode", "enforcement", "expected"),
    [
        ("development", "disabled", "true", True),
        ("development", "disabled", "false", False),
        ("development", "api_key", "true", False),
        ("production", "disabled", "true", False),
    ],
)
def test_dev_persona_selection_requires_all_rollout_gates(
    monkeypatch: pytest.MonkeyPatch,
    env: str,
    auth_mode: str,
    enforcement: str,
    expected: bool,
):
    monkeypatch.setenv("ENV", env)
    monkeypatch.setenv("AUTH_MODE", auth_mode)
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", enforcement)

    assert dev_persona_selection_enabled() is expected


@pytest.mark.asyncio
@pytest.mark.parametrize("dependency", [require_auth, get_current_actor])
async def test_auth_dependencies_resolve_the_same_seeded_persona(
    monkeypatch: pytest.MonkeyPatch,
    dependency,
):
    user = User(
        id=COMPANY_SCIENTIST_USER_ID,
        email="company-scientist@fermplot.local",
        display_name="Company Scientist",
        is_active=True,
    )
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")

    principal = await dependency(
        request=_request("company-scientist"),
        x_api_key=None,
        authorization=None,
        db=_dev_db(user),
    )

    assert principal.id == COMPANY_SCIENTIST_USER_ID
    assert principal.id != DEV_PRINCIPAL_ID
    assert principal.email == "company-scientist@fermplot.local"
    assert principal.principal_type == "user"


@pytest.mark.asyncio
async def test_disabled_auth_defaults_to_developer_persona(
    monkeypatch: pytest.MonkeyPatch,
):
    user = User(
        id=DEVELOPER_USER_ID,
        email="developer@fermplot.local",
        display_name="Developer",
        is_active=True,
    )
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")

    principal = await require_auth(
        request=_request(),
        x_api_key=None,
        authorization=None,
        db=_dev_db(user),
    )

    assert principal.id == DEVELOPER_USER_ID


@pytest.mark.asyncio
async def test_invalid_dev_persona_is_rejected(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")

    with pytest.raises(HTTPException) as exc_info:
        await require_auth(
            request=_request("not-a-persona"),
            x_api_key=None,
            authorization=None,
            db=MagicMock(),
        )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == {"code": "invalid_dev_persona"}


def test_single_membership_becomes_default_context():
    workspace = _workspace(DEVELOPMENT_SANDBOX_ID, "Development Sandbox")

    context = resolve_workspace_context(
        _context_db([(workspace, "scientist")]),
        _principal(),
        None,
    )

    assert context.context_required is False
    assert context.active_workspace is not None
    assert context.active_workspace.id == DEVELOPMENT_SANDBOX_ID
    assert context.active_workspace.role == "scientist"


def test_multiple_memberships_require_explicit_context():
    sandbox = _workspace(DEVELOPMENT_SANDBOX_ID, "Development Sandbox")
    company = _workspace(COMPANY_HISTORY_ID, "Fictional Company History")

    context = resolve_workspace_context(
        _context_db([(sandbox, "admin"), (company, "admin")]),
        _principal(),
        None,
    )

    assert context.context_required is True
    assert context.active_workspace is None
    assert {workspace.id for workspace in context.workspaces} == {
        DEVELOPMENT_SANDBOX_ID,
        COMPANY_HISTORY_ID,
    }


def test_explicit_active_membership_selects_context():
    sandbox = _workspace(DEVELOPMENT_SANDBOX_ID, "Development Sandbox")
    company = _workspace(COMPANY_HISTORY_ID, "Fictional Company History")

    context = resolve_workspace_context(
        _context_db([(sandbox, "admin"), (company, "admin")]),
        _principal(),
        str(COMPANY_HISTORY_ID),
    )

    assert context.context_required is False
    assert context.active_workspace is not None
    assert context.active_workspace.id == COMPANY_HISTORY_ID


@pytest.mark.parametrize("raw_workspace_id", ["not-a-uuid", "", "1234"])
def test_malformed_workspace_selector_returns_422(raw_workspace_id: str):
    with pytest.raises(HTTPException) as exc_info:
        resolve_workspace_context(
            _context_db([]),
            _principal(),
            raw_workspace_id,
        )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == {"code": "invalid_workspace_id"}


def test_unknown_or_unavailable_workspace_returns_generic_404():
    with pytest.raises(HTTPException) as exc_info:
        resolve_workspace_context(
            _context_db([]),
            _principal(),
            str(uuid4()),
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == {"code": "workspace_not_found"}


def test_unregistered_legacy_principal_has_no_workspace_access():
    db = MagicMock()

    context = resolve_workspace_context(db, _principal(registered=False), None)

    assert context.workspaces == []
    assert context.active_workspace is None
    db.query.assert_not_called()


@pytest.mark.integration
def test_development_seeds_are_idempotent_and_role_scoped(guarded_database):
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            seed_development(db)

            users = db.scalars(
                select(User).where(
                    User.id.in_(
                        [
                            DEVELOPER_USER_ID,
                            COMPANY_SCIENTIST_USER_ID,
                            WORKSPACE_ADMIN_USER_ID,
                        ]
                    )
                )
            ).all()
            workspaces = db.scalars(
                select(Workspace).where(
                    Workspace.id.in_([DEVELOPMENT_SANDBOX_ID, COMPANY_HISTORY_ID])
                )
            ).all()
            memberships = db.scalars(
                select(WorkspaceMembership).where(
                    WorkspaceMembership.user_id.in_([user.id for user in users])
                )
            ).all()
            admin_role_id = db.scalar(select(Role.id).where(Role.name == "admin"))
            platform_admin = db.scalar(
                select(UserRole).where(
                    UserRole.user_id == WORKSPACE_ADMIN_USER_ID,
                    UserRole.role_id == admin_role_id,
                )
            )

        assert len(users) == 3
        assert len(workspaces) == 2
        assert len(memberships) == 4
        assert platform_admin is not None
    finally:
        engine.dispose()


@pytest.mark.integration
def test_real_membership_query_hides_inactive_and_archived_workspaces(guarded_database):
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            principal = Principal(
                id=DEVELOPER_USER_ID,
                display_name="Developer",
                principal_type="user",
                roles=[],
            )
            membership = db.scalar(
                select(WorkspaceMembership).where(
                    WorkspaceMembership.user_id == DEVELOPER_USER_ID
                )
            )
            assert membership is not None
            membership.is_active = False
            db.commit()

            with pytest.raises(HTTPException) as inactive_error:
                resolve_workspace_context(
                    db,
                    principal,
                    str(DEVELOPMENT_SANDBOX_ID),
                )
            assert inactive_error.value.status_code == 404

            membership.is_active = True
            workspace = db.get(Workspace, DEVELOPMENT_SANDBOX_ID)
            assert workspace is not None
            workspace.status = "archived"
            db.commit()

            with pytest.raises(HTTPException) as archived_error:
                resolve_workspace_context(
                    db,
                    principal,
                    str(DEVELOPMENT_SANDBOX_ID),
                )
            assert archived_error.value.status_code == 404
    finally:
        engine.dispose()


@pytest.mark.integration
def test_registered_service_principal_receives_workspace_context(guarded_database):
    engine = create_engine(guarded_database.database_url)
    service_id = uuid4()
    try:
        with Session(engine) as db:
            seed_development(db)
            scientist_role_id = db.scalar(select(Role.id).where(Role.name == "scientist"))
            service = ServicePrincipal(
                id=service_id,
                name="Test Automation",
                api_key_hash="f" * 64,
                is_active=True,
            )
            db.add(service)
            db.add(
                WorkspaceMembership(
                    workspace_id=COMPANY_HISTORY_ID,
                    role_id=scientist_role_id,
                    service_principal_id=service_id,
                )
            )
            db.commit()

            context = resolve_workspace_context(
                db,
                Principal.from_service_principal(service, []),
                None,
            )

        assert context.email is None
        assert context.active_workspace is not None
        assert context.active_workspace.id == COMPANY_HISTORY_ID
    finally:
        engine.dispose()
