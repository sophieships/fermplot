"""Golden-contract coverage for response authoring, discovery and retained history."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import ResponseJob
from tests.artifact_fixtures import artifact_study as artifact_study
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operation_key,
    operations,
    registered,
    settings,
)

pytestmark = pytest.mark.integration
KEYS = {
    'GET /api/experiments/{experiment_id}/response-input-runs',
    'GET /api/experiments/{experiment_id}/response-input-runs/{run_id}/acquisitions',
    'GET /api/experiments/{experiment_id}/response-input-runs/{run_id}/events',
    'GET /api/experiments/{experiment_id}/response-input-runs/{run_id}/phases',
    'GET /api/experiments/{experiment_id}/response-jobs',
    'GET /api/experiments/{experiment_id}/responses',
    'PUT /api/experiments/{experiment_id}/responses',
    'POST /api/experiments/{experiment_id}/responses/preview',
    'POST /api/experiments/{experiment_id}/responses/recompute',
    'POST /api/experiments/{experiment_id}/responses/refresh',
    'GET /api/experiments/{experiment_id}/responses/{response_id}/diff',
    'GET /api/experiments/{experiment_id}/responses/{response_id}/history',
    'GET /api/response-jobs/{job_id}',
    'POST /api/response-jobs/{job_id}/cancel',
}
OPERATIONS = [operation for operation in operations() if operation_key(operation) in KEYS]


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_experiments_responses(operation, artifact_study, authed_client, ids):
    study = artifact_study
    client = authed_client(study)
    with Session(study.engine) as db:
        job = db.scalar(select(ResponseJob).where(ResponseJob.experiment_id == study.experiment_id))
        job_id = job.id
    history = client.get(
        f"/api/experiments/{study.experiment_id}/responses/{study.response_id}/history",
        params={"run_id": str(study.run_ids[0])},
    )
    assert history.status_code == 200, history.text
    execution_id = history.json()["entries"][0]["analysis_run_id"]
    identifiers = ids(study, job_id=job_id)
    headers = authorized_headers(study.actor)

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        if case.method in {"POST", "PUT"}:
            path = (
                f"/api/response-jobs/{case.path_parameters['job_id']}"
                if "job_id" in case.path_parameters
                else f"/api/experiments/{case.path_parameters['experiment_id']}"
            )
            current = client.get(path)
            case.headers["If-Match"] = current.headers.get("ETag", '"missing"')
        if operation.path.endswith(("/history", "/diff")):
            case.query = {**(case.query or {}), "run_id": str(study.run_ids[0])}
            if operation.path.endswith("/diff"):
                case.query.update(from_execution_id=execution_id, to_execution_id=execution_id)

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()
