"""Artifact requests checked against the committed OpenAPI contract."""

from uuid import UUID, uuid4

import pytest
from hypothesis import given

from app.services import scientific_admission
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _detail,
    _job,
    _kpi_spec,
    _markdown_spec,
    _timeseries_spec,
    cancel_request,
)
from tests.contract_conformance._artifact_conditions import (
    known_artifact_defect,
    missing_artifact_case,
    missing_artifact_target,
    validation_case,
)
from tests.contract_conformance._harness import (
    assert_nul_refused,
    authorized_headers,
    cases,
    check_case,
    operations,
    registered,
    schema,
    settings,
)

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="artifacts")


@pytest.fixture(autouse=True)
def preparation_budget(monkeypatch):
    """Allow generated examples to share the study without exhausting minute quotas."""
    for scope in scientific_admission.PREPARATION_MINUTE_LIMITS:
        monkeypatch.setitem(scientific_admission.PREPARATION_MINUTE_LIMITS, scope, 100000)


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_artifacts(operation, artifact_study, authed_client, ids):
    """Exercise valid, invalid-body and absent-resource artifact requests."""
    study = artifact_study
    client = authed_client(study)
    artifact_id = _created_artifact(study, _markdown_spec())
    detail = _detail(study, artifact_id)
    asynchronous_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, asynchronous_id)
    assert accepted.status_code == 202, accepted.text
    identifiers = ids(
        study,
        artifact_id=artifact_id,
        version_id=detail["head_version"]["id"],
        materialization_id=detail["head_materialization"]["id"],
        request_id=accepted.json()["result"]["id"],
    )
    headers = authorized_headers(study.actor)
    known = tuple(
        (cls, known_artifact_defect) for cls in ("undeclared-status", "body-schema", "server-error")
    )

    def not_found(case, response):
        return missing_artifact_target(case, response, study, identifiers)

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        if case.operation.path.endswith("/archive"):
            case.path_parameters["artifact_id"] = str(_created_artifact(study, _markdown_spec()))
        if "artifact_id" in (case.path_parameters or {}) and case.method.upper() == "POST":
            case.headers["If-Match"] = study.etag(case.path_parameters["artifact_id"])

    def exercise_pass(absent, invalid_body):
        @settings
        @given(
            case=cases(
                operation, identifiers, missing=absent, invalid_body=invalid_body, headers=headers
            )
        )
        def exercise(case):
            if absent:
                case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
            check_case(
                case,
                client,
                invalid_body=invalid_body,
                prepare=None if absent else prepare,
                known=known,
                not_found=not_found,
            )

        exercise()

    for absent, invalid_body in ((False, False), (True, False), (False, True)):
        if absent and not operation.path_parameters:
            continue
        if invalid_body and not any(body.is_negatable for body in operation.body):
            continue
        exercise_pass(absent, invalid_body)


@pytest.mark.parametrize(
    "path,parameter",
    [
        pytest.param("/api/artifact-materialization-requests/{request_id}", "request_id"),
        pytest.param("/api/artifact-materializations/{materialization_id}", "materialization_id"),
        pytest.param("/api/artifacts/{artifact_id}", "artifact_id"),
    ],
)
def test_pin_missing_object(path, parameter, artifact_study, authed_client):
    """An absent saved artifact object answers a declared 404."""
    case = schema[path]["get"].Case(
        path_parameters={parameter: str(uuid4())}, headers=authorized_headers(artifact_study.actor)
    )
    response = check_case(case, authed_client(artifact_study))
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


def test_pin_missing_filter(artifact_study, authed_client):
    """Filtering requests by an absent artifact answers a declared 404."""
    case = schema["/api/artifact-materialization-requests"]["get"].Case(
        query={"artifact_id": str(uuid4())}, headers=authorized_headers(artifact_study.actor)
    )
    response = check_case(case, authed_client(artifact_study))
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


def test_pin_missing_preview_input(artifact_study, authed_client):
    """A preview with an absent experiment answers a declared 404."""
    case = schema["/api/artifacts/preview"]["post"].Case(
        body={
            "spec": {
                "kind": "response_table:v1",
                "title": "Table",
                "query": {"kind": "table", "experiment_id": str(uuid4())},
            }
        },
        media_type="application/json",
        headers=authorized_headers(artifact_study.actor),
    )
    response = check_case(case, authed_client(artifact_study))
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


@pytest.mark.parametrize("path", ["/api/artifacts", "/api/artifacts/preview"])
def test_pin_missing_effects_response(path, artifact_study, authed_client, ids):
    case = schema[path]["post"].Case(
        body={
            "spec": {
                "kind": "effects:v1",
                "title": "Effects",
                "experiment_id": str(artifact_study.experiment_id),
                "response_id": str(uuid4()),
            }
        },
        media_type="application/json",
        headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4())},
    )
    identifiers = ids(artifact_study)
    response = check_case(
        case,
        authed_client(artifact_study),
        not_found=lambda case, response: missing_artifact_target(
            case, response, artifact_study, identifiers
        ),
    )
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


