"""Case setup and confirmed response conditions for settings, queries and templates."""

from urllib.parse import unquote
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Experiment, Role, Run, WorkspaceMembership

from tests.contract_conformance._harness import authorized_headers, body_is_invalid, registered, schema
from tests.factories.platform_admins import commit_platform_admin


AUDIT_OPERATIONS = [registered(schema[path]["get"]) for path in (
    "/api/audit-logs", "/api/workspace-audit-logs",
)]
QUERY_OPERATIONS = [registered(schema[path]["post"]) for path in (
    "/api/scientific-queries", "/api/scientific-queries/estimate",
)]
TEMPLATE_OPERATIONS = [registered(schema[path]["post"]) for path in (
    "/api/templates/{key}/preview", "/api/templates/{key}/instantiate",
)]


def json_case(operation, study, body):
    """Build a JSON request with the seeded scientist's headers."""
    return operation.Case(body=body, media_type="application/json", headers=authorized_headers(study.actor))


def template_case(operation, study, body):
    """Build an idempotent request for the seeded comparison template."""
    case = json_case(operation, study, body)
    case.path_parameters = {"key": "run-comparison:v1"}
    case.headers["Idempotency-Key"] = str(uuid4())
    return case


def _template_slots(case, response):
    if (case.operation.path not in {"/api/templates/{key}/preview", "/api/templates/{key}/instantiate"}
            or unquote((case.path_parameters or {}).get("key", "")) != "run-comparison:v1"
            or response.status_code != 422):
        return False
    detail = response.json().get("detail")
    if detail == {"code": "invalid_template_request"}:
        return True
    if isinstance(case.body, dict) and isinstance(case.body.get("bindings"), dict):
        run_ids = case.body["bindings"].get("run_ids")
        if (isinstance(run_ids, list) and len(run_ids) == 1
                and detail == {"code": "template_slot_too_small", "slot": "run_ids", "allowed": 2}):
            return True
    if not isinstance(detail, dict) or not isinstance(detail.get("slots"), list) or not detail["slots"]:
        return False
    allowed = {"template_binding_incomplete": {"metric_id", "narrative", "run_ids", "title"},
               "template_slot_unknown": {"experiment_id", "response_id"}}
    return detail.get("code") in allowed and set(detail["slots"]) <= allowed[detail["code"]]


def _query_validation(case, response):
    return (case.operation.path in {"/api/scientific-queries", "/api/scientific-queries/estimate"}
            and response.status_code == 422
            and response.json() == {"detail": {"code": "invalid_scientific_query"}})


def _missing_query_resource(case, response, study):
    if (response.status_code != 404 or response.json() != {"detail": {"code": "not_found"}}
            or not isinstance(case.body, dict)):
        return False
    body = case.body
    if case.operation.path in {"/api/templates/{key}/preview", "/api/templates/{key}/instantiate"}:
        if unquote((case.path_parameters or {}).get("key", "")) != "run-comparison:v1":
            return False
        body = {"kind": "series", "run_ids": body["bindings"]["run_ids"]}
    elif case.operation.path not in {"/api/scientific-queries", "/api/scientific-queries/estimate"}:
        return False
    with Session(study.engine) as db:
        if "experiment_id" in body:
            return db.get(Experiment, UUID(body["experiment_id"])) is None
        if body.get("kind") == "series":
            return any(db.get(Run, UUID(run_id)) is None for run_id in body["run_ids"])
    return False


def _body_parser(case, response):
    return ((case.method, case.operation.path) in {
                ("PUT", "/api/settings/{key}"), ("POST", "/api/templates/{key}/instantiate"),
                ("POST", "/api/templates/{key}/preview"), ("POST", "/api/scientific-queries"),
                ("POST", "/api/scientific-queries/estimate")}
            and isinstance(case.body, bytes) and body_is_invalid(case) and response.status_code == 400
            and response.json() == {"detail": "There was an error parsing the body"})


def _missing_key(case, response):
    return (case.path_parameters or {}).get("key") == "missing-conformance-key" and response.status_code == 404


def _audit_overflow(case, response):
    return (case.operation.path in {"/api/audit-logs", "/api/workspace-audit-logs"}
            and int((case.query or {}).get("offset", 0)) > 9223372036854775807
            and response.status_code == 500)


def _has_nul(value):
    if isinstance(value, str):
        return "\0" in value
    if isinstance(value, dict):
        return any(_has_nul(key) or _has_nul(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_has_nul(item) for item in value)
    return False


def _setting_nul(case, response):
    return (case.operation.path == "/api/settings/{key}" and case.method == "PUT"
            and isinstance(case.body, dict) and _has_nul(case.body.get("value"))
            and response.status_code == 500)


def _audit_target_nul(case, response):
    return (case.operation.path in {"/api/audit-logs", "/api/workspace-audit-logs"}
            and _has_nul((case.query or {}).get("target_id")) and response.status_code == 500)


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
