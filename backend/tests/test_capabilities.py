"""Default-off feature admission and effective live workspace discovery."""

from typing import get_args

import pytest
from fastapi.testclient import TestClient

from app.core.capabilities import configured_capabilities, session_capabilities
from app.main import app
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.capabilities import CapabilityState, SwitchableCapability


@pytest.fixture
def configured(monkeypatch):
    for name in get_args(SwitchableCapability):
        monkeypatch.delenv(f"FEATURE_{name.upper()}_ENABLED", raising=False)
    return monkeypatch


def test_core_operations_are_available_with_default_flags(configured, principal_factory):
    result = session_capabilities(
        principal_factory(
            "scientist",
            display_name="Capability test",
            principal_type="user",
            workspace_slug="test",
            workspace_name="Test",
        )
    )
    assert "experiments.create" in result.capabilities["planning"].operations
    assert "responses.write" in result.capabilities["responses"].operations
    for name in ("artifacts", "reports", "agent_access"):
        assert result.capabilities[name].enabled is False
    assert result.limits["planning.home_runs"] == 500


@pytest.mark.parametrize(
    "role,can_write,can_archive",
    [
        ("viewer", False, False),
        ("technician", False, False),
        ("scientist", True, False),
        ("admin", True, True),
    ],
)
def test_operations_follow_workspace_role_not_platform_role(
    configured, role, can_write, can_archive, principal_factory
):
    result = session_capabilities(
        principal_factory(
            role,
            display_name="Capability test",
            principal_type="user",
            workspace_slug="test",
            workspace_name="Test",
        )
    )
    assert result.capabilities["planning"].enabled is True
    operations = result.capabilities["planning"].operations
    assert ("experiments.create" in operations) is can_write
    assert ("experiments.archive" in operations) is can_archive
    responses = result.capabilities["responses"].operations
    assert "responses.read" in responses
    assert ("responses.write" in responses) is can_write


@pytest.mark.parametrize(
    "role,expected",
    [
        ("viewer", ["experiments.export", "experiments.read"]),
        (
            "technician",
            ["experiments.export", "experiments.read", "experiments.upload_destination"],
        ),
        (
            "scientist",
            [
                "experiments.create",
                "experiments.export",
                "experiments.read",
                "experiments.upload_destination",
            ],
        ),
        (
            "admin",
            [
                "experiments.archive",
                "experiments.create",
                "experiments.export",
                "experiments.read",
                "experiments.upload_destination",
            ],
        ),
        ("owner", []),
        (None, []),
    ],
)
def test_each_role_reaches_exactly_the_floors_at_or_below_it(
    configured, role, expected, principal_factory
):
    operations = (
        session_capabilities(
            principal_factory(
                role,
                display_name="Capability test",
                principal_type="user",
                workspace_slug="test",
                workspace_name="Test",
            )
        )
        .capabilities["planning"]
        .operations
    )
    sampled = {
        "experiments.read",
        "experiments.export",
        "experiments.upload_destination",
        "experiments.create",
        "experiments.archive",
    }
    assert [operation for operation in operations if operation in sampled] == expected


def test_context_selection_withholds_operations_and_limits(configured, principal_factory):
    principal = principal_factory(
        "scientist",
        display_name="Capability test",
        principal_type="user",
        workspace_slug="test",
        workspace_name="Test",
    )
    principal.context_required = True
    result = session_capabilities(principal)
    assert result.workspace_id is None and result.context_required
    assert result.limits == {}
    assert not any(state.enabled or state.operations for state in result.capabilities.values())


@pytest.mark.parametrize(
    "role,operations",
    [
        ("viewer", ["agent_access.list", "agent_access.revoke"]),
        ("technician", ["agent_access.list", "agent_access.revoke"]),
        ("scientist", ["agent_access.list", "agent_access.mint", "agent_access.revoke"]),
    ],
)
def test_agent_access_projects_credential_management_only_once_enabled(
    configured, role, operations, principal_factory
):
    closed = session_capabilities(
        principal_factory(
            role,
            display_name="Capability test",
            principal_type="user",
            workspace_slug="test",
            workspace_name="Test",
        )
    ).capabilities["agent_access"]
    assert closed == CapabilityState(enabled=False, operations=[])
    configured.setenv("FEATURE_AGENT_ACCESS_ENABLED", "true")
    enabled = session_capabilities(
        principal_factory(
            role,
            display_name="Capability test",
            principal_type="user",
            workspace_slug="test",
            workspace_name="Test",
        )
    ).capabilities["agent_access"]
    assert enabled == CapabilityState(enabled=True, operations=operations)


def test_every_capability_can_be_enabled(configured):
    for name in get_args(SwitchableCapability):
        configured.setenv(f"FEATURE_{name.upper()}_ENABLED", "true")
    assert set(configured_capabilities().values()) == {True}
    with TestClient(app):
        pass


def test_invalid_enablement_refuses_startup(configured):
    configured.setenv("FEATURE_ARTIFACTS_ENABLED", "yes")
    with pytest.raises(RuntimeError):
        configured_capabilities()
    with pytest.raises(RuntimeError):
        with TestClient(app):
            pass


def test_discovery_is_current_and_not_cacheable(configured, api_client, principal_factory):
    principal = principal_factory(
        "scientist",
        display_name="Capability test",
        principal_type="user",
        workspace_slug="test",
        workspace_name="Test",
    )
    client = api_client(authorization=principal, lifespan=False)
    before = client.get("/api/capabilities")
    assert before.status_code == 200, before.text
    assert before.headers["cache-control"] == "private, no-store"
    configured.setenv("FEATURE_ARTIFACTS_ENABLED", "true")
    after = client.get("/api/capabilities")
    assert after.json()["capabilities"]["artifacts"]["enabled"] is True
    assert before.json()["schema_digest"] == after.json()["schema_digest"]


def test_capabilities_human_contract_fixture_matches_endpoint(configured, api_client):
    import json
    from pathlib import Path
    from uuid import UUID

    principal = Principal(
        id=UUID("aaaaaaaa-1111-4222-8333-444444444444"),
        display_name="Scientist",
        principal_type="user",
        roles=[],
        credential_type="session",
        active_workspace=WorkspaceAccess(
            id=UUID("bbbbbbbb-1111-4222-8333-444444444444"),
            slug="fixture",
            name="Fixture",
            role="scientist",
        ),
    )
    response = api_client(authorization=principal, lifespan=False).get("/api/capabilities")
    assert response.status_code == 200
    fixture = Path(__file__).resolve().parents[2] / "docs/contracts/fixtures/capabilities-v1.json"
    assert (
        fixture.read_bytes()
        == (json.dumps(response.json(), indent=2, sort_keys=True) + "\n").encode()
    )
