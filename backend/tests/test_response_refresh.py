"""Dependency-deduplicated refresh admission and unchanged initiating authority."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import (
    Job,
    ResponseJob,
    ResponseJobBatch,
    Run,
    SessionRevocationReason,
    UserSession,
)
from app.services import response_jobs, scientific_admission
from app.services.initiating_authority import initiating_actor
from app.services.sessions import revoke_session
from tests.response_fixtures import (
    _activate_plan,
    _etag,
    _experiment_with_runs,
    _put_responses,
    _spec,
    _versions,
    claim_response,
    release_claim,
    run_claimed,
)
from tests.response_fixtures import (
    responses as responses,
)

pytestmark = pytest.mark.integration


def _setup(responses, *, runs=2):
    client, engine, _, catalogue = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=runs)
    _activate_plan(engine, catalogue)
    written = _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)},
            ]
        },
    )
    assert written.status_code == 200, written.text
    definition = _versions(client, experiment_id)["Titer"]
    return experiment_id, run_ids, definition


def _refresh(client, experiment_id, run_ids, version_id, *, key=None, retry=False):
    return client.post(
        f"/api/experiments/{experiment_id}/responses/refresh",
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": _etag(client, experiment_id)},
        json={
            "run_ids": [str(run) for run in run_ids],
            "spec_version_ids": [version_id],
            "retry_failed": retry,
        },
    )


def _matrix(client, experiment_id):
    response = client.get(f"/api/experiments/{experiment_id}/matrix")
    assert response.status_code == 200, response.text
    return {UUID(row["id"]): row["cells"][0] for row in response.json()["rows"]}


def test_refresh_deduplicates_sparse_pairs_and_charges_only_new_queue_work(responses, monkeypatch):
    client, engine, _, _ = responses
    experiment_id, run_ids, definition = _setup(responses)
    version = definition["active_spec"]["id"]
    before = _matrix(client, experiment_id)
    assert {cell["refresh"]["status"] for cell in before.values()} == {"needed"}
    first = _refresh(client, experiment_id, run_ids[:1], version, key="first-refresh")
    assert first.status_code == 202, first.text
    replay = _refresh(client, experiment_id, run_ids[:1], version, key="first-refresh")
    assert replay.json() == first.json() and replay.headers["Command-Replayed"] == "true"
    full = _refresh(client, experiment_id, run_ids, version)
    assert full.status_code == 202, full.text
    monkeypatch.setattr(scientific_admission, "QUEUE_LIMIT_PER_WORKSPACE", 2)
    noop = _refresh(client, experiment_id, run_ids, version)
    assert noop.status_code == 202, noop.text
    with Session(engine) as db:
        assert db.query(ResponseJob).count() == 2
        assert [
            db.get(ResponseJobBatch, UUID(result.json()["result"]["id"])).job_count
            for result in (first, full, noop)
        ] == [1, 1, 0]
        for job in db.scalars(select(ResponseJob)):
            assert job.dependency_digest == before[job.run_id]["refresh"]["dependency_digest"]
        db.get(Run, run_ids[0]).data_revision += 1
        db.commit()
    changed = _matrix(client, experiment_id)
    assert changed[run_ids[0]]["refresh"]["status"] == "needed"
    assert changed[run_ids[1]]["refresh"]["status"] == "queued"
    refused = _refresh(client, experiment_id, run_ids, version)
    assert refused.status_code == 409 and refused.json()["detail"]["requested"] == 1
    with Session(engine) as db:
        assert db.query(ResponseJob).count() == 2 and db.query(ResponseJobBatch).count() == 3
    relabeled = _put_responses(
        client,
        experiment_id,
        {
            "responses": [{"id": definition["id"], "label": "New display label"}],
        },
    )
    assert relabeled.status_code == 200
    assert {key: value["refresh"] for key, value in _matrix(client, experiment_id).items()} == {
        key: value["refresh"] for key, value in changed.items()
    }
    assert _refresh(client, experiment_id, [], version).status_code == 422


def test_concurrent_refresh_keys_share_one_dependency_job(responses, monkeypatch):
    client, engine, _, _ = responses
    experiment_id, run_ids, definition = _setup(responses, runs=1)
    version = definition["active_spec"]["id"]
    both = Barrier(2)
    original = response_jobs.lock_workspace_control

    def lock(db, workspace_id):
        both.wait(timeout=5)
        return original(db, workspace_id)

    monkeypatch.setattr(response_jobs, "lock_workspace_control", lock)
    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = list(
            pool.map(
                lambda key: _refresh(client, experiment_id, run_ids, version, key=key),
                ("refresh-one", "refresh-two"),
            )
        )
    assert [request.status_code for request in requests] == [202, 202], [r.text for r in requests]
    with Session(engine) as db:
        assert db.query(ResponseJob).count() == 1
        assert sorted(db.scalars(select(ResponseJobBatch.job_count))) == [0, 1]


def test_recompute_with_a_new_key_skips_live_pairs_and_requeues_finished_ones(responses):
    from tests.response_fixtures import _recompute

    client, engine, _, _ = responses
    experiment_id, run_ids, definition = _setup(responses)
    selection = {
        "run_ids": list(map(str, run_ids)),
        "spec_version_ids": [definition["active_spec"]["id"]],
    }
    first = _recompute(client, experiment_id, selection, key="recompute-first")
    assert first.status_code == 202, first.text
    second = _recompute(client, experiment_id, selection, key="recompute-after-reload")
    assert second.status_code == 202, second.text
    jobs = client.get(f"/api/experiments/{experiment_id}/response-jobs").json()["jobs"]
    finished = next(job for job in jobs if job["run_id"] == str(run_ids[0]))
    cancelled = client.post(
        f"/api/response-jobs/{finished['id']}/cancel",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": finished["etag"]},
    )
    assert cancelled.status_code == 200, cancelled.text
    third = _recompute(client, experiment_id, selection)
    assert third.status_code == 202, third.text
    with Session(engine) as db:
        assert [
            db.get(ResponseJobBatch, UUID(result.json()["result"]["id"])).job_count
            for result in (first, second, third)
        ] == [2, 0, 1]
    jobs = client.get(f"/api/experiments/{experiment_id}/response-jobs").json()["jobs"]
    assert sorted((job["run_id"] == str(run_ids[0]), job["state"]) for job in jobs) == [
        (False, "queued"),
        (True, "cancelled"),
        (True, "queued"),
    ]


def _sign_in(engine, actor, expires_at):
    actor.credential_type = "session"
    actor.session_id = uuid4()
    actor.credential_expires_at = expires_at
    with Session(engine) as db:
        db.add(UserSession(id=actor.session_id, user_id=actor.id, current_token_id=uuid4().hex))
        db.commit()
    return actor.session_id


def test_revoked_refresh_requires_explicit_resubmit_and_preserves_old_credential(
    responses,
    guarded_database,
    tmp_path,
):
    client, engine, actor, _ = responses
    experiment_id, run_ids, definition = _setup(responses, runs=1)
    version = definition["active_spec"]["id"]
    now = datetime.now(timezone.utc)
    old_expiry = now + timedelta(minutes=15)
    old_session = _sign_in(engine, actor, old_expiry)
    admitted = _refresh(client, experiment_id, run_ids, version)
    assert admitted.status_code == 202, admitted.text
    claimed = claim_response(engine)
    with Session(engine) as db:
        assert revoke_session(
            db, old_session, user_id=actor.id, reason=SessionRevocationReason.LOGOUT
        )
        db.commit()

    refused = run_claimed(
        claimed, database_url=guarded_database.database_url, storage_root=tmp_path
    )
    assert refused.code == "authority_revoked"
    assert release_claim(engine, claimed, refused.code) == "failed"
    new_session = _sign_in(engine, actor, now + timedelta(minutes=40))
    automatic = _refresh(client, experiment_id, run_ids, version)
    assert automatic.status_code == 202, automatic.text
    assert _matrix(client, experiment_id)[run_ids[0]]["refresh"]["status"] == "failed"
    explicit = _refresh(client, experiment_id, run_ids, version, retry=True)
    assert explicit.status_code == 202, explicit.text
    with Session(engine) as db:
        rows = db.execute(
            select(ResponseJob, Job).join(Job, Job.id == ResponseJob.id).order_by(Job.enqueue_order)
        ).all()
        assert len(rows) == 2
        (old_subject, old_job), (new_subject, new_job) = rows
        assert old_job.state == "failed"
        assert (old_job.session_id, old_job.credential_expires_at) == (old_session, old_expiry)
        assert (new_job.session_id, new_job.credential_expires_at) == (
            new_session,
            actor.credential_expires_at,
        )
        assert new_subject.dependency_digest == old_subject.dependency_digest
        restored = initiating_actor(db, new_job)
    assert restored.credential_expires_at == actor.credential_expires_at


def test_refresh_visibility_and_disabled_capability_do_not_enqueue(responses, monkeypatch):
    client, engine, _, _ = responses
    experiment_id, run_ids, definition = _setup(responses, runs=1)
    version = definition["active_spec"]["id"]
    hidden = _refresh(client, experiment_id, [*run_ids, uuid4()], version)
    assert hidden.status_code == 404 and hidden.json()["detail"]["code"] == "not_found"
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "false")
    disabled = _refresh(client, experiment_id, run_ids, version)
    assert (
        disabled.status_code == 404
        and disabled.json()["detail"]["code"] == "capability_unavailable"
    )
    with Session(engine) as db:
        assert db.query(ResponseJob).count() == db.query(ResponseJobBatch).count() == 0


def test_refresh_downgrade_without_admissions_drops_its_sequence_and_upgrades_again(
    responses, guarded_database
):
    from sqlalchemy import text

    from tests.migration_fixtures import _alembic, remove_analysis_plans_for_historical_fixture

    engine = responses[1]
    _setup(responses, runs=1)
    with engine.connect() as connection:
        versions = (
            connection.execute(
                text(
                    "SELECT to_jsonb(v) FROM public.experiment_response_spec_versions v ORDER BY id"
                )
            )
            .scalars()
            .all()
        )
    remove_analysis_plans_for_historical_fixture(guarded_database)
    downgraded = _alembic(guarded_database, "downgrade", "report_publication_20260906_01")
    assert downgraded.returncode == 0, downgraded.stderr
    with engine.connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT to_jsonb(v) FROM public.experiment_response_spec_versions v ORDER BY id"
                )
            )
            .scalars()
            .all()
            == versions
        )
        assert (
            connection.execute(
                text("SELECT to_regclass('public.response_job_admission_order_seq')")
            ).scalar()
            is None
        )
        assert (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == "report_publication_20260906_01"
        )
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
