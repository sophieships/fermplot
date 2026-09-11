"""Delegated credential format, route inventory completeness and resource ceilings."""

from __future__ import annotations

import asyncio
import hashlib
import re
from pathlib import Path
from types import SimpleNamespace
from typing import get_args
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.api.endpoints.api_tokens import MANAGEMENT_ROLE, require_agent_access
from app.core import delegated_policy
from app.core.authorization import WORKSPACE_ROLE_LEVEL, get_authorization_context
from app.core.delegated_credentials import (
    SECRET_PATTERN,
    fingerprint_of,
    issue_secret,
    looks_delegated,
    resource_denied_error,
    restrict_delegated_resources,
    secret_digest,
)
from app.core.delegated_policy import (
    ALLOWED_OPERATIONS,
    CLASSIFIED_OPERATIONS,
    DENIED_OPERATIONS,
    allowance_for,
    enforce_delegated_policy,
    granted_operations,
    presented_delegated_secret,
    resolve_delegated_request,
    selects_delegated_authentication,
)
from app.core.rate_limit import _request_budget_key, budget_identity
from app.main import app
from app.middleware.delegated_policy import DelegatedPolicyMiddleware
from app.models.domain import DelegatedScope, Experiment, Measurement, Run
from app.schemas.auth import DelegatedGrant, Principal, WorkspaceAccess
from app.schemas.delegated_credentials import (
    DelegatedCredentialCreate,
    DelegatedCredentialSummary,
    DelegatedRoleCeilingName,
    DelegatedScopeName,
)

from fastapi.routing import APIRoute

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_PATH = REPO_ROOT / "docs" / "contracts" / "delegated-credentials.md"
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}
EXPIRY = "2026-12-01T00:00:00Z"
UNGUARDED_PATHS = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}
CREDENTIAL_MANAGEMENT = (
    "GET /api/api-tokens",
    "POST /api/api-tokens",
    "POST /api/api-tokens/{token_id}/revoke",
)
CAPABILITY_UNAVAILABLE = {"code": "capability_unavailable", "capability": "agent_access"}


def _operations() -> set[str]:
    return {
        f"{method.upper()} {path}"
        for path, path_item in app.openapi()["paths"].items()
        for method in path_item
        if method in HTTP_METHODS
    }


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


def _request(headers: dict[str, str]) -> MagicMock:
    return MagicMock(headers=headers, state=SimpleNamespace())


def _dependency_calls(dependant) -> set:
    calls = set()
    for sub in dependant.dependencies:
        calls.add(sub.call)
        calls |= _dependency_calls(sub)
    return calls


def test_every_openapi_operation_has_a_delegation_classification():
    operations = _operations()

    assert operations == CLASSIFIED_OPERATIONS
    assert not (set(ALLOWED_OPERATIONS) & DENIED_OPERATIONS)


def test_only_the_documentation_routes_escape_the_openapi_inventory():
    unguarded = {route.path for route in app.routes if not isinstance(route, APIRoute)}

    assert unguarded == UNGUARDED_PATHS


def test_every_api_route_runs_the_delegated_guard():
    routes = [route for route in app.routes if isinstance(route, APIRoute)]

    assert len(routes) == len(CLASSIFIED_OPERATIONS)
    for route in routes:
        assert enforce_delegated_policy in _dependency_calls(route.dependant), route.path


def test_an_unclassified_operation_is_denied_at_runtime():
    assert allowance_for("GET /api/not-a-route") is None


def test_the_contract_lists_exactly_the_allowed_operations():
    rows = re.findall(r"^\| `([A-Z]+ /[^`]*)` \|", CONTRACT_PATH.read_text(), flags=re.MULTILINE)

    assert set(rows) == set(ALLOWED_OPERATIONS)
    assert len(rows) == len(ALLOWED_OPERATIONS)


def test_credential_management_and_the_session_surface_are_never_delegated():
    for operation in (
        *CREDENTIAL_MANAGEMENT,
        "POST /api/auth/login",
        "POST /api/auth/refresh",
        "GET /api/auth/me",
    ):
        assert operation in DENIED_OPERATIONS


@pytest.fixture
def agent_access_off(monkeypatch):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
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


def test_every_credential_management_route_runs_the_agent_access_gate():
    routes = {
        f"{method} {route.path_format}": route
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }

    for operation in CREDENTIAL_MANAGEMENT:
        assert require_agent_access in _dependency_calls(routes[operation].dependant), operation


def test_credential_management_is_unavailable_to_a_scientist_while_agent_access_is_off(
    agent_access_off,
):
    app.dependency_overrides[get_authorization_context] = _scientist_session
    try:
        client = TestClient(app)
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
    finally:
        app.dependency_overrides.clear()

    for answered in (listed, minted, revoked):
        assert answered.status_code == 404, answered.text
        assert answered.json()["detail"] == CAPABILITY_UNAVAILABLE
        assert answered.headers["Cache-Control"] == "private, no-store"


def test_a_presented_secret_is_refused_before_the_credential_table_while_agent_access_is_off(
    agent_access_off,
):
    def no_lookup():
        raise AssertionError("the credential table was consulted")

    agent_access_off.setattr(delegated_policy, "SessionLocal", no_lookup)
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
    assert SECRET_PATTERN.match(first)
    assert len(first) == 46
    assert looks_delegated(first)
    assert not looks_delegated("eyJhbGciOiJIUzI1NiJ9.payload.signature")
    assert secret_digest(first) == hashlib.sha256(first.encode()).hexdigest()


