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
    _table_spec,
    _timeseries_spec,
    cancel_request,
)
from tests.contract_conformance._artifact_conditions import (
    known_artifact_defect,
    missing_artifact_target,
)
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    missing_refusals,
    operations,
    refusal,
    registered,
    send,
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


CREATE, PREVIEW = "POST /api/artifacts", "POST /api/artifacts/preview"
VERSION = "POST /api/artifacts/{artifact_id}/versions"


@pytest.fixture
def artifact_requests(artifact_study, authed_client):
    """Return the client, its headers with a current ETag, and one saved artifact's row."""
    artifact_id = _created_artifact(artifact_study, _markdown_spec())
    headers = {
        **authorized_headers(artifact_study.actor),
        "If-Match": artifact_study.etag(artifact_id),
    }
    return authed_client(artifact_study), headers, {"artifact_id": artifact_id}


def test_artifact_requests_for_a_missing_row_answer_not_found(artifact_study, artifact_requests):
    client, headers, rows = artifact_requests
    addressed = [operation for operation in OPERATIONS if operation.path_parameters]
    answers = missing_refusals(
        client, headers, addressed, {}, {VERSION: {"spec": _markdown_spec()}}
    )
    listed = "GET /api/artifact-materialization-requests"
    answers[listed] = refusal(send(client, headers, listed, query={"artifact_id": str(uuid4())}))

    missing = str(uuid4())
    kpi = _kpi_spec(artifact_study)
    kpi["query"]["experiment_id"] = missing
    effects = {
        "kind": "effects:v1",
        "title": "Effects",
        "experiment_id": str(artifact_study.experiment_id),
        "response_id": missing,
    }
    table = {"kind": "table", "experiment_id": missing}
    for key, spec in (
        (PREVIEW, {"kind": "response_table:v1", "title": "Table", "query": table}),
        (PREVIEW, _timeseries_spec(artifact_study, run_ids=[missing])),
        (PREVIEW, kpi),
        (PREVIEW, effects),
        (CREATE, effects),
        (PREVIEW, _markdown_spec(missing)),
        (CREATE, _markdown_spec(missing)),
        (VERSION, _markdown_spec(missing)),
    ):
        answers[key, spec["kind"]] = refusal(
            send(client, headers, key, path=rows, body={"spec": spec})
        )

    assert answers == dict.fromkeys(answers, (404, "not_found"))


def test_artifact_refusals_conform(artifact_study, artifact_requests):
    client, headers, rows = artifact_requests
    for key in (
        "GET /api/artifacts",
        "GET /api/artifacts/{artifact_id}/versions",
        "GET /api/artifact-materialization-requests",
    ):
        listed = send(client, headers, key, path=rows, query={"cursor": ""})
        assert refusal(listed) == (422, "invalid_cursor"), key

    series = {"spec": _timeseries_spec(artifact_study)}
    another_kind = send(client, headers, VERSION, path=rows, body=series)
    assert refusal(another_kind) == (409, "artifact_kind_mismatch")
    no_range = {"spec": _kpi_spec(artifact_study, statistic="above_range_count")}
    assert refusal(send(client, headers, PREVIEW, body=no_range)) == (
        422,
        "artifact_kpi_range_unavailable",
    )
    ungrouped = _table_spec(artifact_study)
    ungrouped["query"]["group_by"] = "treatment"
    for key in (CREATE, PREVIEW, VERSION):
        response = send(client, headers, key, path=rows, body={"spec": ungrouped})
        assert refusal(response) == (422, "invalid_artifact_request"), key


def test_an_already_cancelled_request_answers_its_receipt(artifact_study, authed_client):
    artifact_id = _created_artifact(artifact_study, _timeseries_spec(artifact_study))
    accepted = _async_refresh(artifact_study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    request_id = UUID(accepted.json()["result"]["id"])
    cancel_request(artifact_study, request_id)
    before = _job(artifact_study.engine, request_id)
    path = f"/api/artifact-materialization-requests/{request_id}"
    etag = artifact_study.client.get(path).json()["etag"]
    key = str(uuid4())
    client = authed_client(artifact_study)
    response = send(
        client,
        {**authorized_headers(artifact_study.actor), "Idempotency-Key": key, "If-Match": etag},
        "POST /api/artifact-materialization-requests/{request_id}/cancel",
        path={"request_id": request_id},
    )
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
