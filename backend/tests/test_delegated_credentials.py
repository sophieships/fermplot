"""Delegated credential format, the allowed-operation contract and resource ceilings."""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace
from typing import get_args
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException, Request
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.auth import (
    issue_secret,
    looks_delegated,
    presented_delegated_secret,
    resolve_delegated_request,
    resource_denied_error,
    restrict_delegated_resources,
    selects_delegated_authentication,
)
from app.core.delegated_inventory import ALLOWED_OPERATIONS, allowance_for, granted_operations
from app.core.rate_limit import _request_budget_key
from app.main import app
from app.middleware.delegated_policy import DelegatedPolicyMiddleware
from app.models.domain import DelegatedScope, Experiment, MeasurementChannel, Run
from app.schemas.auth import DelegatedGrant, Principal, WorkspaceAccess
from app.schemas.delegated_credentials import (
    DelegatedCredentialCreate,
    DelegatedScopeName,
)

EXPIRY = "2026-12-01T00:00:00Z"
CAPABILITY_UNAVAILABLE = {"code": "capability_unavailable", "capability": "agent_access"}


def _grant(
    *,
    scopes: set[str] | None = None,
    resource_mode: str = "workspace",
    run_ids: set | None = None,
) -> DelegatedGrant:
    return DelegatedGrant(
        credential_id=uuid4(),
        fingerprint="0123456789abcdef",
        workspace_id=uuid4(),
        role_ceiling="viewer",
        resource_mode=resource_mode,
        scopes=frozenset(scopes or {"data:read"}),
        run_ids=frozenset(run_ids or set()),
        expires_at=EXPIRY,
    )


def _principal(grant: DelegatedGrant | None) -> Principal:
    return Principal(
        id=uuid4(),
        display_name="Agent bearer",
        principal_type="user",
        roles=[],
        credential_type="delegated" if grant else None,
        delegated=grant,
    )


def test_an_unclassified_operation_is_denied_at_runtime():
    assert allowance_for("GET /api/not-a-route") is None


@pytest.fixture
def agent_access_off(monkeypatch):
    monkeypatch.delenv("FEATURE_AGENT_ACCESS_ENABLED", raising=False)
    return monkeypatch


def _scientist_session() -> Principal:
    return Principal(
        id=uuid4(),
        display_name="Scientist",
        principal_type="user",
        roles=[],
        credential_type="session",
        active_workspace=WorkspaceAccess(id=uuid4(), slug="lab", name="Lab", role="scientist"),
    )


def test_credential_management_is_unavailable_to_a_scientist_while_agent_access_is_off(
    agent_access_off, api_client
):
    client = api_client(authorization=_scientist_session(), lifespan=False)
    listed = client.get("/api/api-tokens")
    minted = client.post(
        "/api/api-tokens",
        headers={"Idempotency-Key": str(uuid4())},
        json={
            "name": "local agent",
            "scopes": ["data:read"],
            "role_ceiling": "viewer",
            "resource_mode": "workspace",
        },
    )
    revoked = client.post(f"/api/api-tokens/{uuid4()}/revoke")

    for answered in (listed, minted, revoked):
        assert answered.status_code == 404, answered.text
        assert answered.json()["detail"] == CAPABILITY_UNAVAILABLE
        assert answered.headers["Cache-Control"] == "private, no-store"


def test_a_presented_secret_is_refused_before_the_credential_table_while_agent_access_is_off(
    agent_access_off,
):
    def no_lookup():
        raise AssertionError("the credential table was consulted")

    agent_access_off.setattr("app.auth.delegated_policy.SessionLocal", no_lookup)
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/runs",
            "headers": [(b"authorization", b"Bearer fp_" + b"a" * 43)],
            "query_string": b"",
            "app": app,
            "client": ("127.0.0.1", 5000),
            "state": {},
        }
    )

    with pytest.raises(HTTPException) as refused:
        resolve_delegated_request(request)

    assert refused.value.status_code == 401
    assert refused.value.detail == {"code": "invalid_token"}
    assert refused.value.headers == {
        "WWW-Authenticate": "Bearer",
        "Cache-Control": "private, no-store",
    }


