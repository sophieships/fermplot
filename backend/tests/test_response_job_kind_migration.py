"""Revision response_job_kind_20261118_01 moves each response job's queue state onto a job."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.job_status import JobState
from app.models.domain import Run
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.workers import job_queue
from app.workers.job_queue import transact
from tests.migration_fixtures import (
    _alembic,
    legacy_execution,
    remove_analysis_plans_for_historical_fixture,
    stored_response_job,
)
from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.migration_fixtures import version_1_chunks as version_1_chunks
from tests.response_fixtures import (
    _activate_plan,
    _put_responses,
    _queued_jobs,
    _recompute,
    _versions,
    claim_response,
)
from tests.response_fixtures import responses as responses
from tests.retained_execution_fixtures import prepare, publish
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "batch_intents_20261116_01"
_OUTCOME = "has a result exactly when its job succeeded"
_FIRST_ORDER = 1_000_000

_HELD_ATTEMPT = text(
    """
    INSERT INTO response_job_attempts (
        workspace_id, job_id, attempt_number, token, service_instance_id, host_boot_id,
        pid_namespace_inode, supervisor_pid, supervisor_start_ticks, claimed_at,
        sql_deadline_at, wall_deadline_at, lease_expires_at, heartbeat_at
    )
    SELECT workspace_id, id, attempt_count, uuid_generate_v4(), uuid_generate_v4(),
           uuid_generate_v4(), 4026531836, 4243, 7, now() - interval '1 minute',
           now() + interval '1 hour', now() + interval '2 hours',
           now() + interval '5 minutes', now()
    FROM response_jobs WHERE id = :job
    """
)
_POINTER = text(
    """
    INSERT INTO experiment_response_results (
        workspace_id, experiment_id, response_id, run_id, spec_version_id, spec_version,
        analysis_run_id, analysis_result_id, input_manifest_id, job_id, method,
        implementation_digest, run_data_revision, catalogue_epoch, plan_registration_id,
        plan_digest
    )
    SELECT r.workspace_id, r.experiment_id, r.response_id, r.run_id, r.spec_version_id,
           v.version, r.analysis_run_id, r.analysis_result_id, a.input_manifest_id, r.id,
           r.method, r.implementation_digest, r.run_data_revision, r.catalogue_epoch,
           r.plan_registration_id, r.plan_digest
    FROM response_jobs AS r
    JOIN experiment_response_spec_versions AS v ON v.id = r.spec_version_id
    JOIN analysis_runs AS a ON a.id = r.analysis_run_id
    WHERE r.id = :job
    """
)
_REPOINT = text("UPDATE public.experiment_response_results SET job_id = :job WHERE run_id = :run")
_PUBLISH = text(
    "UPDATE response_jobs SET analysis_run_id = :execution, analysis_result_id = :result"
    " WHERE id = :job"
)


_STORED = {
    "queued": {"state": "queued"},
    "queued_at_limit": {"state": "queued", "attempts": 3, "revision": 6},
    "running": {"state": "running", "attempts": 1, "revision": 1},
    "running_cancelled": {"state": "running", "attempts": 1, "revision": 2, "cancelled": True},
    "running_at_limit": {"state": "running", "attempts": 3, "revision": 5},
    "supervisor_lost": {
        "state": "failed",
        "attempts": 2,
        "revision": 4,
        "failure": "supervisor_lost",
        "detail": {"attempt": 2},
    },
    "child_start_failed": {
        "state": "failed",
        "attempts": 1,
        "revision": 2,
        "failure": "child_start_failed",
    },
    "cancelled": {"state": "cancelled", "revision": 1, "cancelled": True},
    "older": {"state": "succeeded", "attempts": 1, "revision": 2},
    "succeeded": {"state": "succeeded", "attempts": 1, "revision": 2},
}
_HELD = {"running"}
_PUBLISHED = {"older", "succeeded"}
_PUBLISHED_DEPENDENCY = "d" * 64
_MOVED = {
    "queued": ("queued", 0, None, 0, None),
    "queued_at_limit": ("failed", 3, "lease_expired", 1, "stamped"),
    "running": ("queued", 1, None, 1, None),
    "running_cancelled": ("cancelled", 1, None, 1, "stamped"),
    "running_at_limit": ("failed", 3, "lease_expired", 1, "stamped"),
    "supervisor_lost": ("failed", 2, "lease_expired", 0, "kept"),
    "child_start_failed": ("failed", 1, "internal_error", 0, "kept"),
    "cancelled": ("cancelled", 0, None, 0, "kept"),
    "older": ("succeeded", 1, None, 0, "kept"),
    "succeeded": ("succeeded", 1, None, 0, "kept"),
}
_CARRIED = (
    "principal_id",
    "principal_type",
    "actor_name",
    "credential_kind",
    "session_id",
    "credential_expires_at",
    "api_key_fingerprint",
    "cancel_requested_at",
    "created_at",
)


def _study(fixture, client) -> tuple[UUID, UUID]:
    created = client.post(
        "/api/experiments",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Job kind migration", "experiment_type": "optimization"},
    )
    assert created.status_code == 201, created.text
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(fixture.engine) as db:
        db.get(Run, fixture.run_id).experiment_id = experiment_id
        register_pilot_plan(db, plan=fixture.plan, operator="test-job-kind", activate=True)
        db.commit()
    spec = fixture.spec.model_dump(mode="json")
    spec["calculation"]["method"] = "max:v1"
    written = _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {"label": "Peak", "position": 1, "is_primary": True, "spec": spec},
            ]
        },
    )
    assert written.status_code == 200, written.text
    return experiment_id, UUID(_versions(client, experiment_id)["Peak"]["active_spec"]["id"])


def _seed(engine, version_id, run_id, published) -> tuple[dict, dict]:
    result = (published.execution_id, published.result_id)
    with engine.begin() as connection:
        seeded = {}
        for order, (name, stored) in enumerate(_STORED.items(), start=_FIRST_ORDER):
            seeded[name] = stored_response_job(
                connection,
                version_id=version_id,
                run_id=run_id,
                admission_order=order,
                result=result if name in _PUBLISHED else None,
                dependency=_PUBLISHED_DEPENDENCY if name in _PUBLISHED else None,
                **stored,
            )
            if name in _HELD:
                connection.execute(_HELD_ATTEMPT, {"job": seeded[name]})
        connection.execute(_POINTER, {"job": seeded["older"]})
        return seeded, _rows(connection, "response_jobs")


def _rows(connection, table) -> dict:
    return dict(connection.execute(text(f"SELECT id, to_jsonb(t) FROM {table} AS t")).all())


def _moved(stored, job) -> tuple:
    finished = job["finished_at"]
    return (
        job["state"],
        job["attempt_count"],
        job["error_code"],
        job["control_revision"] - stored["control_revision"],
        None if finished is None else "kept" if finished == stored["finished_at"] else "stamped",
    )


def _carried(job) -> dict:
    return {
        "enqueue_order": job["enqueue_order"],
        "receipt_id": job["receipt_id"],
        "run_after": job["run_after"],
        "error_detail": job["error_detail"],
        **{column: job[column] for column in _CARRIED},
    }


def _carried_from(stored, receipts) -> dict:
    return {
        "enqueue_order": stored["admission_order"],
        "receipt_id": receipts[stored["batch_id"]],
        "run_after": stored["created_at"],
        "error_detail": stored["failure_detail"],
        **{column: stored[column] for column in _CARRIED},
    }


def _refusal(engine, statement, parameters) -> str:
    with pytest.raises(IntegrityError) as refused, engine.begin() as connection:
        connection.execute(text(statement), parameters)
    return refused.value.orig.diag.message_primary


@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_each_stored_job_moves_onto_the_job_its_state_maps_to(
    scalar_fixture, guarded_database, monkeypatch, api_client, migrated_engine, version_1_chunks
):
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    client = api_client(principal=scalar_fixture.actor)
    experiment_id, version_id = _study(scalar_fixture, client)
    published = publish(scalar_fixture, *prepare(scalar_fixture))
    remove_analysis_plans_for_historical_fixture(guarded_database)
    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    seeded, before = _seed(migrated_engine, version_id, scalar_fixture.run_id, published)

    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
    with migrated_engine.connect() as connection:
        subjects = _rows(connection, "response_jobs")
        jobs = _rows(connection, "jobs")
        receipts = dict(
            connection.execute(
                text("SELECT id::text, receipt_id::text FROM response_job_batches")
            ).all()
        )
    assert {name: _moved(before[job], jobs[job]) for name, job in seeded.items()} == _MOVED
    assert {name: _carried(jobs[job]) for name, job in seeded.items()} == {
        name: _carried_from(before[job], receipts) for name, job in seeded.items()
    }
    assert set(subjects) == set(before)
    assert {
        job: {column: before[job][column] for column in subject}
        for job, subject in subjects.items()
    } == subjects

    assert (
        _refusal(
            migrated_engine,
            "UPDATE response_jobs SET request_hash = :digest WHERE id = :job",
            {"job": seeded["queued"], "digest": "c" * 64},
        )
        == "response job identity is immutable"
    )
    assert (
        _refusal(
            migrated_engine,
            "UPDATE response_jobs SET analysis_run_id = NULL, analysis_result_id = NULL WHERE id = :job",
            {"job": seeded["succeeded"]},
        )
        == f"response job {seeded['succeeded']} is published"
    )
    with migrated_engine.connect() as connection:
        # A temporary `jobs` shadows public.jobs, so the refusal proves the trigger reads
        # public.jobs by its qualified name.
        connection.execute(text("CREATE TEMP TABLE jobs (id uuid, enqueue_order bigint)"))
        connection.execute(_REPOINT, {"job": seeded["succeeded"], "run": scalar_fixture.run_id})
        with pytest.raises(IntegrityError, match="older admission"):
            connection.execute(_REPOINT, {"job": seeded["older"], "run": scalar_fixture.run_id})
        connection.rollback()

    approval = scalar_fixture.plan.metrics[0]
    _activate_plan(
        scalar_fixture.engine,
        {"metric_id": approval.metric_id, "unit_id": approval.canonical_unit_id},
        source_unit_ids=approval.source_unit_ids,
    )
    admitted = _recompute(
        client,
        experiment_id,
        {
            "run_ids": [str(scalar_fixture.run_id)],
            "spec_version_ids": [str(version_id)],
        },
    )
    assert admitted.status_code == 202, admitted.text
    with migrated_engine.connect() as connection:
        orders = (
            connection.execute(
                text("SELECT enqueue_order FROM jobs WHERE NOT (id = ANY(:seeded))"),
                {"seeded": list(seeded.values())},
            )
            .scalars()
            .all()
        )
    assert len(orders) == 1
    assert orders[0] > max(row["admission_order"] for row in before.values())

    refused = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert refused.returncode != 0
    assert "restore a verified backup" in refused.stderr, refused.stderr


@pytest.mark.core
def test_a_response_job_has_a_result_exactly_when_its_job_succeeded(responses):
    client, engine, _actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=2)
    claim = claim_response(engine)
    with engine.begin() as connection:
        subjects = connection.execute(text("SELECT id, run_id FROM response_jobs")).all()
        results = {job: legacy_execution(connection, run_id) for job, run_id in subjects}
    waiting = next(job for job in results if job != claim.job_id)

    def published(job):
        execution, result = results[job]
        return {"job": job, "execution": execution, "result": result}

    with pytest.raises(IntegrityError, match=_OUTCOME):
        transact(engine, lambda db: job_queue.finish(db, claim, JobState.SUCCEEDED))
    with pytest.raises(IntegrityError, match=_OUTCOME), engine.begin() as connection:
        connection.execute(_PUBLISH, published(waiting))

    def publish_and_finish(db):
        db.execute(_PUBLISH, published(claim.job_id))
        return job_queue.finish(db, claim, JobState.SUCCEEDED)

    assert transact(engine, publish_and_finish) == "succeeded"
    with engine.connect() as connection:
        states = dict(connection.execute(text("SELECT id, state FROM jobs")).all())
    assert states == {claim.job_id: "succeeded", waiting: "queued"}