@pytest.mark.parametrize("path", ["/api/artifacts", "/api/artifacts/{artifact_id}/versions"])
def test_pin_cursor(path, artifact_study, authed_client):
    """A schema-valid empty cursor returns a detail object instead of validation errors."""
    artifact_id = _created_artifact(artifact_study, _markdown_spec())
    case = schema[path]["get"].Case(
        path_parameters={"artifact_id": str(artifact_id)} if "{" in path else {},
        query={"cursor": ""},
        headers=authorized_headers(artifact_study.actor),
    )
    check_case(case, authed_client(artifact_study))


def test_pin_terminal_cancel(artifact_study, authed_client):
    """An already cancelled request returns its current job receipt."""
    artifact_id = _created_artifact(artifact_study, _timeseries_spec(artifact_study))
    accepted = _async_refresh(artifact_study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    request_id = UUID(accepted.json()["result"]["id"])
    cancel_request(artifact_study, request_id)
    before = _job(artifact_study.engine, request_id)
    path = f"/api/artifact-materialization-requests/{request_id}"
    etag = artifact_study.client.get(path).json()["etag"]
    key = str(uuid4())
    case = schema["/api/artifact-materialization-requests/{request_id}/cancel"]["post"].Case(
        path_parameters={"request_id": str(request_id)},
        headers={
            **authorized_headers(artifact_study.actor),
            "Idempotency-Key": key,
            "If-Match": etag,
        },
    )
    client = authed_client(artifact_study)
    response = check_case(case, client)
    assert response.status_code == 200, response.text
    assert response.json()["result"] == {
        "kind": "artifact_request",
        "id": str(request_id),
        "record_revision": None,
        "context_revision": None,
        "control_revision": "2",
    }
    after = _job(artifact_study.engine, request_id)
    assert (after.state, after.control_revision, after.cancel_requested_at, after.finished_at) == (
        "cancelled",
        1,
        before.cancel_requested_at,
        before.finished_at,
    )
    missing = client.post(f"{path}/cancel", headers={"Idempotency-Key": key})
    assert (missing.status_code, missing.json()) == (
        428,
        {"detail": {"code": "precondition_required"}},
    )


@pytest.mark.parametrize(
    "method,path,parameter,body",
    [
        pytest.param(
            "post", "/api/artifact-materialization-requests/{request_id}/cancel", "request_id", None
        ),
        pytest.param("post", "/api/artifacts/{artifact_id}/archive", "artifact_id", None),
        pytest.param("post", "/api/artifacts/{artifact_id}/refresh", "artifact_id", {}),
        pytest.param("get", "/api/artifacts/{artifact_id}/versions", "artifact_id", None),
        pytest.param(
            "post",
            "/api/artifacts/{artifact_id}/versions",
            "artifact_id",
            {"spec": _markdown_spec()},
        ),
    ],
    ids=["cancel", "archive", "refresh", "versions", "create-version"],
)
def test_pin_missing_command(method, path, parameter, body, artifact_study, authed_client):
    """An absent artifact command or version-list parent answers a declared 404."""
    response = check_case(
        missing_artifact_case(method, path, parameter, body, artifact_study),
        authed_client(artifact_study),
    )
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


def test_pin_request_cursor(artifact_study, authed_client):
    """An empty request-list cursor returns the undeclared validation-error shape."""
    case = schema["/api/artifact-materialization-requests"]["get"].Case(
        query={"cursor": ""}, headers=authorized_headers(artifact_study.actor)
    )
    check_case(case, authed_client(artifact_study))


@pytest.mark.parametrize("path", ["/api/artifacts", "/api/artifacts/preview"])
def test_pin_missing_series_run(path, artifact_study, authed_client):
    """A series definition referencing an absent run answers a declared 404."""
    spec = {
        "kind": "timeseries:v1",
        "title": "Series",
        "query": {
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": [str(uuid4())],
        },
    }
    case = schema[path]["post"].Case(
        body={"spec": spec},
        media_type="application/json",
        headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4())},
    )
    response = check_case(case, authed_client(artifact_study))
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


def test_pin_version_kind(artifact_study, authed_client):
    """A version with a different artifact kind answers a coded 409."""
    artifact_id = _created_artifact(artifact_study, _markdown_spec())
    case = schema["/api/artifacts/{artifact_id}/versions"]["post"].Case(
        path_parameters={"artifact_id": str(artifact_id)},
        body={"spec": _timeseries_spec(artifact_study)},
        media_type="application/json",
        headers={
            **authorized_headers(artifact_study.actor),
            "Idempotency-Key": str(uuid4()),
            "If-Match": artifact_study.etag(artifact_id),
        },
    )
    response = check_case(case, authed_client(artifact_study))
    assert (response.status_code, response.json()) == (
        409,
        {"detail": {"code": "artifact_kind_mismatch"}},
    )