def test_a_fingerprint_is_derived_from_the_digest_and_reveals_neither():
    digest = secret_digest(issue_secret())
    fingerprint = fingerprint_of(digest)

    assert len(fingerprint) == 16
    assert fingerprint == hashlib.sha256(digest.encode()).hexdigest()[:16]
    assert fingerprint not in digest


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

    assert reader == [
        "GET /api/artifact-kinds",
        "GET /api/capabilities",
        "GET /api/metrics",
        "GET /api/metrics/{code}",
        "GET /api/runs",
        "GET /api/runs/{run_id}",
        "POST /api/scientific-queries",
        "POST /api/scientific-queries/estimate",
    ]
    assert "GET /api/experiments" in studies
    assert "GET /api/experiments" not in fixed
    assert set(fixed) == set(reader)
    assert granted_operations(frozenset(), "workspace") == [
        "GET /api/artifact-kinds",
        "GET /api/capabilities",
    ]


def test_a_workspace_credential_leaves_a_scoped_query_untouched():
    query = MagicMock()

    assert restrict_delegated_resources(query, Run.workspace_id, _principal(_grant())) is query


def test_a_session_principal_leaves_a_scoped_query_untouched():
    query = MagicMock()

    assert restrict_delegated_resources(query, Run.workspace_id, _principal(None)) is query


def test_a_fixed_run_credential_narrows_a_run_owned_model_by_lineage():
    run_id, excluded_run_id = uuid4(), uuid4()
    granted_id, excluded_id = uuid4(), uuid4()
    principal = _principal(_grant(resource_mode="runs", run_ids={run_id}))
    engine = create_engine("sqlite://")
    try:
        with Session(engine) as db:
            db.execute(text("CREATE TABLE measurements (id CHAR(32), run_id CHAR(32))"))
            db.execute(
                text("INSERT INTO measurements (id, run_id) VALUES (:id, :run_id)"),
                [
                    {"id": granted_id.hex, "run_id": run_id.hex},
                    {"id": excluded_id.hex, "run_id": excluded_run_id.hex},
                ],
            )
            assert {row.id for row in db.query(Measurement.id)} == {granted_id, excluded_id}
            restricted = restrict_delegated_resources(
                db.query(Measurement.id), Measurement.workspace_id, principal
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


def test_one_budget_covers_a_human_and_every_credential_that_human_holds():
    principal_id = uuid4()
    from_session = _request({})
    from_session.state.budget_identity = budget_identity(principal_id)
    from_credential = _request({})
    from_credential.state.budget_identity = budget_identity(principal_id)
    other = _request({})
    other.state.budget_identity = budget_identity(uuid4())

    assert _request_budget_key(from_session) == _request_budget_key(from_credential)
    assert _request_budget_key(from_session) != _request_budget_key(other)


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


def test_a_workspace_grant_refuses_a_run_list():
    with pytest.raises(ValidationError, match="run_ids belong only to a fixed-run credential"):
        DelegatedCredentialCreate(**_create_body(run_ids=[uuid4()]))


@pytest.mark.parametrize(
    "run_ids",
    [[], [UUID(f"00000000-0000-0000-0000-{index:012d}") for index in range(13)]],
)
def test_a_fixed_run_grant_needs_between_one_and_twelve_runs(run_ids):
    with pytest.raises(ValidationError):
        DelegatedCredentialCreate(**_create_body(resource_mode="runs", run_ids=run_ids))


def test_a_fixed_run_grant_refuses_a_repeated_run():
    run_id = uuid4()

    with pytest.raises(ValidationError, match="distinct run_ids"):
        DelegatedCredentialCreate(
            **_create_body(resource_mode="runs", run_ids=[run_id, run_id])
        )


def test_the_draft_scope_needs_at_least_a_technician_ceiling():
    with pytest.raises(ValidationError, match="draft scope requires"):
        DelegatedCredentialCreate(
            **_create_body(scopes=["data:read", "artifacts:draft"], role_ceiling="viewer")
        )

    granted = DelegatedCredentialCreate(
        **_create_body(scopes=["data:read", "artifacts:draft"], role_ceiling="technician")
    )
    assert "artifacts:draft" in granted.scopes


def test_a_repeated_scope_is_refused():
    with pytest.raises(ValidationError, match="scopes must be unique"):
        DelegatedCredentialCreate(**_create_body(scopes=["data:read", "data:read"]))


@pytest.mark.parametrize("days", [0, 91])
def test_the_requested_lifetime_stays_within_ninety_days(days):
    with pytest.raises(ValidationError):
        DelegatedCredentialCreate(**_create_body(expires_in_days=days))


def test_no_admin_ceiling_can_be_requested():
    with pytest.raises(ValidationError):
        DelegatedCredentialCreate(**_create_body(role_ceiling="admin"))


def test_the_settings_dto_exposes_exactly_the_public_credential_fields():
    fields = set(DelegatedCredentialSummary.model_fields)

    assert fields == {
        "id",
        "name",
        "fingerprint",
        "workspace_id",
        "role_ceiling",
        "resource_mode",
        "scopes",
        "run_ids",
        "includes_future_study_runs",
        "status",
        "issued_at",
        "expires_at",
        "revoked_at",
        "last_used_at",
    }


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


def test_no_ceiling_a_credential_can_carry_exceeds_the_role_that_may_mint_one():
    """Every credential role ceiling is within the role required to manage credentials."""
    ceilings = {WORKSPACE_ROLE_LEVEL[name] for name in get_args(DelegatedRoleCeilingName)}

    assert max(ceilings) == WORKSPACE_ROLE_LEVEL[MANAGEMENT_ROLE]
