"""Golden-contract coverage for settings, templates and administrative queries."""

from uuid import uuid4

import pytest
from hypothesis import given

from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operation_key,
    operations,
    registered,
    schema,
    settings,
)
from tests.factories.platform_admins import commit_platform_admin

pytestmark = pytest.mark.integration
OPERATIONS = [op for op in operations() if operation_key(op) in {
    "GET /api/audit-logs", "GET /api/audit-logs/verify",
    "GET /api/workspace-audit-logs", "GET /api/docs/schema",
    "GET /api/docs/schema/tables", "GET /api/settings/timezone/default",
    "GET /api/settings/{key}", "PUT /api/settings/{key}",
    "GET /api/templates", "GET /api/templates/{key}",
    "POST /api/templates/{key}/preview", "POST /api/templates/{key}/instantiate",
    "POST /api/scientific-queries", "POST /api/scientific-queries/estimate",
}]


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_settings_templates_misc(operation, series_study, authed_client, ids):
    actor = series_study.actor
    if operation.path.startswith(("/api/audit-logs", "/api/docs/")) or operation.method == "put":
        actor = commit_platform_admin("conformance-misc")
    elif operation.path == "/api/workspace-audit-logs":
        access = actor.active_workspace.model_copy(update={"role": "admin"})
        actor = actor.model_copy(update={"roles": ["admin"], "active_workspace": access,
                                         "workspaces": [access]})
    client = authed_client(series_study, actor)
    identifiers = ids(series_study)
    identifiers["key"] = (
        "run-comparison:v1" if "/templates" in operation.path else "default_timezone",
        "missing-conformance-key",
    )
    headers = authorized_headers(actor)

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: invalid workspace selector; issue TBD")
def test_pin_invalid_workspace_capabilities(series_study, authed_client):
    operation = schema["/api/capabilities"]["get"]
    case = operation.Case(headers={**authorized_headers(series_study.actor),
                                   "X-Workspace-ID": "null"})
    check_case(case, authed_client(series_study))