def test_pin_missing_kpi_experiment(artifact_study, authed_client):
    """A KPI preview resolves experiment visibility before computing its statistic."""
    spec = _kpi_spec(artifact_study)
    spec["query"]["experiment_id"] = str(uuid4())
    case = schema["/api/artifacts/preview"]["post"].Case(
        body={"spec": spec},
        media_type="application/json",
        headers=authorized_headers(artifact_study.actor),
    )
    response = check_case(case, authed_client(artifact_study))
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


def test_pin_refresh_nul(artifact_study, authed_client):
    """A malformed JSON refresh body returns an object in the validation error detail."""
    artifact_id = _created_artifact(artifact_study, _markdown_spec())
    case = schema["/api/artifacts/{artifact_id}/refresh"]["post"].Case(
        path_parameters={"artifact_id": str(artifact_id)},
        body=b"\x00",
        media_type="application/json",
        headers={
            **authorized_headers(artifact_study.actor),
            "Idempotency-Key": str(uuid4()),
            "If-Match": artifact_study.etag(artifact_id),
        },
    )
    check_case(case, authed_client(artifact_study), invalid_body=True)


def test_pin_version_empty_factors(artifact_study, authed_client):
    """A schema-valid empty factor selection returns the artifact validation detail object."""
    case = validation_case(artifact_study, "version-empty-factors")
    check_case(case, authed_client(artifact_study))


def test_pin_create_missing_table_experiment(artifact_study, authed_client):
    """A table creation referencing an absent experiment answers a declared 404."""
    case = validation_case(artifact_study, "create-table-missing-experiment")
    response = check_case(case, authed_client(artifact_study))
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


def test_pin_kpi_range_without_range_objective(artifact_study, authed_client):
    """A range KPI for a response without range accounting returns object error detail."""
    case = validation_case(artifact_study, "preview-kpi-range-without-range-objective")
    response = check_case(case, authed_client(artifact_study))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "artifact_kpi_range_unavailable"


def test_pin_version_missing_citation(artifact_study, authed_client):
    """A markdown heading citing an absent materialization answers a declared 404."""
    artifact_id = _created_artifact(artifact_study, _markdown_spec())
    spec = _markdown_spec(uuid4())
    spec["blocks"][0]["content"] = [spec["blocks"][1]["content"].pop()]
    case = schema["/api/artifacts/{artifact_id}/versions"]["post"].Case(
        path_parameters={"artifact_id": str(artifact_id)},
        body={"spec": spec},
        media_type="application/json",
        headers={
            **authorized_headers(artifact_study.actor),
            "Idempotency-Key": str(uuid4()),
            "If-Match": artifact_study.etag(artifact_id),
        },
    )
    response = check_case(case, authed_client(artifact_study))
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


def test_pin_create_missing_kpi_experiment(artifact_study, authed_client):
    """A KPI creation referencing an absent experiment answers a declared 404."""
    case = validation_case(artifact_study, "create-kpi-missing-experiment")
    response = check_case(case, authed_client(artifact_study))
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


def test_pin_preview_empty_factors(artifact_study, authed_client):
    """A table preview with empty factor selection returns object validation detail."""
    case = validation_case(artifact_study, "preview-empty-factors")
    check_case(case, authed_client(artifact_study))


def test_pin_version_treatment_without_condition(artifact_study, authed_client):
    """A table version grouping treatment without condition kind returns object detail."""
    case = validation_case(artifact_study, "version-treatment-without-condition")
    check_case(case, authed_client(artifact_study))


@pytest.mark.parametrize(
    "example",
    [
        "create-kpi-condition",
        pytest.param("preview-missing-citation"),
        "refresh-invalid-preparation",
        "version-factor-sort-without-condition",
        "create-kpi-recorded-condition",
        "preview-factor-sort-without-condition",
        "refresh-empty-preparation",
        "version-nonempty-factors-without-condition",
        "create-table-treatment-without-condition",
        "preview-nonempty-factors-without-condition",
        "refresh-zero-preparation",
        "version-block-sort-with-response",
        "create-kpi-treatment-without-condition",
        "preview-two-factors-without-condition",
        "refresh-empty-field",
        "version-block-sort-with-legacy-direction",
        pytest.param("create-markdown-missing-citation"),
        "version-markdown-nul-title",
    ],
)
def test_pin_validation_refusal(example, artifact_study, authed_client):
    """Minimized artifact requests expose validation shapes and missing citations."""
    case = validation_case(artifact_study, example)
    response = check_case(
        case,
        authed_client(artifact_study),
        invalid_body=example
        in {
            "refresh-invalid-preparation",
            "refresh-empty-preparation",
            "refresh-zero-preparation",
            "refresh-empty-field",
        },
    )
    if example == "version-markdown-nul-title":
        assert_nul_refused(response, "body", "spec", "title")
    if example.endswith("missing-citation"):
        assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})
