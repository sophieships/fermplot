"""Golden-contract coverage for settings, templates and administrative queries."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Role, WorkspaceMembership
from app.services import scientific_admission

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


@pytest.fixture(autouse=True)
def preparation_budget(monkeypatch):
    for scope in scientific_admission.PREPARATION_MINUTE_LIMITS:
        monkeypatch.setitem(scientific_admission.PREPARATION_MINUTE_LIMITS, scope, 100000)


def _principal(study, operation):
    actor = study.actor
    if operation.path.startswith(("/api/audit-logs", "/api/docs/")) or operation.method == "put":
        return commit_platform_admin("conformance-misc")
    if operation.path == "/api/workspace-audit-logs":
        with Session(study.engine) as db:
            membership = db.scalars(select(WorkspaceMembership).where(
                WorkspaceMembership.user_id == actor.id,
                WorkspaceMembership.workspace_id == actor.active_workspace.id,
            )).one()
            membership.role_id = db.scalars(select(Role.id).where(Role.name == "admin")).one()
            db.commit()
        access = actor.active_workspace.model_copy(update={"role": "admin"})
        actor = actor.model_copy(update={"roles": ["admin"], "active_workspace": access,
                                         "workspaces": [access]})
    return actor


def _missing_key(case, response):
    return (case.path_parameters or {}).get("key") == "missing-conformance-key" and response.status_code == 404


def _audit_overflow(case, response):
    return (case.operation.path in {"/api/audit-logs", "/api/workspace-audit-logs"}
            and int((case.query or {}).get("offset", 0)) > 9223372036854775807
            and response.status_code == 500)


KNOWN = (("undeclared-status", _missing_key), ("server-error", _audit_overflow),
         ("undeclared-status", _audit_overflow))


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_settings_templates_misc(operation, series_study, authed_client, ids):
    actor = _principal(series_study, operation)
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
        check_case(case, client, prepare=prepare, known=KNOWN)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare, known=KNOWN)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare, known=KNOWN)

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


@pytest.mark.parametrize("operation", [registered(schema["/api/settings/{key}"][method])
                                        for method in ("get", "put")] + [
    registered(schema["/api/templates/{key}"]["get"]),
    registered(schema["/api/templates/{key}/preview"]["post"]),
    registered(schema["/api/templates/{key}/instantiate"]["post"]),
])
@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: missing key; issue TBD")
def test_pin_missing_key(operation, series_study, authed_client):
    actor = _principal(series_study, operation)
    kwargs = {"path_parameters": {"key": "missing-conformance-key"},
              "headers": {**authorized_headers(actor), "Idempotency-Key": str(uuid4())}}
    if operation.method == "put":
        kwargs.update(body={"value": False}, media_type="application/json")
    elif operation.method == "post":
        kwargs.update(body={"bindings": {}}, media_type="application/json")
    check_case(operation.Case(**kwargs), authed_client(series_study, actor))


@pytest.mark.parametrize("operation", [registered(schema[path]["get"]) for path in (
    "/api/audit-logs", "/api/workspace-audit-logs",
)])
@pytest.mark.parametrize("defect_class", ["server-error", "undeclared-status"])
@pytest.mark.xfail(strict=True, reason="contract-conformance audit offset overflows bigint; issue TBD")
def test_pin_audit_offset(operation, defect_class, series_study, authed_client):
    actor = _principal(series_study, operation)
    case = operation.Case(query={"offset": 9223372036854775808}, headers=authorized_headers(actor))
    known = tuple((name, _audit_overflow) for name in ("server-error", "undeclared-status")
                  if name != defect_class)
    check_case(case, authed_client(series_study, actor), known=known)
