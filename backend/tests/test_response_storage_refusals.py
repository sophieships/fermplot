"""A storage refusal names its cause and the byte figures an operator acts on."""

import pytest
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import RetainedStorageCapacity, ScientificStorageBudget
from app.services.retained_input_files import stored_bound
from app.services.retained_storage import RetainedStorageError, reserve_scientific_storage
from tests.response_fixtures import (
    _queued_jobs,
    claim_response,
    response_job_loop,
)
from tests.response_fixtures import (
    responses as responses,
)

pytestmark = pytest.mark.integration


@pytest.mark.integration
def test_a_storage_refusal_names_its_cause_and_figures_on_the_job(responses, tmp_path):
    """`storage_refused` alone told an operator nothing about what to free or raise."""

    client, engine, actor, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        db.add(
            RetainedStorageCapacity(
                id=1,
                volume_device=tmp_path.stat().st_dev,
                minimum_free_bytes=0,
                reserved_bytes=0,
                measurement_digest="0" * 64,
            )
        )
        db.add(
            ScientificStorageBudget(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                retained_limit_bytes=16384,
                accounted_bytes=0,
                reserved_bytes=0,
                measurement_digest="0" * 64,
            )
        )
        db.commit()
    assert response_job_loop(engine, tmp_path).run_once()
    [job] = client.get(f"/api/experiments/{experiment_id}/response-jobs").json()["jobs"]
    read = client.get(f"/api/response-jobs/{job['id']}")
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["state"] == "failed" and body["failure_code"] == "storage_refused"
    assert body["failure_detail"] == {
        "refusal": "retained_capacity_exhausted",
        "requested_bytes": stored_bound(64 * 1024),
        "available_bytes": 16384,
    }


@pytest.mark.integration
def test_an_exhausted_scientific_reservation_reports_both_byte_figures(responses, tmp_path):
    client, engine, actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    claim = claim_response(engine)
    with Session(engine) as db:
        digest = "0" * 64
        db.add(
            RetainedStorageCapacity(
                id=1,
                volume_device=tmp_path.stat().st_dev,
                minimum_free_bytes=0,
                reserved_bytes=0,
                measurement_digest=digest,
            )
        )
        db.add(
            ScientificStorageBudget(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                retained_limit_bytes=1024,
                accounted_bytes=0,
                reserved_bytes=0,
                measurement_digest=digest,
            )
        )
        db.commit()
    with pytest.raises(RetainedStorageError) as refused:
        reserve_scientific_storage(
            engine,
            actor,
            request_id=claim.job_id,
            attempt_id=claim.token,
            max_bytes=64 * 1024**2,
            storage_root=tmp_path,
        )
    assert refused.value.code == "retained_capacity_exhausted"
    assert refused.value.detail == {"requested_bytes": 64 * 1024**2, "available_bytes": 1024}
