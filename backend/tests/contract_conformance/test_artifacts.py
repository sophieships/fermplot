"""Artifact requests checked against the committed OpenAPI contract."""

from uuid import uuid4

import pytest
from hypothesis import given

from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _detail,
    _markdown_spec,
    _timeseries_spec,
    artifact_study,  # noqa: F401
)
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operations,
    registered,
    settings,
)

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="artifacts")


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

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        if case.operation.path.endswith("/archive"):
            case.path_parameters["artifact_id"] = str(_created_artifact(study, _markdown_spec()))
        if "artifact_id" in (case.path_parameters or {}) and case.method.upper() == "POST":
            case.headers["If-Match"] = study.etag(case.path_parameters["artifact_id"])

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        check_case(case, client)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()
