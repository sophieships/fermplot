"""Artifact requests checked against the committed OpenAPI contract."""

from uuid import uuid4

import pytest
from hypothesis import given

from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _detail,
    _markdown_spec,
    _kpi_spec,
    _timeseries_spec,
    artifact_study as artifact_study,
)
from app.services import scientific_admission

from tests.contract_conformance._artifact_conditions import known_artifact_defect, validation_case
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operations,
    schema,
    registered,
    settings,
)

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="artifacts")


@pytest.fixture(autouse=True)
def preparation_budget(monkeypatch):
    """Allow generated examples to share the study without exhausting minute quotas."""
    for scope in scientific_admission.PREPARATION_MINUTE_LIMITS:
        monkeypatch.setitem(scientific_admission.PREPARATION_MINUTE_LIMITS, scope, 100000)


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
    known = tuple((cls, lambda case, response: known_artifact_defect(case, response, study, identifiers))
                  for cls in ("undeclared-status", "body-schema"))

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        if case.operation.path.endswith("/archive"):
            case.path_parameters["artifact_id"] = str(_created_artifact(study, _markdown_spec()))
        if "artifact_id" in (case.path_parameters or {}) and case.method.upper() == "POST":
            case.headers["If-Match"] = study.etag(case.path_parameters["artifact_id"])

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare, known=known)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        check_case(case, client, known=known)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare, known=known)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


@pytest.mark.parametrize("path,parameter", [
    pytest.param("/api/artifact-materialization-requests/{request_id}", "request_id", marks=pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: absent artifact object returns 404; #1595")),
    pytest.param("/api/artifact-materializations/{materialization_id}", "materialization_id", marks=pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: absent artifact object returns 404; #1596")),
    pytest.param("/api/artifacts/{artifact_id}", "artifact_id", marks=pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: absent artifact object returns 404; #1597")),
])
def test_pin_missing_object(path, parameter, artifact_study, authed_client):
    """An absent saved artifact object returns an undeclared not-found response."""
    case = schema[path]["get"].Case(path_parameters={parameter: str(uuid4())}, headers=authorized_headers(artifact_study.actor))
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: request filter checks absent artifact; #1597")
def test_pin_missing_filter(artifact_study, authed_client):
    """Filtering requests by an absent artifact returns an undeclared 404."""
    case = schema["/api/artifact-materialization-requests"]["get"].Case(query={"artifact_id": str(uuid4())}, headers=authorized_headers(artifact_study.actor))
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: preview references absent experiment; #1573")
def test_pin_missing_preview_input(artifact_study, authed_client):
    """A preview with an absent experiment returns an undeclared 404."""
    case = schema["/api/artifacts/preview"]["post"].Case(body={"spec": {"kind": "response_table:v1", "title": "Table", "query": {"kind": "table", "experiment_id": str(uuid4())}}}, media_type="application/json", headers=authorized_headers(artifact_study.actor))
    check_case(case, authed_client(artifact_study))


@pytest.mark.parametrize("path", ["/api/artifacts", "/api/artifacts/{artifact_id}/versions"])
@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: invalid cursor detail is an object; #1598")
def test_pin_cursor(path, artifact_study, authed_client):
    """A schema-valid empty cursor returns a detail object instead of validation errors."""
    artifact_id = _created_artifact(artifact_study, _markdown_spec())
    case = schema[path]["get"].Case(path_parameters={"artifact_id": str(artifact_id)} if "{" in path else {}, query={"cursor": ""}, headers=authorized_headers(artifact_study.actor))
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: markdown async refresh returns 409; #1599")
def test_pin_async_markdown_refresh(artifact_study, authed_client):
    """A markdown artifact cannot use the schema-admitted async refresh mode."""
    case = validation_case(artifact_study, "refresh-async-markdown")
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: cancel terminal request returns 409; #1600")
def test_pin_terminal_cancel(artifact_study, authed_client):
    """Cancelling an already cancelled request returns an undeclared conflict."""
    artifact_id = _created_artifact(artifact_study, _timeseries_spec(artifact_study))
    accepted = _async_refresh(artifact_study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    request_id = accepted.json()["result"]["id"]
    path = f"/api/artifact-materialization-requests/{request_id}/cancel"
    response = artifact_study.client.post(path, headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4())})
    assert response.status_code == 200, response.text
    case = schema["/api/artifact-materialization-requests/{request_id}/cancel"]["post"].Case(path_parameters={"request_id": request_id}, headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4())})
    check_case(case, authed_client(artifact_study))


