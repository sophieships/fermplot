"""Precise confirmed-defect exclusions for experiment core contract cases."""

import pytest

from sqlalchemy import String, cast
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    Experiment, ExperimentCompletionSnapshot, ExperimentDesignUnit, ExperimentReferenceRun,
    ExperimentResponseDefinition, FactorDefinition, Run, WorkspaceMembership,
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
            if absent(WorkspaceMembership, body.get("owner_membership_id")):
                return True
            if key in {"POST /api/experiments", "PATCH /api/experiments/{experiment_id}"} and absent(
                Experiment, body.get("predecessor_id"),
            ):
                return True
            if key.endswith("/duplicate"):
                return any(absent(ExperimentDesignUnit, unit_id, experiment_id=path.get("experiment_id"))
                           for unit_id in [*(body.get("unit_ids") or []),
                                           *(body.get("sample_role_overrides") or {})])
            return False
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
            return (
                absent(ExperimentCompletionSnapshot, query.get("completion_snapshot_id"),
                       experiment_id=path.get("experiment_id"))
                or any(absent(ExperimentDesignUnit, unit_id, experiment_id=path.get("experiment_id"))
                       for unit_id in (query.get("unit_ids") or []))
            )
        if key == "GET /api/experiments/{experiment_id}/summary":
            return any(
                db.query(ExperimentReferenceRun).filter(
                    cast(ExperimentReferenceRun.run_id, String) == str(run_id),
                    cast(ExperimentReferenceRun.experiment_id, String) == path.get("experiment_id"),
                    ExperimentReferenceRun.workspace_id == DEVELOPMENT_SANDBOX_ID,
                ).first() is None
                for run_id in (query.get("reference_run_ids") or [])
            ) or any(absent(Run, run_id)
                     for run_id in (query.get("run_ids") or [])) or any(absent(ExperimentResponseDefinition, response_id, experiment_id=path.get("experiment_id"))
                     for response_id in (query.get("response_ids") or [])) or (
                         query.get("condition_kind") in {"planned", "recorded"}
                         and absent(FactorDefinition, query.get("factor_id"), experiment_id=path.get("experiment_id"))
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
          and isinstance(case.body, dict)
          and any(isinstance(case.body.get(field), str) and "\x00" in case.body[field]
                  for field in (("name", "description", "objective", "program") if case.operation.path == "/api/experiments" else ("name",))))
         or (case.operation.path == "/api/experiments/{experiment_id}/runs/{run_id}/unassign"
             and isinstance(case.body, dict) and isinstance(case.body.get("reason"), str)
             and "\x00" in case.body["reason"])
         or (operation_key(case.operation) == "PATCH /api/experiments/{experiment_id}"
             and isinstance(case.body, dict)
             and any(isinstance(case.body.get(field), str) and "\x00" in case.body[field]
                     for field in ("name", "description", "objective", "program")))
         or (case.operation.path in {"/api/experiments", "/api/experiments/facets", "/api/experiments/owners"}
             and "\x00" in (case.query or {}).get("search", "")))
        and response.status_code == 500 and response.text == "Internal Server Error"
    )



def _export_validation(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/export"
        and response.status_code == 422
        and response.json() == {"detail": {"code": "invalid_export_selection"}}
    )



def _unassign_whitespace(case, response):
    if not (
        case.operation.path == "/api/experiments/{experiment_id}/runs/{run_id}/unassign"
        and isinstance(case.body, dict) and response.status_code == 422
        and isinstance(response.json().get("detail"), dict)
        and response.json()["detail"].get("code") == "design_validation_failed"
    ):
        return False
    if "reason" not in case.body:
        if case.body == {"": None}:
            return response.json() == {"detail": {"code": "design_validation_failed", "errors": [
                {"pointer": "/reason", "code": "missing"}, {"pointer": "/", "code": "extra_forbidden"},
            ], "error_total": 2}}
        return response.json() == {"detail": {"code": "design_validation_failed",
            "errors": [{"pointer": "/reason", "code": "missing"}], "error_total": 1}}
    reason = case.body["reason"]
    return isinstance(reason, str) and (
        not reason.strip() or (len(reason) > 2000
            and response.json() == {"detail": {"code": "design_validation_failed",
                "errors": [{"pointer": "/reason", "code": "string_too_long"}], "error_total": 1}})
    )



def _unassign_invalid_json(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/runs/{run_id}/unassign"
        and isinstance(case.body, bytes) and response.status_code == 422
        and response.json() == {"detail": {"code": "design_validation_failed",
            "errors": [{"pointer": "/0", "code": "json_invalid"}], "error_total": 1}}
    )



def _unassign_null_body(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/runs/{run_id}/unassign"
        and (case.body is None or case.body == b"null") and response.status_code == 422
        and response.json() == {"detail": {"code": "design_validation_failed",
            "errors": [{"pointer": "/", "code": "missing"}], "error_total": 1}}
    )



def _unassign_list_body(case, response):
    return (
        case.operation.path == "/api/experiments/{experiment_id}/runs/{run_id}/unassign"
        and isinstance(case.body, list) and response.status_code == 422
        and response.json() == {"detail": {"code": "design_validation_failed",
            "errors": [{"pointer": "/", "code": "model_attributes_type"}], "error_total": 1}}
    )


