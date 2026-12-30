"""Precise confirmed-defect exclusions for experiment core contract cases."""

from sqlalchemy import String, cast
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    Experiment,
    ExperimentCompletionSnapshot,
    ExperimentDesignUnit,
    ExperimentReferenceRun,
    ExperimentResponseDefinition,
    FactorDefinition,
    Run,
    WorkspaceMembership,
)
from tests.contract_conformance._harness import operation_key

NOT_FOUND_KEYS = {
    "GET /api/experiments/{experiment_id}",
    "POST /api/experiments",
    "PATCH /api/experiments/{experiment_id}",
    "GET /api/experiments/{experiment_id}/export",
    "GET /api/experiments/{experiment_id}/activity",
    "GET /api/experiments/{experiment_id}/summary",
    "GET /api/experiments/{experiment_id}/effects",
    "POST /api/experiments/{experiment_id}/duplicate",
    "POST /api/experiments/{experiment_id}/runs",
    "POST /api/experiments/move-runs",
    "POST /api/experiments/{experiment_id}/transitions",
    "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign",
}


def _not_found(case, response, *, identifiers, engine):
    if not (
        operation_key(case.operation) in NOT_FOUND_KEYS
        and response.status_code == 404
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
            return (
                db.query(model)
                .filter(
                    cast(model.id, String) == value,
                    model.workspace_id == DEVELOPMENT_SANDBOX_ID,
                    *(
                        cast(getattr(model, name), String) == str(item)
                        for name, item in scope.items()
                    ),
                )
                .first()
                is None
            )

        key = operation_key(case.operation)
        if key in {
            "POST /api/experiments",
            "PATCH /api/experiments/{experiment_id}",
            "POST /api/experiments/{experiment_id}/duplicate",
        }:
            if absent(WorkspaceMembership, body.get("owner_membership_id")):
                return True
            if key in {
                "POST /api/experiments",
                "PATCH /api/experiments/{experiment_id}",
            } and absent(
                Experiment,
                body.get("predecessor_id"),
            ):
                return True
            if key.endswith("/duplicate"):
                return any(
                    absent(ExperimentDesignUnit, unit_id, experiment_id=path.get("experiment_id"))
                    for unit_id in [
                        *(body.get("unit_ids") or []),
                        *(body.get("sample_role_overrides") or {}),
                    ]
                )
            return False
        if key == "POST /api/experiments/move-runs":
            return any(
                absent(Experiment, item.get("experiment_id"))
                for item in body.get("moves", [])
                if isinstance(item, dict)
            )
        if key == "POST /api/experiments/{experiment_id}/runs":
            return any(
                absent(Run, item.get("run_id"))
                for item in body.get("bindings", [])
                if isinstance(item, dict)
            )

        def selection_absent():
            return (
                any(
                    db.query(ExperimentReferenceRun)
                    .filter(
                        cast(ExperimentReferenceRun.run_id, String) == str(run_id),
                        cast(ExperimentReferenceRun.experiment_id, String)
                        == path.get("experiment_id"),
                        ExperimentReferenceRun.workspace_id == DEVELOPMENT_SANDBOX_ID,
                    )
                    .first()
                    is None
                    for run_id in (query.get("reference_run_ids") or [])
                )
                or any(absent(Run, run_id) for run_id in (query.get("run_ids") or []))
                or any(
                    absent(
                        ExperimentResponseDefinition,
                        response_id,
                        experiment_id=path.get("experiment_id"),
                    )
                    for response_id in (query.get("response_ids") or [])
                )
            )

        if key == "GET /api/experiments/{experiment_id}/effects":
            return selection_absent()
        if key == "GET /api/experiments/{experiment_id}/export":
            return (
                absent(
                    ExperimentCompletionSnapshot,
                    query.get("completion_snapshot_id"),
                    experiment_id=path.get("experiment_id"),
                )
                or any(
                    absent(ExperimentDesignUnit, unit_id, experiment_id=path.get("experiment_id"))
                    for unit_id in (query.get("unit_ids") or [])
                )
                or (query.get("representation") == "matrix" and selection_absent())
            )
        if key == "GET /api/experiments/{experiment_id}/summary":
            return selection_absent() or (
                query.get("condition_kind") in {"planned", "recorded"}
                and absent(
                    FactorDefinition,
                    query.get("factor_id"),
                    experiment_id=path.get("experiment_id"),
                )
            )
    return False


def _batch_validation(case, response):
    return (
        case.operation.path
        in {
            "/api/experiments/move-runs",
            "/api/experiments/{experiment_id}/runs",
            "/api/experiments/{experiment_id}/duplicate",
            "/api/experiments/{experiment_id}/transitions",
            "/api/experiments/{experiment_id}/runs/{run_id}/unassign",
        }
        and response.status_code == 422
        and isinstance(response.json().get("detail"), dict)
        and response.json()["detail"].get("code") == "design_validation_failed"
    )


def _summary_validation(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/summary"
        and response.status_code == 422
        and response.json()
        == {
            "detail": {
                "code": "invalid_summary_selection",
                "message": "The selection is invalid for this summary.",
            }
        }
    )


def _export_validation(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/export"
        and response.status_code == 422
        and response.json()
        == {
            "detail": {
                "code": "invalid_export_selection",
                "message": "The selection is invalid for this export representation.",
            }
        }
    )


KNOWN = (
    ("body-schema", _batch_validation),
    ("body-schema", _summary_validation),
    ("body-schema", _export_validation),
)
