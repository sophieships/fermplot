"""Precise confirmed-defect exclusions for experiment core contract cases."""

import pytest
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


OFFSET_PINS = [
    "/api/experiments",
    "/api/experiments/facets",
    "/api/experiments/owners",
    "/api/experiments/{experiment_id}/activity",
]


NOT_FOUND_PINS = [
    "GET /api/experiments/{experiment_id}",
    "GET /api/experiments/{experiment_id}/activity",
    "GET /api/experiments/{experiment_id}/effects",
    "GET /api/experiments/{experiment_id}/export",
    "GET /api/experiments/{experiment_id}/summary",
    "PATCH /api/experiments/{experiment_id}",
    "POST /api/experiments",
    "POST /api/experiments/move-runs",
    "POST /api/experiments/{experiment_id}/duplicate",
    "POST /api/experiments/{experiment_id}/runs",
    "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign",
    "POST /api/experiments/{experiment_id}/transitions",
]


BATCH_VALIDATION_PINS = [
    pytest.param("move-runs", id="move-runs"),
    pytest.param("{experiment_id}/runs", id="{experiment_id}/runs"),
    pytest.param("{experiment_id}/duplicate", id="{experiment_id}/duplicate"),
    pytest.param("{experiment_id}/transitions", id="{experiment_id}/transitions"),
]


COMMAND_STATUS_PINS = [
    pytest.param("duplicate", {"name": "Conformance follow-up"}, 201, None, id="duplicate-body0"),
    pytest.param(
        "transitions",
        {"action": "complete", "conclusion": "Conformance"},
        409,
        {"detail": {"code": "experiment_transition_conflict"}},
        id="transitions-body1",
    ),
]


STORAGE_NUL_PINS = ["create", "facets", "owners", "unassign"]


MISSING_REFERENCE_ID = "00000000-0000-4000-8000-ffffffffffff"
FINAL_BRANCH_REQUESTS = {
    "unassign-list-body": ("POST /api/experiments/{experiment_id}/runs/{run_id}/unassign", [], {}),
    "unassign-missing-reason-extra-key": (
        "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign",
        {"": None},
        {},
    ),
    "patch-program-nul": (
        "PATCH /api/experiments/{experiment_id}",
        {"program": "\x00", "change_reason": "correction"},
        {},
        "body",
        "program",
    ),
    "unassign-null-body": (
        "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign",
        b"null",
        {},
    ),
    "create-program-nul": (
        "POST /api/experiments",
        {"name": "0", "experiment_type": "other", "program": "\x00"},
        {},
        "body",
        "program",
    ),
    "patch-objective-nul": (
        "PATCH /api/experiments/{experiment_id}",
        {"objective": "\x00", "change_reason": "correction"},
        {},
        "body",
        "objective",
    ),
    "unassign-reason-missing": (
        "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign",
        {},
        {},
    ),
    "summary-recorded-factor-missing": (
        "GET /api/experiments/{experiment_id}/summary",
        None,
        {"condition_kind": "recorded", "factor_id": MISSING_REFERENCE_ID},
    ),
    "search-nul": ("GET /api/experiments", None, {"search": "\x00"}, "query", "search"),
    "predecessor-missing": (
        "POST /api/experiments",
        {"name": "Conformance", "experiment_type": "other", "predecessor_id": MISSING_REFERENCE_ID},
        {},
    ),
    "description-nul": (
        "PATCH /api/experiments/{experiment_id}",
        {"description": "\x00", "change_reason": "correction"},
        {},
        "body",
        "description",
    ),
    "duplicate-unit-missing": (
        "POST /api/experiments/{experiment_id}/duplicate",
        {"name": "Conformance", "unit_ids": [MISSING_REFERENCE_ID]},
        {},
    ),
    "export-unit-missing": (
        "GET /api/experiments/{experiment_id}/export",
        None,
        {"unit_ids": [MISSING_REFERENCE_ID]},
    ),
    "unassign-whitespace": (
        "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign",
        {"reason": "\x85"},
        {},
    ),
    "summary-response-missing": (
        "GET /api/experiments/{experiment_id}/summary",
        None,
        {"response_ids": [MISSING_REFERENCE_ID]},
    ),
    "create-description-nul": (
        "POST /api/experiments",
        {"name": "0", "experiment_type": "other", "description": "\x00"},
        {},
        "body",
        "description",
    ),
    "patch-name-nul": (
        "PATCH /api/experiments/{experiment_id}",
        {"name": "\x00", "change_reason": "correction"},
        {},
        "body",
        "name",
    ),
    "duplicate-override-missing": (
        "POST /api/experiments/{experiment_id}/duplicate",
        {"name": "0", "sample_role_overrides": {MISSING_REFERENCE_ID: "blank"}},
        {},
    ),
    "unassign-invalid-json": (
        "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign",
        b"\x00",
        {},
    ),
    "summary-factor-missing": (
        "GET /api/experiments/{experiment_id}/summary",
        None,
        {"condition_kind": "planned", "factor_id": MISSING_REFERENCE_ID},
    ),
    "create-objective-nul": (
        "POST /api/experiments",
        {"name": "0", "experiment_type": "other", "objective": "\x00"},
        {},
        "body",
        "objective",
    ),
    "patch-predecessor-missing": (
        "PATCH /api/experiments/{experiment_id}",
        {"predecessor_id": MISSING_REFERENCE_ID, "change_reason": "correction"},
        {},
    ),
    "unassign-reason-long": (
        "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign",
        {"reason": "\r" + "a" * 2000},
        {},
    ),
    "summary-run-missing": (
        "GET /api/experiments/{experiment_id}/summary",
        None,
        {"run_ids": [MISSING_REFERENCE_ID]},
    ),
    "effects-response-missing": (
        "GET /api/experiments/{experiment_id}/effects",
        None,
        {"response_ids": [MISSING_REFERENCE_ID]},
    ),
    "effects-response-repeated": (
        "GET /api/experiments/{experiment_id}/effects",
        None,
        {"response_ids": [MISSING_REFERENCE_ID] * 2},
    ),
}