KNOWN = (
    ("undeclared-status", _malformed_create),
    ("server-error", _overflow), ("undeclared-status", _overflow),
    ("body-schema", _batch_validation), ("body-schema", _unassign_whitespace),
    ("body-schema", _unassign_invalid_json), ("body-schema", _unassign_null_body),
    ("body-schema", _unassign_list_body),
    ("body-schema", _summary_validation), ("body-schema", _export_validation), ("undeclared-status", _duplicate_created),
    ("undeclared-status", _transition_conflict),
    ("server-error", _storage_nul), ("undeclared-status", _storage_nul),
)



MALFORMED_JSON_PINS = [
    pytest.param('POST',
                 id='POST', marks=pytest.mark.xfail(strict=True, reason='#1561')),
    pytest.param('PATCH',
                 id='PATCH', marks=pytest.mark.xfail(strict=True, reason='#1561')),
]


OFFSET_PINS = [
    pytest.param('/api/experiments',
                 id='/api/experiments', marks=pytest.mark.xfail(strict=True, reason='#1577')),
    pytest.param('/api/experiments/facets',
                 id='/api/experiments/facets', marks=pytest.mark.xfail(strict=True, reason='#1575')),
    pytest.param('/api/experiments/owners',
                 id='/api/experiments/owners', marks=pytest.mark.xfail(strict=True, reason='#1576')),
    pytest.param('/api/experiments/{experiment_id}/activity',
                 id='/api/experiments/{experiment_id}/activity', marks=pytest.mark.xfail(strict=True, reason='#1574')),
]


NOT_FOUND_PINS = [
    pytest.param('GET /api/experiments/{experiment_id}',
                 id='GET /api/experiments/{experiment_id}', marks=pytest.mark.xfail(strict=True, reason='#1589')),
    pytest.param('GET /api/experiments/{experiment_id}/activity',
                 id='GET /api/experiments/{experiment_id}/activity', marks=pytest.mark.xfail(strict=True, reason='#1573')),
    pytest.param('GET /api/experiments/{experiment_id}/export',
                 id='GET /api/experiments/{experiment_id}/export', marks=pytest.mark.xfail(strict=True, reason='#1592')),
    pytest.param('GET /api/experiments/{experiment_id}/summary',
                 id='GET /api/experiments/{experiment_id}/summary', marks=pytest.mark.xfail(strict=True, reason='#1573')),
    pytest.param('PATCH /api/experiments/{experiment_id}',
                 id='PATCH /api/experiments/{experiment_id}', marks=pytest.mark.xfail(strict=True, reason='#1573')),
    pytest.param('POST /api/experiments',
                 id='POST /api/experiments', marks=pytest.mark.xfail(strict=True, reason='#1573')),
    pytest.param('POST /api/experiments/move-runs',
                 id='POST /api/experiments/move-runs', marks=pytest.mark.xfail(strict=True, reason='#1586')),
    pytest.param('POST /api/experiments/{experiment_id}/duplicate',
                 id='POST /api/experiments/{experiment_id}/duplicate', marks=pytest.mark.xfail(strict=True, reason='#1573')),
    pytest.param('POST /api/experiments/{experiment_id}/runs',
                 id='POST /api/experiments/{experiment_id}/runs', marks=pytest.mark.xfail(strict=True, reason='#1581')),
    pytest.param('POST /api/experiments/{experiment_id}/runs/{run_id}/unassign',
                 id='POST /api/experiments/{experiment_id}/runs/{run_id}/unassign', marks=pytest.mark.xfail(strict=True, reason='#1573')),
    pytest.param('POST /api/experiments/{experiment_id}/transitions',
                 id='POST /api/experiments/{experiment_id}/transitions', marks=pytest.mark.xfail(strict=True, reason='#1573')),
]


BATCH_VALIDATION_PINS = [
    pytest.param('move-runs',
                 id='move-runs', marks=pytest.mark.xfail(strict=True, reason='#1571')),
    pytest.param('{experiment_id}/runs',
                 id='{experiment_id}/runs', marks=pytest.mark.xfail(strict=True, reason='#1571')),
    pytest.param('{experiment_id}/duplicate',
                 id='{experiment_id}/duplicate', marks=pytest.mark.xfail(strict=True, reason='#1571')),
    pytest.param('{experiment_id}/transitions',
                 id='{experiment_id}/transitions', marks=pytest.mark.xfail(strict=True, reason='#1571')),
]


COMMAND_STATUS_PINS = [
    pytest.param('duplicate', {'name': 'Conformance follow-up'},
                 id='duplicate-body0', marks=pytest.mark.xfail(strict=True, reason='#1583')),
    pytest.param('transitions', {'action': 'complete', 'conclusion': 'Conformance'},
                 id='transitions-body1', marks=pytest.mark.xfail(strict=True, reason='#1591')),
]