def test_a_secret_is_prefixed_random_and_stored_only_as_a_digest():
    first = issue_secret()
    second = issue_secret()

    assert first != second
    assert re.fullmatch(r"fp_[A-Za-z0-9_-]{43}", first)
    assert len(first) == 46
    assert looks_delegated(first)
    assert not looks_delegated("eyJhbGciOiJIUzI1NiJ9.payload.signature")


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({}, None),
        ({"Authorization": "Bearer eyJhbGci.payload.signature"}, None),
        ({"X-API-Key": "legacy-service-key"}, None),
        ({"Authorization": "Bearer fp_" + "a" * 43}, "fp_" + "a" * 43),
        ({"X-API-Key": "fp_" + "b" * 43}, "fp_" + "b" * 43),
        (
            {"Authorization": "Bearer fp_" + "c" * 43, "X-API-Key": "fp_" + "c" * 43},
            "fp_" + "c" * 43,
        ),
    ],
)
def test_credential_selection_reads_both_headers(headers, expected):
    assert selects_delegated_authentication(headers) is (expected is not None)
    if expected is not None:
        assert presented_delegated_secret(headers) == expected


@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer fp_" + "a" * 43, "X-API-Key": "fp_" + "b" * 43},
        {"Authorization": "Bearer fp_" + "a" * 43, "X-API-Key": "legacy-service-key"},
        {"Authorization": "Bearer eyJhbGci.payload.sig", "X-API-Key": "fp_" + "b" * 43},
    ],
)
def test_differing_credential_headers_share_the_one_refusal(headers):
    with pytest.raises(HTTPException) as error:
        presented_delegated_secret(headers)

    assert error.value.status_code == 401
    assert error.value.detail == {"code": "invalid_token"}
    assert error.value.headers["Cache-Control"] == "private, no-store"


def test_granted_operations_intersect_scopes_and_resource_mode():
    reader = granted_operations(frozenset({"data:read"}), "workspace")
    studies = granted_operations(frozenset({"data:read", "experiments:read"}), "workspace")
    fixed = granted_operations(frozenset({"data:read", "experiments:read"}), "runs")
    workspace_export = granted_operations(frozenset({"export:read"}), "workspace")
    fixed_export = granted_operations(frozenset({"export:read"}), "runs")

    assert reader == [
        "GET /api/artifact-kinds",
        "GET /api/capabilities",
        "GET /api/event-kinds",
        "GET /api/metrics",
        "GET /api/metrics/{code}",
        "GET /api/operation-modes",
        "GET /api/organisms",
        "GET /api/organisms/{organism_code}",
        "GET /api/organisms/{organism_code}/dry-weight-factors",
        "GET /api/runs",
        "GET /api/runs/{run_id}",
        "GET /api/species",
        "POST /api/scientific-queries",
        "POST /api/scientific-queries/estimate",
    ]
    assert "GET /api/experiments" in studies
    assert "GET /api/experiments" not in fixed
    assert set(fixed) == set(reader)
    assert "GET /api/runs/{run_id}/export" in workspace_export
    assert "GET /api/workspace-export" in workspace_export
    assert "GET /api/runs/{run_id}/export" in fixed_export
    assert "GET /api/workspace-export" not in fixed_export
    assert granted_operations(frozenset(), "workspace") == [
        "GET /api/artifact-kinds",
        "GET /api/capabilities",
    ]


@pytest.mark.parametrize(
    "grant",
    [pytest.param(_grant(), id="workspace_credential"), pytest.param(None, id="session_principal")],
)
def test_a_workspace_wide_caller_leaves_a_scoped_query_untouched(grant):
    query = MagicMock()

    assert restrict_delegated_resources(query, Run.workspace_id, _principal(grant)) is query


def test_an_unknown_resource_mode_denies_even_a_run_query():
    grant = _grant().model_copy(update={"resource_mode": "unknown"})

    with pytest.raises(HTTPException) as error:
        restrict_delegated_resources(MagicMock(), Run.workspace_id, _principal(grant))

    assert error.value.status_code == 403
    assert error.value.detail == {"code": "delegated_resource_denied"}


def test_a_fixed_run_credential_narrows_a_run_owned_model_by_lineage():
    run_id, excluded_run_id = uuid4(), uuid4()
    granted_id, excluded_id = uuid4(), uuid4()
    principal = _principal(_grant(resource_mode="runs", run_ids={run_id}))
    engine = create_engine("sqlite://")
    try:
        with Session(engine) as db:
            db.execute(text("CREATE TABLE measurement_channels (id CHAR(32), run_id CHAR(32))"))
            db.execute(
                text("INSERT INTO measurement_channels (id, run_id) VALUES (:id, :run_id)"),
                [
                    {"id": granted_id.hex, "run_id": run_id.hex},
                    {"id": excluded_id.hex, "run_id": excluded_run_id.hex},
                ],
            )
            assert {row.id for row in db.query(MeasurementChannel.id)} == {granted_id, excluded_id}
            restricted = restrict_delegated_resources(
                db.query(MeasurementChannel.id), MeasurementChannel.workspace_id, principal
            )
            assert [row.id for row in restricted] == [granted_id]
    finally:
        engine.dispose()


