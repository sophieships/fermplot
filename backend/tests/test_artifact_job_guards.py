"""Database enforcement of durable artifact jobs."""

from uuid import UUID

import pytest

from tests.artifact_fixtures import _async_refresh, _created_artifact, _timeseries_spec, materialize
from tests.artifact_fixtures import claim_materialization as claim_materialization
from tests.artifact_fixtures import series_study as series_study
from tests.migration_fixtures import _refusal

pytestmark = pytest.mark.integration


def test_a_queued_artifact_request_keeps_its_identity_and_requires_success_to_publish(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    job_id = UUID(accepted.json()["result"]["id"])
    immutable = "materialization request identity is immutable"
    for statement, message in (
        (
            (
                "UPDATE artifact_materialization_requests SET materialization_id = "
                "expected_head_materialization_id WHERE id = :id"
            ),
            "is published exactly when its job succeeded",
        ),
        (
            (
                "UPDATE artifact_materialization_requests SET request_digest = repeat('c', 64) "
                "WHERE id = :id"
            ),
            immutable,
        ),
        (
            (
                "UPDATE artifact_materialization_requests SET target_version_id = gen_random_uuid() "
                "WHERE id = :id"
            ),
            immutable,
        ),
        ("DELETE FROM artifact_materialization_requests WHERE id = :id", "is durable"),
    ):
        sqlstate, reason = _refusal(series_study.engine, statement, {"id": job_id})
        assert sqlstate == "23514", statement
        assert message in reason, statement


def test_a_successful_artifact_job_cannot_be_reopened_or_cancelled(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    claim = claim_materialization(series_study.engine)
    assert materialize(claim, series_study.engine) is None
    sqlstate, reason = _refusal(
        series_study.engine,
        "UPDATE jobs SET state = 'cancelled', cancel_requested_at = now(), "
        "finished_at = now(), control_revision = control_revision + 1 WHERE id = :id",
        {"id": claim.job_id},
    )
    assert sqlstate == "23514"
    assert "terminal" in reason