STORAGE_NUL_PINS = [
    pytest.param('create',
                 id='create', marks=pytest.mark.xfail(strict=True, reason='#1579')),
    pytest.param('facets',
                 id='facets', marks=pytest.mark.xfail(strict=True, reason='#1585')),
    pytest.param('owners',
                 id='owners', marks=pytest.mark.xfail(strict=True, reason='#1588')),
    pytest.param('unassign',
                 id='unassign', marks=pytest.mark.xfail(strict=True, reason='#1582')),
]


MALFORMED_COMMANDS_PINS = [
    pytest.param('/api/experiments/move-runs',
                 id='/api/experiments/move-runs', marks=pytest.mark.xfail(strict=True, reason='#1561')),
    pytest.param('/api/experiments/{experiment_id}/duplicate',
                 id='/api/experiments/{experiment_id}/duplicate', marks=pytest.mark.xfail(strict=True, reason='#1561')),
    pytest.param('/api/experiments/{experiment_id}/runs',
                 id='/api/experiments/{experiment_id}/runs', marks=pytest.mark.xfail(strict=True, reason='#1561')),
    pytest.param('/api/experiments/{experiment_id}/runs/{run_id}/unassign',
                 id='/api/experiments/{experiment_id}/runs/{run_id}/unassign', marks=pytest.mark.xfail(strict=True, reason='#1561')),
    pytest.param('/api/experiments/{experiment_id}/transitions',
                 id='/api/experiments/{experiment_id}/transitions', marks=pytest.mark.xfail(strict=True, reason='#1561')),
]


MISSING_REFERENCE_ID = "00000000-0000-4000-8000-ffffffffffff"
FINAL_BRANCH_REQUESTS = {
    'unassign-list-body': ('POST /api/experiments/{experiment_id}/runs/{run_id}/unassign', [], {}),
    'unassign-missing-reason-extra-key': ('POST /api/experiments/{experiment_id}/runs/{run_id}/unassign', {'': None}, {}),
    'patch-program-nul': ('PATCH /api/experiments/{experiment_id}', {'program': '\x00'}, {}),
    'unassign-null-body': ('POST /api/experiments/{experiment_id}/runs/{run_id}/unassign', b'null', {}),
    'create-program-nul': ('POST /api/experiments', {'name': '0', 'experiment_type': 'other', 'program': '\x00'}, {}),
    'patch-objective-nul': ('PATCH /api/experiments/{experiment_id}', {'objective': '\x00'}, {}),
    'unassign-reason-missing': ('POST /api/experiments/{experiment_id}/runs/{run_id}/unassign', {}, {}),
    'summary-recorded-factor-missing': ('GET /api/experiments/{experiment_id}/summary', None,
        {'condition_kind': 'recorded', 'factor_id': MISSING_REFERENCE_ID}),
    'search-nul': ('GET /api/experiments', None, {'search': '\x00'}),
    'predecessor-missing': ('POST /api/experiments', {'name': 'Conformance', 'experiment_type': 'other', 'predecessor_id': MISSING_REFERENCE_ID}, {}),
    'description-nul': ('PATCH /api/experiments/{experiment_id}', {'description': '\x00'}, {}),
    'duplicate-unit-missing': ('POST /api/experiments/{experiment_id}/duplicate', {'name': 'Conformance', 'unit_ids': [MISSING_REFERENCE_ID]}, {}),
    'export-unit-missing': ('GET /api/experiments/{experiment_id}/export', None, {'unit_ids': [MISSING_REFERENCE_ID]}),
    'unassign-whitespace': ('POST /api/experiments/{experiment_id}/runs/{run_id}/unassign', {'reason': '\x85'}, {}),
    'summary-response-missing': ('GET /api/experiments/{experiment_id}/summary', None, {'response_ids': [MISSING_REFERENCE_ID]}),
    'create-description-nul': ('POST /api/experiments', {'name': '0', 'experiment_type': 'other', 'description': '\x00'}, {}),
    'patch-name-nul': ('PATCH /api/experiments/{experiment_id}', {'name': '\x00'}, {}),
    'duplicate-override-missing': ('POST /api/experiments/{experiment_id}/duplicate', {'name': '0', 'sample_role_overrides': {MISSING_REFERENCE_ID: 'blank'}}, {}),
    'unassign-invalid-json': ('POST /api/experiments/{experiment_id}/runs/{run_id}/unassign', b'\x00', {}),
    'summary-factor-missing': ('GET /api/experiments/{experiment_id}/summary', None, {'condition_kind': 'planned', 'factor_id': MISSING_REFERENCE_ID}),
    'create-objective-nul': ('POST /api/experiments', {'name': '0', 'experiment_type': 'other', 'objective': '\x00'}, {}),
    'patch-predecessor-missing': ('PATCH /api/experiments/{experiment_id}', {'predecessor_id': MISSING_REFERENCE_ID}, {}),
    'unassign-reason-long': ('POST /api/experiments/{experiment_id}/runs/{run_id}/unassign', {'reason': 'a' * 2001}, {}),
    'summary-run-missing': ('GET /api/experiments/{experiment_id}/summary', None, {'run_ids': [MISSING_REFERENCE_ID]}),
}