def test_a_fixed_run_credential_refuses_a_model_with_no_run_lineage():
    principal = _principal(_grant(resource_mode="runs", run_ids={uuid4()}))

    with pytest.raises(HTTPException) as error:
        restrict_delegated_resources(MagicMock(), Experiment.workspace_id, principal)

    assert error.value.status_code == 403
    assert error.value.detail == {"code": "delegated_resource_denied"}
    assert error.value.detail == resource_denied_error().detail


def test_an_unauthenticated_request_still_charges_its_peer_address():
    request = MagicMock(headers={"X-Real-IP": "203.0.113.7"}, state=SimpleNamespace())

    assert _request_budget_key(request) == "203.0.113.7"


def _create_body(**overrides) -> dict:
    return {
        "name": "local agent",
        "scopes": ["data:read"],
        "role_ceiling": "viewer",
        "resource_mode": "workspace",
        **overrides,
    }


@pytest.mark.parametrize(
    "overrides,diagnostic",
    [
        ({"run_ids": [UUID(int=1)]}, "run_ids belong only to a fixed-run credential"),
        ({"resource_mode": "runs", "run_ids": []}, "distinct run_ids"),
        ({"resource_mode": "runs", "run_ids": [UUID(int=index) for index in range(13)]}, "run_ids"),
        ({"resource_mode": "runs", "run_ids": [UUID(int=1), UUID(int=1)]}, "distinct run_ids"),
        ({"scopes": ["data:read", "data:read"]}, "scopes must be unique"),
        ({"expires_in_days": 0}, "expires_in_days"),
        ({"expires_in_days": 91}, "expires_in_days"),
        ({"role_ceiling": "admin"}, "role_ceiling"),
        (
            {"scopes": ["data:read", "artifacts:draft"], "role_ceiling": "viewer"},
            "draft scope requires",
        ),
        ({"scopes": ["experiments:draft"], "role_ceiling": "technician"}, "requires a scientist"),
        ({"scopes": ["experiments:draft"], "role_ceiling": "viewer"}, "requires a scientist"),
    ],
)
def test_credential_requests_refuse_grants_outside_the_contract(overrides, diagnostic):
    with pytest.raises(ValidationError, match=diagnostic):
        DelegatedCredentialCreate(**_create_body(**overrides))


def test_a_technician_ceiling_can_request_the_draft_scope():
    granted = DelegatedCredentialCreate(
        **_create_body(scopes=["data:read", "artifacts:draft"], role_ceiling="technician")
    )
    assert "artifacts:draft" in granted.scopes


def test_a_scientist_ceiling_can_request_the_study_draft_scope():
    granted = DelegatedCredentialCreate(
        **_create_body(scopes=["experiments:draft"], role_ceiling="scientist")
    )
    assert granted.scopes == ["experiments:draft"]


def test_a_scientist_ceiling_can_request_all_seven_scopes_including_export_read():
    all_scopes = [scope.value for scope in DelegatedScope]
    granted = DelegatedCredentialCreate(**_create_body(scopes=all_scopes, role_ceiling="scientist"))
    assert set(granted.scopes) == set(all_scopes)
    assert "export:read" in granted.scopes


def test_the_scope_vocabulary_is_exactly_what_an_operation_grants():
    opened = {scope for allowance in ALLOWED_OPERATIONS.values() for scope in allowance.scopes}

    assert {member.value for member in DelegatedScope} == opened
    assert set(get_args(DelegatedScopeName)) == opened


def test_a_websocket_presenting_a_delegated_bearer_is_closed_before_the_application():
    """No websocket route exists; the edge refuses the scope rather than trusting that."""
    reached: list[dict] = []
    sent: list[dict] = []

    async def unreachable(scope, receive, send):
        reached.append(scope)

    async def send(message):
        sent.append(message)

    async def receive():
        return {"type": "websocket.connect"}

    scope = {
        "type": "websocket",
        "app": app,
        "path": "/ws",
        "headers": [(b"authorization", b"Bearer fp_" + b"a" * 43)],
    }
    asyncio.run(DelegatedPolicyMiddleware(unreachable)(scope, receive, send))

    assert sent == [{"type": "websocket.close", "code": 1008}]
    assert reached == []


def test_a_websocket_presenting_no_delegated_bearer_reaches_the_application():
    reached: list[dict] = []

    async def reachable(scope, receive, send):
        reached.append(scope)

    async def send(message):
        raise AssertionError("the middleware answered a scope it should have passed on")

    async def receive():
        return {"type": "websocket.connect"}

    scope = {"type": "websocket", "app": app, "path": "/ws", "headers": []}
    asyncio.run(DelegatedPolicyMiddleware(reachable)(scope, receive, send))

    assert reached == [scope]
