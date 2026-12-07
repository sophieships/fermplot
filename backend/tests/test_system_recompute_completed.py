"""Exercise live response pointers and frozen pins after experiment completion."""

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import (
    ExperimentResponseResult,
    Job,
    ResponseJob,
    ResponseJobBatch,
    Unit,
    UnitAlias,
)
from app.services import retained_execution
from app.services.scientific_methods import version_digest
from app.services.system_recompute import check_recompute
from app.workers import job_queue, response_control
from tests.migration_fixtures import _alembic
from tests.planning_fixtures import (
    _planning_role,
    _transition,
    complete_retained_study,
    use_v2_completions_for_historical_fixture,
)
from tests.response_fixtures import (
    _etag,
    _put_responses,
    _recompute,
    _spec,
    _titer_selection,
    _versions,
    claim_response,
    publish_claimed_response,
    publish_next_response,
    system_refresh,
)
from tests.response_fixtures import backdate_attempt as backdate_attempt
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study

pytestmark = pytest.mark.integration

_REPOINT = text("""
    UPDATE experiment_response_results AS pointer
       SET job_id = subject.id, analysis_run_id = subject.analysis_run_id,
           analysis_result_id = subject.analysis_result_id,
           input_manifest_id = execution.input_manifest_id, published_at = clock_timestamp()
      FROM response_jobs AS subject
      JOIN analysis_runs AS execution ON execution.id = subject.analysis_run_id
     WHERE subject.id = :job AND pointer.response_id = subject.response_id
       AND pointer.run_id = subject.run_id
""")


def _cell(study):
    matrix = study.client.get(f"/api/experiments/{study.experiment_id}/matrix")
    assert matrix.status_code == 200, matrix.text
    [row] = matrix.json()["rows"]
    [cell] = row["cells"]
    return cell


def _pointer(study):
    with Session(study.engine) as db:
        return db.scalars(
            select(ExperimentResponseResult).filter_by(
                experiment_id=study.experiment_id, run_id=study.run_id
            )
        ).one()


def _recompute_status(study):
    response = study.client.get("/api/catalogue-status")
    assert response.status_code == 200, response.text
    assert response.json()["pilot_plan"] == "current"
    return response.json()["recompute"]


@pytest.fixture
def resolver_release(monkeypatch):
    def release():
        digest = version_digest("resolver", retained_execution.RESOLVER_VERSION + 1)
        for module in (retained_execution, response_control):
            monkeypatch.setattr(module, "RESOLVER_IMPLEMENTATION_DIGEST", digest)

    return release


def test_system_recomputes_completed_result_after_release(retained_study, resolver_release):
    study = retained_study
    original = publish_next_response(study)
    snapshot_path = complete_retained_study(study)
    frozen = study.client.get(snapshot_path).json()
    [pin] = frozen["scalar_pins"]["pins"]
    assert pin["analysis_result_id"] == str(_pointer(study).analysis_result_id)

    resolver_release()
    assert _cell(study)["freshness_reasons"] == ["resolver_changed"]
    admitted = system_refresh(study, cause="Resolver release")
    claim = claim_response(study.engine)
    assert claim is not None and claim.job_id != original.job_id
    while_running = _cell(study)
    assert while_running["analysis_result_id"] == pin["analysis_result_id"]
    assert while_running["refresh"]["status"] == "running"
    assert while_running["refresh"]["job_id"] == str(claim.job_id)
    publish_claimed_response(
        study.engine, claim, database_url=study.database_url, storage_root=study.root
    )

    pointer = _pointer(study)
    assert pointer.job_id == claim.job_id
    assert str(pointer.analysis_result_id) != pin["analysis_result_id"]
    current = _cell(study)
    assert (current["freshness"], current["analysis_result_id"]) == (
        "current",
        str(pointer.analysis_result_id),
    )
    assert study.client.get(snapshot_path).json() == frozen
    assert system_refresh(study, cause="Resolver release").receipt.id == admitted.receipt.id
    assert claim_response(study.engine) is None


def test_unrelated_alias_allows_pending_system_recompute_and_new_jobs(
    retained_study, resolver_release
):
    study = retained_study
    original = publish_next_response(study)
    complete_retained_study(study)
    resolver_release()
    with study.engine.connect() as connection:
        check_recompute(connection, stopping=lambda: True)
    assert _recompute_status(study)["pending_cells"] == 1

    with Session(study.engine) as db, db.begin():
        unit_id = db.scalars(select(Unit.id).where(Unit.symbol == "kg")).one()
        db.add(UnitAlias(unit_id=unit_id, alias="kilograms-test"))

    with study.engine.connect() as connection:
        check_recompute(connection, stopping=lambda: False)
    assert _cell(study)["refresh"]["status"] == "queued"
    with Session(study.engine) as db:
        assert db.execute(
            select(Job.state, ResponseJob.plan_registration_id)
            .join(ResponseJob, ResponseJob.id == Job.id)
            .where(Job.credential_kind == "system")
        ).all() == [("queued", study.registration_id)]
    refreshed = publish_next_response(study)
    with study.engine.connect() as connection:
        check_recompute(connection, stopping=lambda: False)
    assert _recompute_status(study)["status"] == "settled"
    assert _cell(study)["freshness"] == "current"
    assert _pointer(study).job_id == refreshed.job_id != original.job_id

    experiment, selection, _ = _titer_selection(study.client, study.engine, study.catalogue, runs=1)
    admitted = _recompute(study.client, experiment, selection)
    assert admitted.status_code == 202, admitted.text
    with Session(study.engine) as db:
        registration_id = db.scalars(
            select(ResponseJob.plan_registration_id).where(ResponseJob.experiment_id == experiment)
        ).one()
        assert registration_id == study.registration_id


