"""Precise confirmed-defect exclusions for experiment core contract cases."""

from sqlalchemy import String, cast
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    Experiment, ExperimentCompletionSnapshot, ExperimentReferenceRun, Run, WorkspaceMembership,
)
from tests.contract_conformance._harness import operation_key


def _malformed_create(case, response):
    return (
        operation_key(case.operation) in {
            "POST /api/experiments", "PATCH /api/experiments/{experiment_id}",
            "POST /api/experiments/move-runs",
            "POST /api/experiments/{experiment_id}/duplicate",
            "POST /api/experiments/{experiment_id}/runs",
            "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign",
            "POST /api/experiments/{experiment_id}/transitions",
        }
        and response.status_code == 400
        and response.json() == {"detail": "There was an error parsing the body"}
        and isinstance(case.body, bytes)
    )


OVERFLOW_PATHS = {
    "/api/experiments", "/api/experiments/facets", "/api/experiments/owners",
    "/api/experiments/{experiment_id}/activity",
}
NOT_FOUND_KEYS = {
    "GET /api/experiments/{experiment_id}", "POST /api/experiments",
    "PATCH /api/experiments/{experiment_id}",
    "GET /api/experiments/{experiment_id}/export",
    "GET /api/experiments/{experiment_id}/activity",
    "GET /api/experiments/{experiment_id}/summary",
    "POST /api/experiments/{experiment_id}/duplicate",
    "POST /api/experiments/{experiment_id}/runs",
    "POST /api/experiments/move-runs",
    "POST /api/experiments/{experiment_id}/transitions",
    "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign",
}


def _overflow(case, response):
    return (
        case.method == "GET" and case.operation.path in OVERFLOW_PATHS
        and int((case.query or {}).get("offset", 0)) > 9223372036854775807
        and response.status_code == 500 and response.text == "Internal Server Error"
    )


def _not_found(case, response, *, identifiers, engine):
    if not (
        operation_key(case.operation) in NOT_FOUND_KEYS and response.status_code == 404
        and response.json() == {"detail": {"code": "not_found"}}
    ):
        return False
    if any((case.path_parameters or {}).get(name) == pair[1] for name, pair in identifiers.items()):
        return True
    body = case.body if isinstance(case.body, dict) else {}
    query = case.query or {}
    path = case.path_parameters or {}
    with Session(engine) as db:
        def absent(model, value, **scope):
            if not isinstance(value, str):
                return False
            return db.query(model).filter(
                cast(model.id, String) == value,
                model.workspace_id == DEVELOPMENT_SANDBOX_ID,
                *(cast(getattr(model, name), String) == str(item) for name, item in scope.items()),
            ).first() is None

        key = operation_key(case.operation)
        if key in {"POST /api/experiments", "PATCH /api/experiments/{experiment_id}",
                   "POST /api/experiments/{experiment_id}/duplicate"}:
            return absent(WorkspaceMembership, body.get("owner_membership_id"))
        if key == "POST /api/experiments/move-runs":
            return any(
                absent(Experiment, item.get("experiment_id"))
                for item in body.get("moves", []) if isinstance(item, dict)
            )
        if key == "POST /api/experiments/{experiment_id}/runs":
            return any(
                absent(Run, item.get("run_id"))
                for item in body.get("bindings", []) if isinstance(item, dict)
            )
        if key == "GET /api/experiments/{experiment_id}/export":
            return absent(ExperimentCompletionSnapshot, query.get("completion_snapshot_id"),
                          experiment_id=path.get("experiment_id"))
        if key == "GET /api/experiments/{experiment_id}/summary":
            return any(
                db.query(ExperimentReferenceRun).filter(
                    cast(ExperimentReferenceRun.run_id, String) == str(run_id),
                    cast(ExperimentReferenceRun.experiment_id, String) == path.get("experiment_id"),
                    ExperimentReferenceRun.workspace_id == DEVELOPMENT_SANDBOX_ID,
                ).first() is None
                for run_id in (query.get("reference_run_ids") or [])
            )
    return False


def _batch_validation(case, response):
    return (
        case.operation.path in {"/api/experiments/move-runs", "/api/experiments/{experiment_id}/runs",
                                   "/api/experiments/{experiment_id}/duplicate",
                                   "/api/experiments/{experiment_id}/transitions"}
        and response.status_code == 422
        and isinstance(response.json().get("detail"), dict)
        and response.json()["detail"].get("code") == "design_validation_failed"
    )


def _summary_validation(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/summary"
        and response.status_code == 422
        and response.json() == {"detail": {"code": "invalid_summary_selection"}}
    )


def _duplicate_created(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/duplicate"
        and response.status_code == 201
        and response.json().get("operation") == "experiment.duplicate"
        and response.json().get("status_code") == 201
    )


def _transition_conflict(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/transitions"
        and response.status_code == 409
        and response.json() == {"detail": {"code": "experiment_transition_conflict"}}
    )



def _storage_nul(case, response):
    return (
        ((operation_key(case.operation) in {"POST /api/experiments", "POST /api/experiments/{experiment_id}/duplicate"}
          and isinstance(case.body, dict) and isinstance(case.body.get("name"), str)
          and "\x00" in case.body["name"])
         or (case.operation.path == "/api/experiments/{experiment_id}/runs/{run_id}/unassign"
             and isinstance(case.body, dict) and isinstance(case.body.get("reason"), str)
             and "\x00" in case.body["reason"])
         or (case.operation.path in {"/api/experiments/facets", "/api/experiments/owners"}
             and "\x00" in (case.query or {}).get("search", "")))
        and response.status_code == 500 and response.text == "Internal Server Error"
    )



def _export_validation(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/export"
        and response.status_code == 422
        and response.json() == {"detail": {"code": "invalid_export_selection"}}
    )


KNOWN = (
    ("undeclared-status", _malformed_create),
    ("server-error", _overflow), ("undeclared-status", _overflow),
    ("body-schema", _batch_validation),
    ("body-schema", _summary_validation), ("body-schema", _export_validation), ("undeclared-status", _duplicate_created),
    ("undeclared-status", _transition_conflict),
    ("server-error", _storage_nul), ("undeclared-status", _storage_nul),
)

