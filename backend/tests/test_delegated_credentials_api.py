"""Delegated credential dispatch, denial, revocation and secret containment on PostgreSQL."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.authorization import assert_live_workspace_authority
from app.core.delegated_credentials import LOCK_TIMEOUT_MS
from app.core.delegated_inventory import ALLOWED_OPERATIONS
from app.core.delegated_policy import (
    resolve_delegated_request,
    selects_delegated_authentication,
)
from app.core.digests import sha256_hex, short_fingerprint
from app.core.rate_limit import _request_budget_key, budget_identity
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
    WORKSPACE_ADMIN_USER_ID,
)
from app.main import app
from app.mcp.client import ROUTES
from app.mcp.tools import TOOL_ROUTES
from app.models.domain import (
    AuditLog,
    Board,
    CommandReceipt,
    DelegatedCredential,
    DelegatedCredentialRun,
    DelegatedCredentialScope,
    DelegatedCredentialUsage,
    Job,
    Run,
)
from app.services import delegated_credentials as credential_service
from app.services.initiating_authority import restore_initiating_authority
from tests.database_synchronization import wait_for_blocked_session
from tests.delegated_fixtures import (
    ADMIN,
    FIRST_RUN,
    HUMAN,
    METRIC,
    METRIC_CODE,
    METRIC_UNIT,
    SANDBOX,
    SECOND_RUN,
    STUDY,
    _bearer,
    _mint,
    _sign_in,
    seed_credential,
)
from tests.delegated_fixtures import (
    delegated as delegated,
)
from tests.response_fixtures import skewed_application_clock

pytestmark = pytest.mark.integration

BODY_MARKER = "probe-body-marker"
MALFORMED_BODY = f'{{"name": "{BODY_MARKER}"'


def _series_query() -> dict:
    return {
        "kind": "series",
        "series_representation": "acquisition-v1",
        "run_ids": [str(FIRST_RUN)],
        "metric_ids": [str(METRIC)],
    }


def _markdown_spec() -> dict:
    return {
        "kind": "markdown:v1",
        "title": "Interpretation",
        "blocks": [{"type": "paragraph", "content": [{"type": "text", "value": "Higher titre."}]}],
    }


def _timeseries_spec() -> dict:
    return {"kind": "timeseries:v1", "title": "Titre over time", "query": _series_query()}


def _artifact_body() -> dict:
    return {"spec": _markdown_spec()}


def _template_body() -> dict:
    return {
        "bindings": {
            "run_ids": [str(FIRST_RUN), str(SECOND_RUN)],
            "metric_id": str(METRIC),
            "title": "Titre review",
            "narrative": "The treatment block ran higher.",
        }
    }


def _board_body() -> dict:
    return {"title": "Draft", "items": []}


def _study_body_with_missing_predecessor() -> dict:
    return {
        "name": "Drafted study",
        "experiment_type": "optimization",
        "predecessor_id": str(ABSENT),
    }


def _factor_body() -> dict:
    return {"factors": [{"name": "pH", "kind": "numeric", "dimensionless": True, "position": 1}]}


def _unit_body() -> dict:
    return {"units": [{"label": "Control", "sample_role": "control", "position": 1}]}


def _condition_body() -> dict:
    return {
        "assignments": [
            {
                "unit_id": str(ABSENT),
                "factor_id": str(ABSENT),
                "kind": "planned",
                "value_numeric": "7.0",
            }
        ]
    }


def _response_body() -> dict:
    return {
        "responses": [
            {
                "label": "Titer",
                "position": 1,
                "is_primary": True,
                "spec": {
                    "input": {"metric_id": str(METRIC), "source_kind": "measurements"},
                    "calculation": {"method": "max:v1"},
                    "output": {"unit_id": str(METRIC_UNIT), "dimensionless": False},
                },
            }
        ]
    }


ABSENT = UUID("00000000-0000-0000-0000-00000000dead")
TEMPLATE = "run-comparison:v2"
DRAFT_SCOPES = [
    "data:read",
    "experiments:read",
    "artifacts:read",
    "artifacts:draft",
    "templates:read",
]
EVERY_SCOPE = [*DRAFT_SCOPES, "experiments:draft"]


@dataclass(frozen=True)
class Probe:
    """One request that proves the guard admits an allowed operation to the endpoint."""

    method: str
    path: str
    status: int
    body: Callable[[], dict] | None = None
    keyed: bool = False
    viewer: bool = False


ALLOWED_REQUESTS = {
    "GET /api/capabilities": Probe("get", "/api/capabilities", 200),
    "GET /api/event-kinds": Probe("get", "/api/event-kinds", 200, viewer=True),
    "GET /api/metrics": Probe("get", "/api/metrics", 200),
    "GET /api/metrics/{code}": Probe("get", f"/api/metrics/{METRIC_CODE}", 200),
    "GET /api/operation-modes": Probe("get", "/api/operation-modes", 200, viewer=True),
    "GET /api/organisms": Probe("get", "/api/organisms", 200),
    "GET /api/organisms/{organism_code}": Probe("get", "/api/organisms/escherichia_coli", 200),
    "GET /api/organisms/{organism_code}/dry-weight-factors": Probe(
        "get", "/api/organisms/escherichia_coli/dry-weight-factors", 200
    ),
    "GET /api/runs": Probe("get", "/api/runs", 200),
    "GET /api/runs/{run_id}": Probe("get", f"/api/runs/{FIRST_RUN}", 200),
    "GET /api/species": Probe("get", "/api/species", 200),
    "POST /api/scientific-queries": Probe("post", "/api/scientific-queries", 200, _series_query),
    "POST /api/scientific-queries/estimate": Probe(
        "post", "/api/scientific-queries/estimate", 200, _series_query
    ),
    "GET /api/experiments": Probe("get", "/api/experiments", 200),
    "GET /api/experiments/{experiment_id}": Probe("get", f"/api/experiments/{STUDY}", 200),
    "GET /api/experiments/{experiment_id}/matrix": Probe(
        "get", f"/api/experiments/{STUDY}/matrix", 200
    ),
    "GET /api/experiments/{experiment_id}/summary": Probe(
        "get", f"/api/experiments/{STUDY}/summary", 200
    ),
    "GET /api/experiments/{experiment_id}/analysis-plan": Probe(
        "get", f"/api/experiments/{STUDY}/analysis-plan", 200
    ),
    "GET /api/experiments/{experiment_id}/factors": Probe(
        "get", f"/api/experiments/{STUDY}/factors", 200
    ),
    "GET /api/experiments/{experiment_id}/design-units": Probe(
        "get", f"/api/experiments/{STUDY}/design-units", 200
    ),
    "GET /api/experiments/{experiment_id}/conditions": Probe(
        "get", f"/api/experiments/{STUDY}/conditions", 200
    ),
    "GET /api/experiments/{experiment_id}/responses": Probe(
        "get", f"/api/experiments/{STUDY}/responses", 200
    ),
    "GET /api/experiments/{experiment_id}/treatments": Probe(
        "get", f"/api/experiments/{STUDY}/treatments", 200
    ),
    "POST /api/experiments": Probe(
        "post", "/api/experiments", 404, _study_body_with_missing_predecessor, keyed=True
    ),
    "PUT /api/experiments/{experiment_id}/analysis-plan": Probe(
        "put",
        f"/api/experiments/{ABSENT}/analysis-plan",
        404,
        lambda: {"document": {"schema_version": 1}},
        keyed=True,
    ),
    "PUT /api/experiments/{experiment_id}/factors": Probe(
        "put", f"/api/experiments/{ABSENT}/factors", 404, _factor_body, keyed=True
    ),
    "PUT /api/experiments/{experiment_id}/design-units": Probe(
        "put", f"/api/experiments/{ABSENT}/design-units", 404, _unit_body, keyed=True
    ),
    "PUT /api/experiments/{experiment_id}/conditions": Probe(
        "put", f"/api/experiments/{ABSENT}/conditions", 404, _condition_body, keyed=True
    ),
    "PUT /api/experiments/{experiment_id}/responses": Probe(
        "put", f"/api/experiments/{ABSENT}/responses", 404, _response_body, keyed=True
    ),
    "GET /api/artifact-kinds": Probe("get", "/api/artifact-kinds", 200),
    "GET /api/artifacts": Probe("get", "/api/artifacts", 200),
    "GET /api/artifacts/{artifact_id}": Probe("get", f"/api/artifacts/{ABSENT}", 404),
    "GET /api/artifacts/{artifact_id}/versions": Probe(
        "get", f"/api/artifacts/{ABSENT}/versions", 404
    ),
    "GET /api/artifact-materializations/{materialization_id}": Probe(
        "get", f"/api/artifact-materializations/{ABSENT}", 404
    ),
    "POST /api/artifacts/preview": Probe("post", "/api/artifacts/preview", 200, _artifact_body),
    "POST /api/artifacts": Probe("post", "/api/artifacts", 404, _artifact_body, keyed=True),
    "POST /api/artifacts/{artifact_id}/versions": Probe(
        "post", f"/api/artifacts/{ABSENT}/versions", 404, _artifact_body, keyed=True
    ),
    "POST /api/artifacts/{artifact_id}/refresh": Probe(
        "post", f"/api/artifacts/{ABSENT}/refresh", 404, dict, keyed=True
    ),
    "GET /api/boards": Probe("get", "/api/boards", 200),
    "GET /api/boards/{board_id}": Probe("get", f"/api/boards/{ABSENT}", 404),
    "POST /api/boards": Probe("post", "/api/boards", 404, _board_body, keyed=True),
    "PUT /api/boards/{board_id}": Probe(
        "put", f"/api/boards/{ABSENT}", 404, _board_body, keyed=True
    ),
    "GET /api/templates": Probe("get", "/api/templates", 200),
    "GET /api/templates/{key}": Probe("get", f"/api/templates/{TEMPLATE}", 200),
    "POST /api/templates/{key}/preview": Probe(
        "post", f"/api/templates/{TEMPLATE}/preview", 200, _template_body
    ),
    "POST /api/templates/{key}/instantiate": Probe(
        "post", f"/api/templates/{TEMPLATE}/instantiate", 404, _template_body, keyed=True
    ),
}

# Workspace authority is resolved before dispatch; the full route-wiring sweep remains separate.
WORKSPACE_GUARD_OPERATIONS = [
    "GET /api/runs",
    "POST /api/artifacts",
    "GET /api/artifacts/{artifact_id}",
]

DELEGATED_REFUSALS = {
    "invalid_token",
    "delegated_route_denied",
    "delegated_scope_denied",
    "delegated_resource_denied",
    "delegated_study_not_planned",
}


def _detail_code(answered) -> str | None:
    if answered.status_code >= 400 and answered.headers.get("content-type", "").startswith(
        "application/json"
    ):
        detail = answered.json().get("detail")
        if isinstance(detail, dict):
            return detail.get("code")
    return None


def test_creation_shows_the_secret_once_and_a_replay_shows_none(delegated):
    client, engine = delegated
    key = f"mint-{uuid4()}"
    body = {
        "name": "local agent",
        "scopes": ["data:read"],
        "role_ceiling": "viewer",
        "resource_mode": "workspace",
    }

    first = client.post("/api/api-tokens", headers={**HUMAN, "Idempotency-Key": key}, json=body)
    replay = client.post("/api/api-tokens", headers={**HUMAN, "Idempotency-Key": key}, json=body)

    assert first.status_code == 201
    assert first.json()["secret_available"] is True
    assert first.json()["secret"].startswith("fp_")
    assert replay.status_code == 201
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json()["secret"] is None
    assert replay.json()["secret_available"] is False
    assert replay.json()["credential"] == first.json()["credential"]
    with Session(engine) as db:
        assert db.query(DelegatedCredential).count() == 1


def test_a_changed_body_under_the_same_key_conflicts(delegated):
    client, _ = delegated
    key = f"mint-{uuid4()}"
    body = {
        "name": "local agent",
        "scopes": ["data:read"],
        "role_ceiling": "viewer",
        "resource_mode": "workspace",
    }
    client.post("/api/api-tokens", headers={**HUMAN, "Idempotency-Key": key}, json=body)

    conflict = client.post(
        "/api/api-tokens",
        headers={**HUMAN, "Idempotency-Key": key},
        json={**body, "name": "different agent"},
    )

    assert conflict.status_code == 409
    assert conflict.json()["detail"] == {"code": "idempotency_key_mismatch"}


def test_only_the_digest_and_fingerprint_of_a_secret_are_ever_stored(delegated):
    client, engine = delegated
    secret, payload = _mint(client)

    with Session(engine) as db:
        credential = db.query(DelegatedCredential).one()
        stored = db.execute(
            text(
                "SELECT string_agg(t::text, ' ') FROM ("
                " SELECT delegated_credentials::text AS t FROM delegated_credentials"
                " UNION ALL SELECT command_receipts::text FROM command_receipts"
                " UNION ALL SELECT audit_logs::text FROM audit_logs) AS rows"
            )
        ).scalar()

    assert credential.secret_hash == hashlib.sha256(secret.encode()).hexdigest()
    assert credential.fingerprint == payload["credential"]["fingerprint"]
    assert (
        credential.fingerprint == hashlib.sha256(credential.secret_hash.encode()).hexdigest()[:16]
    )
    assert isinstance(stored, str)
    assert secret not in stored
    assert secret[3:] not in stored
    assert credential.secret_hash not in stored.replace(credential.secret_hash, "", 1)


def test_no_response_body_or_log_repeats_the_secret_after_creation(delegated, caplog):
    client, engine = delegated
    secret, _ = _mint(client)

    with caplog.at_level(logging.DEBUG):
        listing = client.get("/api/api-tokens", headers=HUMAN)
        capabilities = client.get("/api/capabilities", headers=_bearer(secret))

    assert listing.status_code == 200
    assert capabilities.status_code == 200
    assert secret not in listing.text
    assert secret not in capabilities.text
    assert secret not in caplog.text
    with Session(engine) as db:
        rows = db.scalars(select(AuditLog).where(AuditLog.target_type == "delegated_credential"))
        payloads = [row.after_json for row in rows]
    assert payloads and all(secret not in str(payload) for payload in payloads)
    assert payloads[0]["fingerprint"] == listing.json()["credentials"][0]["fingerprint"]


def test_a_delegated_credential_reaches_only_its_allowed_operations(delegated):
    client, _ = delegated
    secret, _ = _mint(client, scopes=["data:read", "experiments:read"])
    headers = _bearer(secret)

    assert client.get("/api/capabilities", headers=headers).status_code == 200
    assert client.get("/api/runs", headers=headers).status_code == 200
    assert client.get("/api/experiments", headers=headers).status_code == 200
    for method, path in (
        ("get", "/api/runs/facets"),
        ("get", "/api/runs/summary"),
        ("get", "/api/api-tokens"),
        ("get", "/api/audit-logs"),
        ("get", "/api/activity"),
        ("get", "/api/experiments/facets"),
        ("get", "/health"),
    ):
        denied = getattr(client, method)(path, headers=headers)
        assert denied.status_code == 403, path
        assert denied.json()["detail"] == {"code": "delegated_route_denied"}, path
        assert denied.headers["Cache-Control"] == "private, no-store", path


def test_a_delegated_credential_can_never_mint_or_manage_a_credential(delegated):
    client, _ = delegated
    secret, payload = _mint(client)
    headers = _bearer(secret)

    login = client.post(
        "/api/auth/login", headers=headers, json={"email": "a@b.c", "password": "x" * 12}
    )
    minting = client.post(
        "/api/api-tokens",
        headers={**headers, "Idempotency-Key": f"mint-{uuid4()}"},
        json={
            "name": "second agent",
            "scopes": ["data:read"],
            "role_ceiling": "viewer",
            "resource_mode": "workspace",
        },
    )
    revoking = client.post(f"/api/api-tokens/{payload['credential']['id']}/revoke", headers=headers)

    refresh = client.post("/api/auth/refresh", headers=headers)
    identity = client.get("/api/auth/me", headers=headers)
    listing = client.get("/api/api-tokens", headers=headers)
    for response in (login, refresh, identity, listing, minting, revoking):
        assert response.status_code == 403
        assert response.json()["detail"] == {"code": "delegated_route_denied"}
    assert "set-cookie" not in login.headers


def test_a_denied_route_refuses_a_malformed_body_without_reading_it(delegated):
    client, _ = delegated
    secret, _ = _mint(client)

    refused = client.post(
        f"/api/experiments/{STUDY}/transitions",
        headers={**_bearer(secret), "Content-Type": "application/json"},
        content=MALFORMED_BODY,
    )

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == {"code": "delegated_route_denied"}
    assert BODY_MARKER not in refused.text


def test_a_missing_scope_is_refused_apart_from_a_denied_route(delegated):
    client, _ = delegated
    secret, _ = _mint(client, scopes=["data:read"])

    refused = client.get("/api/experiments", headers=_bearer(secret))

    assert refused.status_code == 403
    assert refused.json()["detail"] == {"code": "delegated_scope_denied"}


def test_a_fixed_run_credential_sees_only_its_runs_and_no_study_surface(delegated):
    client, _ = delegated
    secret, _ = _mint(
        client,
        scopes=["data:read", "experiments:read"],
        resource_mode="runs",
        run_ids=[str(FIRST_RUN)],
    )
    headers = _bearer(secret)

    listed = client.get("/api/runs", headers=headers)
    granted = client.get(f"/api/runs/{FIRST_RUN}", headers=headers)
    withheld = client.get(f"/api/runs/{SECOND_RUN}", headers=headers)
    studies = client.get("/api/experiments", headers=headers)

    assert listed.status_code == 200
    assert [run["id"] for run in listed.json()["runs"]] == [str(FIRST_RUN)]
    assert listed.json()["total"] == 1
    assert granted.status_code == 200
    assert withheld.status_code == 404
    assert withheld.json()["detail"] == {"code": "not_found"}
    assert studies.status_code == 403
    assert studies.json()["detail"] == {"code": "delegated_resource_denied"}


def test_a_fixed_run_credential_is_refused_a_study_shaped_scientific_query(delegated):
    client, _ = delegated
    secret, _ = _mint(client, scopes=["data:read"], resource_mode="runs", run_ids=[str(FIRST_RUN)])

    refused = client.post(
        "/api/scientific-queries/estimate",
        headers=_bearer(secret),
        json={"kind": "responses", "experiment_id": str(uuid4())},
    )

    assert refused.status_code == 403
    assert refused.json()["detail"] == {"code": "delegated_resource_denied"}


def test_a_fixed_run_grant_refuses_a_run_outside_the_workspace(delegated):
    client, _ = delegated

    refused = client.post(
        "/api/api-tokens",
        headers={**HUMAN, "Idempotency-Key": f"mint-{uuid4()}"},
        json={
            "name": "local agent",
            "scopes": ["data:read"],
            "role_ceiling": "viewer",
            "resource_mode": "runs",
            "run_ids": [str(uuid4())],
        },
    )

    assert refused.status_code == 404
    assert refused.json()["detail"] == {"code": "not_found"}


def test_a_credential_does_not_resolve_a_missing_workspace_selection(delegated):
    client, engine = delegated
    _sign_in(client, ADMIN)
    minted = client.post(
        "/api/api-tokens",
        headers={**HUMAN, "Idempotency-Key": f"mint-{uuid4()}"},
        json={
            "name": "multi-membership agent",
            "scopes": ["data:read"],
            "role_ceiling": "viewer",
            "resource_mode": "workspace",
        },
    )
    assert minted.status_code == 201

    unselected = client.get(
        "/api/runs", headers={"Authorization": f"Bearer {minted.json()['secret']}"}
    )

    assert unselected.status_code == 409
    assert unselected.json()["detail"] == {"code": "workspace_context_required"}
    with Session(engine) as db:
        assert db.query(DelegatedCredential).one().user_id == WORKSPACE_ADMIN_USER_ID


def test_the_issue_time_ceiling_clamps_a_higher_live_role(delegated):
    client, _ = delegated
    secret, _ = _mint(client, role_ceiling="viewer")

    projected = client.get("/api/capabilities", headers=_bearer(secret))
    human = client.get("/api/capabilities", headers=HUMAN)

    assert projected.status_code == 200
    assert projected.json()["delegated"]["role_ceiling"] == "viewer"
    assert projected.json()["delegated"]["resource_mode"] == "workspace"
    assert projected.json()["delegated"]["operations"] == [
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
    assert human.json()["delegated"] is None
    human_planning = set(human.json()["capabilities"]["planning"]["operations"])
    delegated_planning = set(projected.json()["capabilities"]["planning"]["operations"])
    assert "experiments.export" in human_planning
    assert delegated_planning == {"experiments.read", "experiments.export"}


def test_an_admin_session_may_manage_a_credential(delegated):
    client, _ = delegated
    _sign_in(client, ADMIN)

    minted = client.post(
        "/api/api-tokens",
        headers={**HUMAN, "Idempotency-Key": f"mint-{uuid4()}"},
        json={
            "name": "administrator agent",
            "scopes": ["data:read"],
            "role_ceiling": "scientist",
            "resource_mode": "workspace",
        },
    )

    assert minted.status_code == 201, minted.text
    assert minted.json()["credential"]["role_ceiling"] == "scientist"


def test_a_principal_that_presented_no_session_may_not_manage_a_credential(delegated, monkeypatch):
    """The development persona resolves a scientist with no credential of any kind."""
    client, _ = delegated
    monkeypatch.setenv("AUTH_MODE", "disabled")

    refused = client.post(
        "/api/api-tokens",
        headers={
            "X-Dev-Persona": "developer",
            "X-Workspace-ID": SANDBOX,
            "Idempotency-Key": f"mint-{uuid4()}",
        },
        json={
            "name": "persona agent",
            "scopes": ["data:read"],
            "role_ceiling": "viewer",
            "resource_mode": "workspace",
        },
    )

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == {"code": "human_session_required"}
    assert refused.headers["Cache-Control"] == "private, no-store"


def test_an_explicit_credential_never_falls_back_to_the_ambient_session(delegated):
    client, _ = delegated
    secret, _ = _mint(client)

    unknown = client.get("/api/runs", headers={**HUMAN, "Authorization": f"Bearer fp_{'z' * 43}"})
    denied = client.get("/api/audit-logs", headers={**HUMAN, **_bearer(secret)})

    assert unknown.status_code == 401
    assert unknown.json()["detail"] == {"code": "invalid_token"}
    assert unknown.headers["WWW-Authenticate"] == "Bearer"
    assert denied.status_code == 403
    assert denied.json()["detail"] == {"code": "delegated_route_denied"}


def test_conflicting_credential_headers_share_the_one_refusal(delegated):
    client, _ = delegated
    secret, _ = _mint(client)

    ambiguous = client.get("/api/runs", headers={**_bearer(secret), "X-API-Key": f"fp_{'y' * 43}"})
    on_documentation = client.get(
        "/docs", headers={**_bearer(secret), "X-API-Key": "legacy-service-key"}
    )
    identical = client.get("/api/runs", headers={**_bearer(secret), "X-API-Key": secret})

    for refused in (ambiguous, on_documentation):
        assert refused.status_code == 401, refused.text
        assert refused.json()["detail"] == {"code": "invalid_token"}
        assert refused.headers["Cache-Control"] == "private, no-store"
    assert identical.status_code == 200


UNUSABLE_BEARER_PROBES = [
    ("get", "/api/runs", None),
    ("post", "/api/scientific-queries", MALFORMED_BODY),
    ("get", "/api/audit-logs", None),
    ("post", "/api/experiments", MALFORMED_BODY),
    ("get", "/docs", None),
    ("get", "/openapi.json", None),
    ("get", "/redoc", None),
    ("get", "/api/not-a-route", None),
]


@pytest.mark.parametrize(("method", "path", "content"), UNUSABLE_BEARER_PROBES)
def test_an_unusable_bearer_never_reaches_body_validation(delegated, method, path, content):
    """Allowed, denied and unclassified paths answer one refusal, none of them decoding."""
    client, _ = delegated

    refused = getattr(client, method)(
        path,
        headers={
            **_bearer(f"fp_{'z' * 43}"),
            **({"Content-Type": "application/json"} if content else {}),
        },
        **({"content": content} if content else {}),
    )

    assert refused.status_code == 401, refused.text
    assert refused.json()["detail"] == {"code": "invalid_token"}
    assert refused.headers["WWW-Authenticate"] == "Bearer"
    assert refused.headers["Cache-Control"] == "private, no-store"
    assert BODY_MARKER not in refused.text


@pytest.mark.parametrize("path", ["/docs", "/openapi.json", "/redoc", "/docs/oauth2-redirect"])
def test_a_documentation_route_serves_only_a_request_presenting_no_credential(delegated, path):
    client, _ = delegated
    secret, _ = _mint(client)

    assert client.get(path).status_code == 200
    refused = client.get(path, headers=_bearer(secret))

    assert refused.status_code == 401
    assert refused.json()["detail"] == {"code": "invalid_token"}
    assert refused.headers["Cache-Control"] == "private, no-store"


def test_a_malformed_or_expired_credential_shares_one_refusal(delegated):
    client, engine = delegated
    _, payload = _mint(client)
    secret = "fp_" + "e" * 43
    with Session(engine) as db:
        db.add(
            DelegatedCredential(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                user_id=DEVELOPER_USER_ID,
                name="lapsed agent",
                secret_hash=sha256_hex(secret.encode()),
                fingerprint=short_fingerprint(sha256_hex(secret.encode()).encode()),
                role_ceiling="viewer",
                resource_mode="workspace",
                issued_at=datetime.now(UTC) - timedelta(days=2),
                expires_at=datetime.now(UTC) - timedelta(days=1),
            )
        )
        db.commit()

    expired = client.get("/api/runs", headers=_bearer(secret))
    malformed = client.get("/api/runs", headers=_bearer("fp_short"))

    assert expired.status_code == 401
    assert expired.json()["detail"] == {"code": "invalid_token"}
    assert malformed.status_code == 401
    assert malformed.json()["detail"] == {"code": "invalid_token"}
    assert payload["credential"]["status"] == "active"


def test_every_allowed_operation_has_a_probe():
    assert set(ALLOWED_REQUESTS) == set(ALLOWED_OPERATIONS)


@pytest.mark.parametrize("operation", sorted(ALLOWED_REQUESTS))
def test_every_allowed_operation_reaches_its_endpoint_unstored(delegated, operation):
    """A probe proves the guard admits the operation; the status is the endpoint's own answer.

    An artifact command answers `404 capability_unavailable` while `artifacts` is off.
    A request that names an absent object answers the generic 404.
    """
    client, _ = delegated
    probe = ALLOWED_REQUESTS[operation]
    secret, _ = (
        _mint(client)
        if probe.viewer
        else _mint(client, scopes=EVERY_SCOPE, role_ceiling="scientist")
    )
    headers = dict(_bearer(secret))
    if probe.keyed:
        headers["Idempotency-Key"] = str(uuid4())

    answered = getattr(client, probe.method)(
        probe.path, headers=headers, **({"json": probe.body()} if probe.body else {})
    )

    assert answered.status_code == probe.status, answered.text
    assert _detail_code(answered) not in DELEGATED_REFUSALS
    assert answered.headers["Cache-Control"] == "private, no-store"


def test_every_mcp_route_is_open_to_exactly_its_declared_scopes(delegated):
    client, _ = delegated
    routes = {*ROUTES, *(route for routes in TOOL_ROUTES.values() for route in routes)}
    # One credential per scope set: a mint per probe would pass the active-credential cap.
    secrets: dict[frozenset[str], str] = {}

    def send(probe: Probe, scopes: list[str]):
        if frozenset(scopes) not in secrets:
            secrets[frozenset(scopes)], _ = _mint(client, scopes=scopes, role_ceiling="scientist")
        headers = {**_bearer(secrets[frozenset(scopes)]), "Idempotency-Key": str(uuid4())}
        return getattr(client, probe.method)(
            probe.path, headers=headers, **({"json": probe.body()} if probe.body else {})
        )

    for route in sorted(routes, key=lambda route: route.operation):
        probe = ALLOWED_REQUESTS[route.operation]
        answered = send(probe, list(route.scopes) or ["data:read"])
        assert answered.status_code == probe.status, (route.operation, answered.text)
        assert _detail_code(answered) not in DELEGATED_REFUSALS, route.operation
        for scope in route.scopes:
            refused = send(probe, [granted for granted in DRAFT_SCOPES if granted != scope])
            assert _detail_code(refused) == "delegated_scope_denied", (route.operation, scope)


def test_a_real_secret_reaches_a_read_through_the_guard_the_clamp_and_the_grant(delegated):
    """One request, no override: secret to middleware to guard to clamp to endpoint."""
    client, engine = delegated
    secret, payload = _mint(client, role_ceiling="viewer")

    read = client.get("/api/runs", headers=_bearer(secret))
    projected = client.get("/api/capabilities", headers=_bearer(secret))

    assert read.status_code == 200, read.text
    assert {row["name"] for row in read.json()["runs"]} == {"granted run", "withheld run"}
    assert read.headers["Cache-Control"] == "private, no-store"
    assert projected.json()["delegated"]["fingerprint"] == payload["credential"]["fingerprint"]
    assert projected.json()["delegated"]["role_ceiling"] == "viewer"
    with Session(engine) as db:
        used = db.query(DelegatedCredentialUsage.credential_id).scalar()
    assert str(used) == payload["credential"]["id"]


def test_a_live_credential_is_an_unknown_secret_while_agent_access_is_off(delegated, monkeypatch):
    """Switching the capability off closes management and dispatch without a write."""
    client, engine = delegated
    secret, payload = _mint(client)
    monkeypatch.setenv("FEATURE_AGENT_ACCESS_ENABLED", "false")

    listed = client.get("/api/api-tokens", headers=HUMAN)
    refused = client.get("/api/runs", headers=_bearer(secret))
    unknown = client.get("/api/runs", headers=_bearer("fp_" + "z" * 43))

    assert listed.status_code == 404
    assert listed.json()["detail"] == {
        "code": "capability_unavailable",
        "capability": "agent_access",
    }
    for answered in (refused, unknown):
        assert answered.status_code == 401
        assert answered.json()["detail"] == {"code": "invalid_token"}
        assert answered.headers["WWW-Authenticate"] == "Bearer"
        assert answered.headers["Cache-Control"] == "private, no-store"
        assert "set-cookie" not in answered.headers
    with Session(engine) as db:
        assert db.query(DelegatedCredentialUsage).count() == 0

    monkeypatch.setenv("FEATURE_AGENT_ACCESS_ENABLED", "true")
    admitted = client.get("/api/runs", headers=_bearer(secret))

    assert admitted.status_code == 200, admitted.text
    with Session(engine) as db:
        used = db.query(DelegatedCredentialUsage.credential_id).scalar()
    assert str(used) == payload["credential"]["id"]


def test_a_real_secret_commits_a_board_when_the_artifacts_capability_is_on(delegated, monkeypatch):
    """The one positive command: enabled only here, because the build ships it off."""
    client, engine = delegated
    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "true")
    secret, payload = _mint(client, scopes=DRAFT_SCOPES, role_ceiling="technician")

    created = client.post(
        "/api/boards",
        headers={**_bearer(secret), "Idempotency-Key": str(uuid4())},
        json=_board_body(),
    )

    assert created.status_code == 201, created.text
    assert created.headers["Cache-Control"] == "private, no-store"
    with Session(engine) as db:
        board = db.query(Board).one()
        receipt = db.query(CommandReceipt).filter(CommandReceipt.operation == "boards.create").one()
    assert board.workspace_id == DEVELOPMENT_SANDBOX_ID
    assert board.title == "Draft"
    assert receipt.principal_id == DEVELOPER_USER_ID
    assert receipt.delegated_credential_id == UUID(payload["credential"]["id"])
    assert client.get(f"/api/boards/{board.id}", headers=_bearer(secret)).status_code == 200
    assert payload["credential"]["role_ceiling"] == "technician"


def test_a_malformed_credential_request_is_refused_privately_and_unstored(delegated):
    client, _ = delegated

    refused = client.post(
        "/api/api-tokens",
        headers={**HUMAN, "Idempotency-Key": str(uuid4())},
        json={"name": "agent", "scopes": ["not-a-scope"], "role_ceiling": "viewer"},
    )

    assert refused.status_code == 422
    assert refused.json()["detail"] == {
        "code": "invalid_credential_request",
        "message": "Check the request fields and try again.",
    }
    assert refused.headers["Cache-Control"] == "private, no-store"


def test_a_draft_command_is_refused_to_a_credential_without_the_draft_scope(delegated):
    client, _ = delegated
    secret, _ = _mint(client, scopes=["artifacts:read"], role_ceiling="scientist")

    read = client.get("/api/artifacts", headers=_bearer(secret))
    drafted = client.post(
        "/api/artifacts",
        headers={**_bearer(secret), "Idempotency-Key": str(uuid4())},
        json=_artifact_body(),
    )

    assert read.status_code == 200
    assert drafted.status_code == 403
    assert drafted.json()["detail"] == {"code": "delegated_scope_denied"}


def test_a_fixed_run_credential_reaches_no_saved_evidence(delegated):
    client, _ = delegated
    secret, _ = _mint(
        client,
        scopes=["data:read", "artifacts:read", "templates:read"],
        resource_mode="runs",
        run_ids=[str(FIRST_RUN)],
    )

    listed = client.get("/api/artifacts", headers=_bearer(secret))
    boards = client.get("/api/boards", headers=_bearer(secret))
    templates = client.get("/api/templates", headers=_bearer(secret))

    assert listed.status_code == 403
    assert listed.json()["detail"] == {"code": "delegated_resource_denied"}
    assert boards.status_code == 403
    assert boards.json()["detail"] == {"code": "delegated_resource_denied"}
    assert templates.status_code == 200


@pytest.mark.core
def test_the_same_series_prepares_inline_for_a_delegate_and_queues_for_a_session(
    delegated, monkeypatch
):
    client, engine = delegated
    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "true")
    secret, _ = _mint(client, scopes=DRAFT_SCOPES, role_ceiling="scientist")
    body = {"spec": _timeseries_spec()}

    inline = client.post(
        "/api/artifacts",
        headers={**_bearer(secret), "Idempotency-Key": str(uuid4())},
        json=body,
    )
    assert inline.status_code == 201, inline.text
    assert inline.json()["result"]["kind"] == "artifact"
    artifact_id = inline.json()["result"]["id"]
    detail = client.get(f"/api/artifacts/{artifact_id}", headers=HUMAN).json()
    assert detail["head_materialization"]["payload"]["kind"] == "timeseries:v1"
    with Session(engine) as db:
        assert db.query(Job).filter_by(kind="artifact_materialization").count() == 0

    background = client.post(
        "/api/artifacts", headers={**HUMAN, "Idempotency-Key": str(uuid4())}, json=body
    )
    assert background.status_code == 202, background.text
    result = background.json()["result"]
    assert result["kind"] == "artifact_request"
    with Session(engine) as db:
        job = db.get_one(Job, UUID(result["id"]))
        assert (job.kind, job.state) == ("artifact_materialization", "queued")
    request = client.get(
        f"/api/artifact-materialization-requests/{result['id']}", headers=HUMAN
    ).json()
    pending = client.get(f"/api/artifacts/{request['artifact_id']}", headers=HUMAN).json()
    assert pending["head_version"]["spec"]["title"] == "Titre over time"
    assert pending["head_materialization"] is None


def test_a_queued_command_cannot_be_reauthorized_under_a_delegation(delegated):
    """restore_initiating_authority cannot name the credential, so publication refuses."""
    client, engine = delegated
    secret, payload = _mint(client, scopes=DRAFT_SCOPES, role_ceiling="scientist")
    assert client.get("/api/artifacts", headers=_bearer(secret)).status_code == 200
    restored = restore_initiating_authority(
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        fields={
            "principal_id": DEVELOPER_USER_ID,
            "principal_type": "user",
            "actor_name": "Developer",
            "credential_kind": "delegated",
            "session_id": None,
            "credential_expires_at": datetime.now(UTC) + timedelta(days=1),
        },
    )

    assert restored.credential_type == "delegated"
    assert restored.delegated is None
    with Session(engine) as db, pytest.raises(HTTPException) as refused:
        assert_live_workspace_authority(db, restored, "technician")
    assert refused.value.detail == {"code": "credential_revoked"}
    assert payload["credential"]["status"] == "active"


def test_a_conditional_run_read_stays_no_store_on_its_304(delegated):
    client, _ = delegated
    secret, _ = _mint(client)
    first = client.get(f"/api/runs/{FIRST_RUN}", headers=_bearer(secret))
    assert first.status_code == 200

    repeated = client.get(
        f"/api/runs/{FIRST_RUN}",
        headers={**_bearer(secret), "If-None-Match": first.headers["ETag"]},
    )

    assert repeated.status_code == 304
    assert repeated.headers["Cache-Control"] == "private, no-store"


def test_a_request_gives_up_when_a_revocation_holds_the_credential_too_long(delegated, caplog):
    caplog.set_level(logging.WARNING)
    client, engine = delegated
    secret, payload = _mint(client)
    credential_id = UUID(payload["credential"]["id"])
    ceiling = LOCK_TIMEOUT_MS / 1000

    with Session(engine) as holder:
        # Ends the hold if the request never gives up, so a lost bound fails rather than hangs.
        holder.execute(text("SET LOCAL idle_in_transaction_session_timeout = '10s'"))
        holder.execute(
            text("SELECT id FROM delegated_credentials WHERE id = :id FOR UPDATE"),
            {"id": credential_id},
        )
        started = monotonic()
        refused = client.get("/api/runs", headers=_bearer(secret))
        elapsed = monotonic() - started
        holder.rollback()

    assert refused.status_code == 503
    assert refused.json()["detail"] == {"code": "delegated_authority_busy"}
    assert refused.headers["Cache-Control"] == "private, no-store"
    assert ceiling <= elapsed < ceiling * 2
    assert sha256_hex(secret.encode()) not in caplog.text
    assert "secret_hash" not in caplog.text


def test_expiry_follows_database_wall_time_not_the_host_clock(delegated, monkeypatch):
    client, engine = delegated
    secret, _ = seed_credential(engine, "now() + interval '1 hour'")
    skewed_application_clock(monkeypatch)

    read = client.get("/api/runs", headers=_bearer(secret))
    listed = client.get("/api/api-tokens", headers=HUMAN)

    assert read.status_code == 200, read.text
    assert [row["status"] for row in listed.json()["credentials"]] == ["active"]


def test_a_bearer_deactivated_after_issue_loses_the_credential(delegated):
    client, engine = delegated
    secret, _ = _mint(client)
    with Session(engine) as db:
        db.execute(
            text("UPDATE users SET is_active = false WHERE id = :id"), {"id": DEVELOPER_USER_ID}
        )
        db.commit()

    after = client.get("/api/runs", headers=_bearer(secret))

    assert after.status_code == 401
    assert after.json()["detail"] == {"code": "invalid_token"}


@pytest.mark.parametrize("operation", WORKSPACE_GUARD_OPERATIONS)
def test_a_membership_revoked_after_issue_hides_every_allowed_operation(delegated, operation):
    client, engine = delegated
    secret, _ = _mint(client, scopes=DRAFT_SCOPES, role_ceiling="scientist")
    probe = ALLOWED_REQUESTS[operation]
    with Session(engine) as db:
        db.execute(
            text(
                "UPDATE workspace_memberships SET is_active = false"
                " WHERE user_id = :user AND workspace_id = :workspace"
            ),
            {"user": DEVELOPER_USER_ID, "workspace": DEVELOPMENT_SANDBOX_ID},
        )
        db.commit()

    after = getattr(client, probe.method)(
        probe.path,
        headers={**_bearer(secret), "Idempotency-Key": str(uuid4())},
        **({"json": probe.body()} if probe.body else {}),
    )

    assert after.status_code == 404, after.text
    assert after.json()["detail"] == {"code": "workspace_not_found"}


@pytest.mark.parametrize("operation", WORKSPACE_GUARD_OPERATIONS)
def test_a_foreign_workspace_selection_is_refused_on_every_allowed_operation(delegated, operation):
    client, _ = delegated
    secret, _ = _mint(client, scopes=DRAFT_SCOPES, role_ceiling="scientist")
    probe = ALLOWED_REQUESTS[operation]

    elsewhere = getattr(client, probe.method)(
        probe.path,
        headers={
            **_bearer(secret, str(COMPANY_HISTORY_ID)),
            "Idempotency-Key": str(uuid4()),
        },
        **({"json": probe.body()} if probe.body else {}),
    )

    assert elsewhere.status_code == 404, elsewhere.text
    assert elsewhere.json()["detail"] == {"code": "workspace_not_found"}


def test_the_grant_rows_record_the_scope_set_and_the_fixed_runs(delegated):
    client, engine = delegated
    _mint(
        client,
        scopes=["data:read", "experiments:read"],
        resource_mode="runs",
        run_ids=[str(FIRST_RUN)],
    )

    with Session(engine) as db:
        credential = db.query(DelegatedCredential).one()
        scopes = sorted(scope for (scope,) in db.query(DelegatedCredentialScope.scope))
        grants = db.query(DelegatedCredentialRun).all()
        receipt = db.query(CommandReceipt).one()

    assert scopes == ["data:read", "experiments:read"]
    assert [(row.run_id, row.workspace_id) for row in grants] == [
        (FIRST_RUN, DEVELOPMENT_SANDBOX_ID)
    ]
    assert receipt.result_kind == "delegated_credential"
    assert receipt.result_id == credential.id


def test_a_credential_row_cannot_grant_a_run_from_another_workspace(delegated):
    _, engine = delegated
    foreign_run = uuid4()
    with Session(engine) as db:
        db.add(Run(id=foreign_run, workspace_id=COMPANY_HISTORY_ID, name="foreign", status="draft"))
        credential = DelegatedCredential(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            user_id=DEVELOPER_USER_ID,
            name="hand-written",
            secret_hash="f" * 64,
            fingerprint=short_fingerprint(b"f" * 64),
            role_ceiling="viewer",
            resource_mode="runs",
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
        db.add(credential)
        db.add(
            DelegatedCredentialRun(
                credential_id=credential.id,
                run_id=foreign_run,
                workspace_id=DEVELOPMENT_SANDBOX_ID,
            )
        )
        with pytest.raises(Exception, match="delegated_credential_runs_run_id_fkey"):
            db.commit()


def test_a_human_and_the_credentials_it_issued_share_one_budget(delegated):
    client, engine = delegated
    first, _ = _mint(client)
    second, _ = _mint(client)

    def charged(headers: dict[str, str]) -> str:
        request = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/runs",
                "headers": [
                    (key.lower().encode(), value.encode()) for key, value in headers.items()
                ],
                "query_string": b"",
                "app": app,
                "client": ("127.0.0.1", 5000),
                "state": {},
            }
        )
        if selects_delegated_authentication(request.headers):
            resolve_delegated_request(request)
        else:
            with Session(engine) as db:
                require_auth(request=request, authorization=None, db=db)
        return _request_budget_key(request)

    session = "; ".join(f"{name}={value}" for name, value in client.cookies.items())
    from_first = charged(_bearer(first))
    from_second = charged(_bearer(second))
    from_human = charged({**HUMAN, "Cookie": session})

    assert from_first == from_second == from_human
    assert from_human == budget_identity(DEVELOPER_USER_ID)
    assert from_human != "127.0.0.1"
    _sign_in(client, ADMIN)
    other_session = "; ".join(f"{name}={value}" for name, value in client.cookies.items())
    assert charged({**HUMAN, "Cookie": other_session}) != from_human


def test_a_bearer_cannot_hold_more_than_twenty_active_credentials(delegated):
    client, engine = delegated
    with Session(engine) as db:
        db.add_all(
            DelegatedCredential(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                user_id=DEVELOPER_USER_ID,
                name=f"agent {index}",
                secret_hash=f"{index:064x}",
                fingerprint=short_fingerprint(f"{index:064x}".encode()),
                role_ceiling="viewer",
                resource_mode="workspace",
                expires_at=datetime.now(UTC) + timedelta(days=30),
            )
            for index in range(20)
        )
        db.commit()

    refused = client.post(
        "/api/api-tokens",
        headers={**HUMAN, "Idempotency-Key": f"mint-{uuid4()}"},
        json={
            "name": "one too many",
            "scopes": ["data:read"],
            "role_ceiling": "viewer",
            "resource_mode": "workspace",
        },
    )

    assert refused.status_code == 409
    assert refused.json()["detail"] == {"code": "delegated_credential_limit_reached"}
    with Session(engine) as db:
        assert db.query(DelegatedCredential).count() == 20


def test_two_concurrent_issuances_cannot_pass_the_active_ceiling(delegated):
    client, engine = delegated
    with Session(engine) as db:
        db.add_all(
            DelegatedCredential(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                user_id=DEVELOPER_USER_ID,
                name=f"agent {index}",
                secret_hash=f"{index:064x}",
                fingerprint=short_fingerprint(f"{index:064x}".encode()),
                role_ceiling="viewer",
                resource_mode="workspace",
                expires_at=datetime.now(UTC) + timedelta(days=30),
            )
            for index in range(19)
        )
        db.commit()
    session = "; ".join(f"{name}={value}" for name, value in client.cookies.items())

    def mint():
        with TestClient(app) as agent:
            return agent.post(
                "/api/api-tokens",
                headers={**HUMAN, "Cookie": session, "Idempotency-Key": f"race-{uuid4()}"},
                json={
                    "name": "racing agent",
                    "scopes": ["data:read"],
                    "role_ceiling": "viewer",
                    "resource_mode": "workspace",
                },
            )

    with Session(engine) as blocker, ThreadPoolExecutor(max_workers=2) as pool:
        blocker.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {
                "key": credential_service.advisory_lock_key(
                    DEVELOPMENT_SANDBOX_ID, DEVELOPER_USER_ID, credential_service.ISSUANCE_LOCK
                )
            },
        )
        attempts = [pool.submit(mint) for _ in range(2)]
        try:
            wait_for_blocked_session(blocker, minimum_waiters=2)
            assert all(not attempt.done() for attempt in attempts)
        finally:
            blocker.rollback()
        assert sorted(attempt.result(timeout=20).status_code for attempt in attempts) == [201, 409]
    with Session(engine) as db:
        assert db.query(DelegatedCredential).count() == 20


def test_the_default_lifetime_is_thirty_days(delegated):
    client, _ = delegated
    _, payload = _mint(client)

    issued = datetime.fromisoformat(payload["credential"]["issued_at"])
    expires = datetime.fromisoformat(payload["credential"]["expires_at"])

    assert expires - issued == timedelta(days=30)
    assert payload["credential"]["includes_future_study_runs"] is True


def test_use_is_recorded_once_per_interval_and_shown_in_the_listing(delegated, monkeypatch):
    client, engine = delegated
    monkeypatch.setenv("DELEGATED_LAST_USE_INTERVAL_SECONDS", "3600")
    secret, _ = _mint(client)

    assert client.get("/api/runs", headers=_bearer(secret)).status_code == 200
    with Session(engine) as db:
        first = db.query(DelegatedCredentialUsage.last_used_at).scalar()
    assert client.get("/api/runs", headers=_bearer(secret)).status_code == 200
    with Session(engine) as db:
        second = db.query(DelegatedCredentialUsage.last_used_at).scalar()

    assert first is not None
    assert second == first
    listed = client.get("/api/api-tokens", headers=HUMAN).json()["credentials"][0]
    assert datetime.fromisoformat(listed["last_used_at"]) == first


def test_a_real_delegated_token_cannot_publish_a_report(delegated, monkeypatch):
    client, _ = delegated
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    secret, _ = _mint(client, role_ceiling="scientist")
    headers = _bearer(secret)
    assert client.get("/api/runs", headers=headers).status_code == 200
    refused = client.post(f"/api/boards/{uuid4()}/publish", headers=headers, json={})
    assert refused.status_code == 403
    assert refused.json()["detail"] == {"code": "delegated_route_denied"}