def test_person_cannot_refresh_a_completed_experiment(retained_study):
    study = retained_study
    publish_next_response(study)
    complete_retained_study(study)
    refused = study.client.post(
        f"/api/experiments/{study.experiment_id}/responses/refresh",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": _etag(study.client, study.experiment_id),
        },
        json=study.selection,
    )
    assert (refused.status_code, refused.json()["detail"]["code"]) == (
        409,
        "experiment_not_editable",
    )


def test_system_recomputes_when_a_matching_person_job_finishes(retained_study, resolver_release):
    study = retained_study
    original = publish_next_response(study)
    resolver_release()
    admitted = _recompute(study.client, study.experiment_id, study.selection)
    assert admitted.status_code == 202, admitted.text
    complete_retained_study(study)

    blocked = system_refresh(study, cause="Resolver release")
    with Session(study.engine) as db:
        assert db.get_one(ResponseJobBatch, blocked.receipt.result_id).job_count == 0
    publish_next_response(study)
    assert _pointer(study).job_id == original.job_id

    system_refresh(study, cause="Resolver release")
    refreshed = publish_next_response(study)
    assert _pointer(study).job_id == refreshed.job_id


def test_system_retries_an_expired_lease_and_publishes_after_completion(
    retained_study, resolver_release, backdate_attempt
):
    study = retained_study
    original = publish_next_response(study)
    complete_retained_study(study)
    resolver_release()
    admitted = system_refresh(study, cause="Resolver release")
    claim = claim_response(study.engine)
    assert claim is not None
    backdate_attempt(Job, claim.job_id, timedelta(seconds=claim.lease_seconds + 1))
    assert job_queue.transact(study.engine, job_queue.reap) == 1
    failed = study.client.get(f"/api/response-jobs/{claim.job_id}")
    assert failed.status_code == 200, failed.text
    assert (failed.json()["state"], failed.json()["failure_code"]) == ("failed", "lease_expired")
    assert _pointer(study).job_id == original.job_id

    retried = system_refresh(study, cause="Resolver release")
    assert retried.receipt.id != admitted.receipt.id
    published = publish_next_response(study)
    assert published.job_id != claim.job_id
    assert _pointer(study).job_id == published.job_id
    assert _cell(study)["freshness"] == "current"


@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_pointer_guard_round_trip_preserves_completed_evidence(retained_study, guarded_database):
    study = retained_study
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    original = publish_next_response(study)
    admitted = _recompute(study.client, study.experiment_id, study.selection)
    assert admitted.status_code == 202, admitted.text
    snapshot_path = complete_retained_study(study)
    late = publish_next_response(study)
    use_v2_completions_for_historical_fixture(guarded_database)
    frozen = study.client.get(snapshot_path).json()
    assert _pointer(study).job_id == original.job_id

    with pytest.raises(IntegrityError, match="response result pointer requires"):
        with study.engine.begin() as connection:
            connection.execute(_REPOINT, {"job": late.job_id})
    downgraded = _alembic(guarded_database, "downgrade", "event_kinds_20261206_01")
    assert downgraded.returncode == 0, downgraded.stderr
    assert _pointer(study).job_id == original.job_id
    assert study.client.get(snapshot_path).json() == frozen
    with study.engine.begin() as connection:
        assert connection.execute(_REPOINT, {"job": late.job_id}).rowcount == 1

    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    assert _pointer(study).job_id == late.job_id
    assert study.client.get(snapshot_path).json() == frozen


def test_system_skips_an_archived_experiment(retained_study, resolver_release, responses):
    study = retained_study
    original = publish_next_response(study)
    complete_retained_study(study)
    _, engine, actor, _ = responses
    _planning_role(engine, actor, "admin")
    archived = _transition(
        study.client, study.experiment_id, {"action": "archive", "reason": "Study finished."}
    )
    assert archived.status_code == 200, archived.text
    resolver_release()
    with pytest.raises(HTTPException) as refused:
        system_refresh(study, cause="Resolver release")
    assert (refused.value.status_code, refused.value.detail) == (
        409,
        {"code": "experiment_not_editable"},
    )
    assert claim_response(study.engine) is None
    assert _pointer(study).job_id == original.job_id


def test_system_skips_a_completed_cell_with_a_changed_spec(retained_study, resolver_release):
    study = retained_study
    original = publish_next_response(study)
    edited = _put_responses(
        study.client,
        study.experiment_id,
        {"responses": [{"id": study.response_id, "spec": _spec(study.catalogue, "max:v1")}]},
    )
    assert edited.status_code == 200, edited.text
    new_version = _versions(study.client, study.experiment_id)["Mean"]["active_spec"]["id"]
    complete_retained_study(study)
    resolver_release()
    assert "spec_changed" in _cell(study)["freshness_reasons"]
    admitted = system_refresh(
        study,
        cause="Resolver release",
        selection={**study.selection, "spec_version_ids": [new_version]},
    )
    with Session(study.engine) as db:
        assert db.get_one(ResponseJobBatch, admitted.receipt.result_id).job_count == 0
    assert claim_response(study.engine) is None
    assert _pointer(study).job_id == original.job_id