@pytest.mark.parametrize("method,path,parameter,body", [
    pytest.param("post", "/api/artifact-materialization-requests/{request_id}/cancel", "request_id", None, marks=pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: absent artifact object returns 404; #1595")),
    pytest.param("post", "/api/artifacts/{artifact_id}/archive", "artifact_id", None, marks=pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: absent artifact object returns 404; #1597")),
    pytest.param("post", "/api/artifacts/{artifact_id}/refresh", "artifact_id", {}, marks=pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: absent artifact object returns 404; #1597")),
    pytest.param("get", "/api/artifacts/{artifact_id}/versions", "artifact_id", None, marks=pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: absent artifact object returns 404; #1597")),
], ids=["cancel", "archive", "refresh", "versions"])
def test_pin_missing_command(method, path, parameter, body, artifact_study, authed_client):
    """An absent artifact command or version-list parent returns an undeclared 404."""
    arguments = {"path_parameters": {parameter: str(uuid4())}, "headers": {**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4())}}
    if body is not None:
        arguments.update(body=body, media_type="application/json")
    check_case(schema[path][method].Case(**arguments), authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: request listing cursor detail is an object; #1598")
def test_pin_request_cursor(artifact_study, authed_client):
    """An empty request-list cursor returns the undeclared validation-error shape."""
    case = schema["/api/artifact-materialization-requests"]["get"].Case(query={"cursor": ""}, headers=authorized_headers(artifact_study.actor))
    check_case(case, authed_client(artifact_study))


@pytest.mark.parametrize("path", ["/api/artifacts", "/api/artifacts/preview"])
@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: missing series run returns 404; #1573")
def test_pin_missing_series_run(path, artifact_study, authed_client):
    """A series definition referencing an absent run returns an undeclared 404."""
    spec = {"kind": "timeseries:v1", "title": "Series", "query": {"kind": "series", "series_representation": "acquisition-v1", "run_ids": [str(uuid4())]}}
    case = schema[path]["post"].Case(body={"spec": spec}, media_type="application/json", headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4())})
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: version kind mismatch returns 409; #1601")
def test_pin_version_kind(artifact_study, authed_client):
    """A version with a different artifact kind returns an undeclared conflict."""
    artifact_id = _created_artifact(artifact_study, _markdown_spec())
    case = schema["/api/artifacts/{artifact_id}/versions"]["post"].Case(path_parameters={"artifact_id": str(artifact_id)}, body={"spec": _timeseries_spec(artifact_study)}, media_type="application/json", headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4()), "If-Match": artifact_study.etag(artifact_id)})
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: async create returns 202; #1685")
def test_pin_async_create(artifact_study, authed_client):
    """Async series creation returns an accepted receipt outside its declared statuses."""
    case = schema["/api/artifacts"]["post"].Case(body={"spec": _timeseries_spec(artifact_study), "preparation": "async"}, media_type="application/json", headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4())})
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: KPI preview references absent experiment; #1573")
def test_pin_missing_kpi_experiment(artifact_study, authed_client):
    """A KPI preview resolves experiment visibility before computing its statistic."""
    spec = _kpi_spec(artifact_study)
    spec["query"]["experiment_id"] = str(uuid4())
    case = schema["/api/artifacts/preview"]["post"].Case(body={"spec": spec}, media_type="application/json", headers=authorized_headers(artifact_study.actor))
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: malformed refresh body returns object detail; #1606")
def test_pin_refresh_nul(artifact_study, authed_client):
    """A malformed JSON refresh body returns an object in the validation error detail."""
    artifact_id = _created_artifact(artifact_study, _markdown_spec())
    case = schema["/api/artifacts/{artifact_id}/refresh"]["post"].Case(path_parameters={"artifact_id": str(artifact_id)}, body=b"\x00", media_type="application/json", headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4()), "If-Match": artifact_study.etag(artifact_id)})
    check_case(case, authed_client(artifact_study), invalid_body=True)


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: empty factor version selection returns object detail; #1606")
def test_pin_version_empty_factors(artifact_study, authed_client):
    """A schema-valid empty factor selection returns the artifact validation detail object."""
    case = validation_case(artifact_study, "version-empty-factors")
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="#1573 contract-conformance undeclared-status: table create references absent experiment")
def test_pin_create_missing_table_experiment(artifact_study, authed_client):
    """A table creation referencing an absent experiment returns an undeclared 404."""
    case = validation_case(artifact_study, "create-table-missing-experiment")
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="#1606 contract-conformance body-schema: range KPI without block returns object detail")
def test_pin_kpi_range_without_block(artifact_study, authed_client):
    """A schema-valid range KPI lacking its required block returns object error detail."""
    case = validation_case(artifact_study, "preview-kpi-range-without-block")
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="#1696 contract-conformance undeclared-status: markdown version cites absent materialization")
def test_pin_version_missing_citation(artifact_study, authed_client):
    """A markdown heading citing an absent materialization returns an undeclared 404."""
    artifact_id = _created_artifact(artifact_study, _markdown_spec())
    spec = _markdown_spec(uuid4())
    spec["blocks"][0]["content"] = [spec["blocks"][1]["content"].pop()]
    case = schema["/api/artifacts/{artifact_id}/versions"]["post"].Case(path_parameters={"artifact_id": str(artifact_id)}, body={"spec": spec}, media_type="application/json", headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4()), "If-Match": artifact_study.etag(artifact_id)})
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: KPI create references absent experiment; #1573")
def test_pin_create_missing_kpi_experiment(artifact_study, authed_client):
    """A KPI creation referencing an absent experiment returns an undeclared 404."""
    case = validation_case(artifact_study, "create-kpi-missing-experiment")
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: preview empty factors return object detail; #1606")
def test_pin_preview_empty_factors(artifact_study, authed_client):
    """A table preview with empty factor selection returns object validation detail."""
    case = validation_case(artifact_study, "preview-empty-factors")
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: non-UTF8 refresh body returns 400; #1561")
def test_pin_refresh_non_utf8(artifact_study, authed_client):
    """A non-UTF8 JSON refresh body returns an undeclared parsing refusal."""
    artifact_id = _created_artifact(artifact_study, _markdown_spec())
    case = schema["/api/artifacts/{artifact_id}/refresh"]["post"].Case(path_parameters={"artifact_id": str(artifact_id)}, body=b"\x80", media_type="application/json", headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4()), "If-Match": artifact_study.etag(artifact_id)})
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: treatment grouping without condition returns object detail; #1606")
def test_pin_version_treatment_without_condition(artifact_study, authed_client):
    """A table version grouping treatment without condition kind returns object detail."""
    case = validation_case(artifact_study, "version-treatment-without-condition")
    check_case(case, authed_client(artifact_study))


