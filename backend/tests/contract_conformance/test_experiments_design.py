"""Golden-contract coverage for experiment design and retained milestones."""

from uuid import uuid4

import pytest
from hypothesis import given
from schemathesis.core import NOT_SET
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.models.domain import Run
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    missing_refusals,
    operation_key,
    operations,
    refusal,
    registered,
    send,
    settings,
)
from tests.planning_fixtures import _design_edit, _design_seed, _transition

pytestmark = pytest.mark.integration
OPERATIONS = [
    op
    for op in operations(tag="experiments")
    if any(
        f"/{part}" in op.path
        for part in (
            "conditions",
            "design-units",
            "factors",
            "matrix",
            "reference-runs",
            "treatments",
            "completion-snapshots",
        )
    )
]


@pytest.fixture
def design_world(series_study, authed_client):
    client = authed_client(series_study)
    experiment_id, factors, units = _design_seed(client)
    assigned = _design_edit(
        client,
        experiment_id,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": units[0]["id"],
                    "factor_id": factors[0]["id"],
                    "kind": "planned",
                    "value_numeric": "7.2",
                }
            ]
        },
    )
    assert assigned.status_code == 200, assigned.text
    referenced = client.post(
        f"/api/experiments/{experiment_id}/reference-runs",
        headers={
            **authorized_headers(series_study.actor),
            "Idempotency-Key": str(uuid4()),
            "If-Match": client.get(f"/api/experiments/{experiment_id}").headers["ETag"],
        },
        json={"run_id": str(series_study.run_ids[0]), "label": "Reference", "position": 1},
    )
    assert referenced.status_code == 200, referenced.text
    completed = _transition(
        client,
        series_study.experiment_id,
        {
            "action": "complete",
            "conclusion": "Observed completion.",
            "acknowledge_incomplete": True,
            "reason": "No authored responses.",
        },
    )
    assert completed.status_code == 200, completed.text
    snapshots = client.get(f"/api/experiments/{series_study.experiment_id}/completion-snapshots")
    assert snapshots.status_code == 200, snapshots.text
    return client, experiment_id, snapshots.json()["snapshots"][0]["id"]


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_experiments_design(operation, series_study, design_world, ids):
    client, experiment_id, snapshot_id = design_world
    snapshot_operation = "/completion-snapshots" in operation.path
    identifiers = ids(
        series_study,
        experiment_id=series_study.experiment_id if snapshot_operation else experiment_id,
        snapshot_id=snapshot_id,
    )
    headers = authorized_headers(series_study.actor)
    existing_ids = {values[0] for values in identifiers.values()} | {
        str(experiment_id),
        str(series_study.experiment_id),
        *(str(run_id) for run_id in series_study.run_ids),
    }
    for resource in ("factors", "design-units", "conditions"):
        existing_ids.update(
            _reference_ids(client.get(f"/api/experiments/{experiment_id}/{resource}").json())
        )
    response_ids = set()
    home_run_ids = set()
    if operation.path.endswith("/matrix"):
        responses = client.get(f"/api/experiments/{experiment_id}/responses")
        assert responses.status_code == 200, responses.text
        response_ids = {row["id"] for row in responses.json()["responses"]}
        with Session(series_study.engine) as db:
            home_run_ids = {
                str(run_id)
                for run_id in db.scalars(
                    select(Run.id).where(
                        Run.workspace_id == active_workspace(series_study.actor).id,
                        Run.experiment_id == experiment_id,
                    )
                )
            }

    def not_found(case, response):
        return _missing_resource(case, response, existing_ids) or _missing_matrix_reference(
            case,
            response,
            {str(series_study.run_ids[0])},
            response_ids,
            home_run_ids,
        )

    def prepare(case, client):
        if case.method.upper() in {"POST", "PUT"}:
            case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
            parent = case.path_parameters["experiment_id"]
            response = client.get(f"/api/experiments/{parent}")
            if response.status_code == 200:
                case.headers["If-Match"] = response.headers["ETag"]

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare, known=KNOWN, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare, known=KNOWN, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(
            case, client, invalid_body=True, prepare=prepare, known=KNOWN, not_found=not_found
        )

    valid()
    missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


def _reference_ids(value):
    if isinstance(value, dict):
        identifiers = set()
        for key, item in value.items():
            if (key == "id" or key.endswith(("_id", "_ids"))) and isinstance(item, str):
                identifiers.add(item)
            identifiers.update(_reference_ids(item))
        return identifiers
    if isinstance(value, list):
        return set().union(*(_reference_ids(item) for item in value))
    return set()


def _missing_resource(case, response, existing_ids):
    if response.status_code != 404 or response.json() != {"detail": {"code": "not_found"}}:
        return False
    references = _reference_ids(case.path_parameters or {})
    references.update(_reference_ids(case.query or {}))
    references.update(_reference_ids(case.body))
    return bool(references - existing_ids)


