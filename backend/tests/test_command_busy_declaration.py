"""A route that runs a command declares the 409 command_busy it answers; a read does not."""

import pytest

from app.main import app
from tests.contract_conformance._harness import CHECKS, operation_key, operations
from tests.factories.platform_admins import commit_platform_admin
from tests.planning_fixtures import _create
from tests.planning_fixtures import planning as planning
from tests.platform_route_support import budget_spent_at_commit

pytestmark = pytest.mark.core

_BUSY = ({"detail": {"code": "command_busy"}}, "1")


def _declared_conflict(method, path):
    document = app.openapi()
    response = document["paths"][path][method.lower()]["responses"]["409"]
    schema = response["content"]["application/json"]["schema"]
    codes = set()
    for branch in schema.get("anyOf", [schema]):
        if "$ref" in branch:
            branch = document["components"]["schemas"][branch["$ref"].rsplit("/", 1)[1]]
        detail = branch.get("properties", {}).get("detail", {})
        if code := detail.get("properties", {}).get("code", {}).get("const"):
            codes.add(code)
    return codes, set(response.get("headers", {}))


def _conforms(method, path, response, **request):
    operation = next(op for op in operations() if operation_key(op) == f"{method} {path}")
    operation.Case(**request).validate_response(response, checks=[check for _, check in CHECKS])


def _busy(response):
    return response.json(), response.headers.get("Retry-After")


@pytest.mark.integration
def test_a_busy_workspace_command_answers_its_declared_command_busy(planning):
    client, _, _ = planning
    with budget_spent_at_commit():
        response = _create(client, key="busy-declared")

    assert (response.status_code, _busy(response)) == (409, _BUSY)
    assert _declared_conflict("POST", "/api/experiments") == ({"command_busy"}, {"Retry-After"})
    _conforms(
        "POST",
        "/api/experiments",
        response,
        headers={"Idempotency-Key": "busy-declared"},
        body={"name": "pH screen", "experiment_type": "optimization"},
    )


@pytest.mark.integration
def test_a_busy_platform_command_answers_its_declared_command_busy(requires_postgres, api_client):
    client = api_client(principal=commit_platform_admin("Platform Admin"))
    with budget_spent_at_commit():
        response = client.put("/api/settings/default_timezone", json={"value": "Europe/Berlin"})

    assert (response.status_code, _busy(response)) == (409, _BUSY)
    assert _declared_conflict("PUT", "/api/settings/{key}") == ({"command_busy"}, {"Retry-After"})
    _conforms(
        "PUT",
        "/api/settings/{key}",
        response,
        path_parameters={"key": "default_timezone"},
        body={"value": "Europe/Berlin"},
    )


@pytest.mark.parametrize(
    "method,path,codes",
    [
        (
            "POST",
            "/api/organisms",
            {
                "command_busy",
                "organism_code_taken",
                "organism_name_taken",
                "organism_taxonomy_id_taken",
            },
        ),
        ("POST", "/api/source-file-batches/{batch_id}/ingest", {"command_busy"}),
    ],
    ids=["route-conflicts-kept", "runner-without-key"],
)
def test_a_route_that_runs_a_command_names_command_busy_beside_its_own_conflicts(
    method, path, codes
):
    assert _declared_conflict(method, path) == (codes, {"Retry-After"})


def test_a_workspace_read_declares_its_selection_conflict_without_a_busy_command(
    api_client, principal_factory
):
    client = api_client(authorization=principal_factory(context_required=True))
    response = client.get("/api/experiments")

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "workspace_context_required"}}
    assert "Retry-After" not in response.headers
    assert _declared_conflict("GET", "/api/experiments") == (set(), set())
    _conforms("GET", "/api/experiments", response)