@pytest.mark.parametrize("example", [
    pytest.param("create-kpi-condition", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: KPI condition kind returns object detail; #1606")),
    pytest.param("preview-missing-citation", marks=pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: missing citation returns 404; #1696")),
    pytest.param("refresh-invalid-preparation", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: invalid preparation returns object detail; #1606")),
    pytest.param("version-factor-sort-without-condition", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: factor sort without condition returns object detail; #1606")),
    pytest.param("create-kpi-recorded-condition", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: recorded KPI condition; #1606")),
    pytest.param("preview-factor-sort-without-condition", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: preview factor sort; #1606")),
    pytest.param("refresh-empty-preparation", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: empty preparation; #1606")),
    pytest.param("version-nonempty-factors-without-condition", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: nonempty factors; #1606")),
    pytest.param("create-table-treatment-without-condition", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: create treatment grouping; #1606")),
    pytest.param("preview-nonempty-factors-without-condition", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: preview nonempty factors; #1606")),
    pytest.param("refresh-zero-preparation", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: zero preparation; #1606")),
    pytest.param("version-block-sort-with-response", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: competing sorts; #1606")),
    pytest.param("create-kpi-treatment-without-condition", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: KPI treatment grouping; issue TBD")),
    pytest.param("preview-two-factors-without-condition", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: preview factor list; issue TBD")),
    pytest.param("refresh-empty-field", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: unknown refresh field; issue TBD")),
    pytest.param("version-block-sort-with-legacy-direction", marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: competing direction; issue TBD")),
])
def test_pin_validation_refusal(example, artifact_study, authed_client):
    """Minimized artifact requests expose validation shapes and missing citations."""
    case = validation_case(artifact_study, example)
    check_case(case, authed_client(artifact_study), invalid_body=example in {"refresh-invalid-preparation", "refresh-empty-preparation", "refresh-zero-preparation", "refresh-empty-field"})