def _missing_matrix_reference(case, response, reference_ids, response_ids, home_run_ids):
    query = case.query or {}
    missing = set(query.get("reference_run_ids") or []) - reference_ids
    missing.update(set(query.get("response_ids") or []) - response_ids)
    selected_references = set(query.get("reference_run_ids") or []) & reference_ids
    missing.update(set(query.get("run_ids") or []) - (home_run_ids | selected_references))
    return (
        case.method == "GET"
        and case.operation.path == "/api/experiments/{experiment_id}/matrix"
        and response.status_code == 404
        and response.json() == {"detail": {"code": "not_found"}}
        and bool(missing)
    )


def _custom_validation(case, response):
    if response.status_code != 422:
        return False
    detail = response.json().get("detail")
    if not isinstance(detail, dict):
        return False
    code = detail.get("code")
    if operation_key(case.operation) in BATCH_VALIDATION_OPERATIONS:
        return code == "design_validation_failed" and isinstance(detail.get("errors"), list)
    if case.operation.path.endswith("/design-units"):
        query = case.query or {}
        return (
            code == "unit_filter_conflict"
            and query.get("unit_id") is not None
            and query.get("unit_ids") is not None
        )
    if not case.operation.path.endswith("/matrix"):
        return False
    if code == "invalid_matrix_selection":
        return True
    query = case.query or {}
    return (
        response.json() == {"detail": {"code": "matrix_sort_response_not_selected"}}
        and query.get("sort_response_id") is not None
        and query["sort_response_id"] not in (query.get("response_ids") or [])
    )


BATCH_VALIDATION_OPERATIONS = {
    operation_key(op) for op in OPERATIONS if op.method in {"put", "post"}
}


KNOWN = (("body-schema", _custom_validation),)


MISSING = str(uuid4())
DESIGN = "/api/experiments/{experiment_id}"


@pytest.fixture
def design_requests(series_study, design_world):
    """Return the client, its headers with a current ETag, and the design's rows."""
    client, experiment_id, snapshot_id = design_world
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    rows = {
        "experiment_id": experiment_id,
        "run_id": series_study.run_ids[0],
        "snapshot_id": snapshot_id,
    }
    return client, {**authorized_headers(series_study.actor), "If-Match": etag}, rows


def test_design_requests_for_a_missing_row_answer_not_found(design_requests):
    client, headers, rows = design_requests
    retire = {"id": MISSING, "retire": True}
    clear = {"unit_id": MISSING, "factor_id": MISSING, "kind": "planned", "clear": True}
    bodies = {
        f"PUT {DESIGN}/conditions": {"assignments": [clear]},
        f"PUT {DESIGN}/factors": {"factors": [retire]},
        f"PUT {DESIGN}/design-units": {"units": [retire]},
        f"POST {DESIGN}/reference-runs": {"run_id": MISSING, "label": "Reference", "position": 1},
        f"POST {DESIGN}/reference-runs/{{run_id}}/remove": {},
    }
    answers = missing_refusals(client, headers, OPERATIONS, rows, bodies)
    for key in list(bodies)[:-1]:
        answers[key] = refusal(send(client, headers, key, path=rows, body=bodies[key]))
    for name in ("reference_run_ids", "response_ids", "run_ids"):
        response = send(client, headers, f"GET {DESIGN}/matrix", path=rows, query={name: [MISSING]})
        answers[name] = refusal(response)

    assert answers == dict.fromkeys(answers, (404, "not_found"))


def test_design_refusals_conform(design_requests):
    client, headers, rows = design_requests
    reference = {"run_id": str(rows["run_id"]), "label": "Reference", "position": 1.0}
    invalid = (422, "design_validation_failed")
    for key, query, body, expected in (
        (f"PUT {DESIGN}/conditions", None, {"assignments": [{}]}, invalid),
        (f"PUT {DESIGN}/factors", None, {"factors": [{}]}, invalid),
        (f"PUT {DESIGN}/design-units", None, {"units": [{}]}, invalid),
        (f"POST {DESIGN}/reference-runs", None, reference, invalid),
        (f"POST {DESIGN}/reference-runs/{{run_id}}/remove", None, {"unknown": True}, invalid),
        (
            f"GET {DESIGN}/design-units",
            {"unit_id": MISSING, "unit_ids": [MISSING]},
            NOT_SET,
            (422, "unit_filter_conflict"),
        ),
        (
            f"GET {DESIGN}/matrix",
            {"factor_version_ids": ""},
            NOT_SET,
            (422, "invalid_matrix_selection"),
        ),
        (
            f"GET {DESIGN}/matrix",
            {"sort_response_id": MISSING},
            NOT_SET,
            (422, "matrix_sort_response_not_selected"),
        ),
    ):
        response = send(client, headers, key, path=rows, query=query, body=body, known=KNOWN)
        assert refusal(response) == expected, (key, query)

    treatments = send(client, headers, f"GET {DESIGN}/treatments", path=rows)
    [entry] = treatments.json()["treatments"]
    assert (entry["kind"], entry["run_ids"]) == ("reference_run", [str(rows["run_id"])])
