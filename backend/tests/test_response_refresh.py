"""Dependency-deduplicated refresh admission and unchanged initiating authority."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier, Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import (
    ResponseJob,
    ResponseJobBatch,
    Run,
    SessionRevocationReason,
    UserSession,
)
from app.services import response_jobs, scientific_admission
from app.services.sessions import revoke_session
from app.workers.response_child import _resolve_attempt, run_attempt
from app.workers.response_control import finalize_attempt
from tests.response_fixtures import (
    _activate_plan,
    _claim,
    _etag,
    _experiment_with_runs,
    _put_responses,
    _spec,
    _versions,
    responses as responses,
)

pytestmark = pytest.mark.integration


def _setup(responses, *, runs=2):
    client, engine, _, catalogue = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=runs)
    _activate_plan(engine, catalogue)
    written = _put_responses(client, experiment_id, {"responses": [
        {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)},
    ]})
    assert written.status_code == 200, written.text
    definition = _versions(client, experiment_id)["Titer"]
    return experiment_id, run_ids, definition


def _refresh(client, experiment_id, run_ids, version_id, *, key=None, retry=False):
    return client.post(
        f"/api/experiments/{experiment_id}/responses/refresh",
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": _etag(client, experiment_id)},
        json={"run_ids": [str(run) for run in run_ids], "spec_version_ids": [version_id],
              "retry_failed": retry},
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
        assert [db.get(ResponseJobBatch, UUID(result.json()["result"]["id"])).job_count
                for result in (first, full, noop)] == [1, 1, 0]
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
    relabeled = _put_responses(client, experiment_id, {
        "responses": [{"id": definition["id"], "label": "New display label"}],
    })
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
        requests = list(pool.map(
            lambda key: _refresh(client, experiment_id, run_ids, version, key=key),
            ("refresh-one", "refresh-two"),
        ))
    assert [request.status_code for request in requests] == [202, 202], [r.text for r in requests]
    with Session(engine) as db:
        assert db.query(ResponseJob).count() == 1
        assert sorted(db.scalars(select(ResponseJobBatch.job_count))) == [0, 1]


def test_recompute_with_a_new_key_skips_live_pairs_and_requeues_finished_ones(responses):
    from tests.response_fixtures import _recompute

    client, engine, _, _ = responses
    experiment_id, run_ids, definition = _setup(responses)
    selection = {"run_ids": list(map(str, run_ids)), "spec_version_ids": [definition["active_spec"]["id"]]}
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
        assert [db.get(ResponseJobBatch, UUID(result.json()["result"]["id"])).job_count
                for result in (first, second, third)] == [2, 0, 1]
        assert sorted((job.run_id == run_ids[0], job.state) for job in db.scalars(select(ResponseJob))) == [
            (False, "queued"), (True, "cancelled"), (True, "queued"),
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
    responses, guarded_database, tmp_path,
):
    client, engine, actor, _ = responses
    experiment_id, run_ids, definition = _setup(responses, runs=1)
    version = definition["active_spec"]["id"]
    now = datetime.now(timezone.utc)
    old_expiry = now + timedelta(minutes=15)
    old_session = _sign_in(engine, actor, old_expiry)
    admitted = _refresh(client, experiment_id, run_ids, version)
    assert admitted.status_code == 202, admitted.text
    with Session(engine) as db:
        claimed = _claim(db)
        assert revoke_session(db, old_session, user_id=actor.id, reason=SessionRevocationReason.LOGOUT)
        db.commit()

    outcome = run_attempt(
        claimed, database_url=guarded_database.database_url, storage_root=tmp_path,
        max_retained_bytes=8 * 1024**2, stop=Event(),
    )
    assert outcome["outcome"] == "failed" and outcome["code"] == "authority_revoked"
    with Session(engine) as db:
        assert finalize_attempt(
            db, job_id=claimed.job_id, attempt_id=claimed.attempt_id, token=claimed.token,
            code=outcome["code"], exit_confirmed=True, backend_confirmed=True, actor_name="test",
        ) == "failed"
        db.commit()
    new_session = _sign_in(engine, actor, now + timedelta(minutes=40))
    automatic = _refresh(client, experiment_id, run_ids, version)
    assert automatic.status_code == 202, automatic.text
    assert _matrix(client, experiment_id)[run_ids[0]]["refresh"]["status"] == "failed"
    explicit = _refresh(client, experiment_id, run_ids, version, retry=True)
    assert explicit.status_code == 202, explicit.text
    with Session(engine) as db:
        jobs = list(db.scalars(select(ResponseJob).order_by(ResponseJob.admission_order)))
        assert len(jobs) == 2
        assert jobs[0].state == "failed"
        assert (jobs[0].session_id, jobs[0].credential_expires_at) == (old_session, old_expiry)
        assert (jobs[1].session_id, jobs[1].credential_expires_at) == (
            new_session, actor.credential_expires_at,
        )
        assert jobs[1].dependency_digest == jobs[0].dependency_digest
        fresh = _claim(db)
    restored, _, _, _ = _resolve_attempt(engine, fresh)
    assert restored.credential_expires_at == actor.credential_expires_at


def test_refresh_visibility_and_disabled_capability_do_not_enqueue(responses, monkeypatch):
    client, engine, _, _ = responses
    experiment_id, run_ids, definition = _setup(responses, runs=1)
    version = definition["active_spec"]["id"]
    hidden = _refresh(client, experiment_id, [*run_ids, uuid4()], version)
    assert hidden.status_code == 404 and hidden.json()["detail"]["code"] == "not_found"
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "false")
    disabled = _refresh(client, experiment_id, run_ids, version)
    assert disabled.status_code == 404 and disabled.json()["detail"]["code"] == "capability_unavailable"
    with Session(engine) as db:
        assert db.query(ResponseJob).count() == db.query(ResponseJobBatch).count() == 0


@pytest.mark.parametrize("admission", [None, "refresh", "recompute"])
def test_refresh_downgrade_preserves_retained_admissions(responses, guarded_database, admission):
    from sqlalchemy import text
    from tests.migration_fixtures import _alembic
    from tests.response_fixtures import _recompute

    client, engine, _, _ = responses
    experiment_id, run_ids, definition = _setup(responses, runs=1)
    version = definition["active_spec"]["id"]
    if admission == "refresh":
        assert _refresh(client, experiment_id, run_ids, version).status_code == 202
    elif admission == "recompute":
        assert _recompute(client, experiment_id, {
            "run_ids": list(map(str, run_ids)), "spec_version_ids": [version],
        }).status_code == 202
    with engine.connect() as connection:
        original_revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        versions = connection.execute(text(
            "SELECT to_jsonb(v) FROM public.experiment_response_spec_versions v ORDER BY id"
        )).scalars().all()
        jobs = connection.execute(text("SELECT to_jsonb(j) FROM public.response_jobs j ORDER BY id")).scalars().all()
    downgraded = _alembic(guarded_database, "downgrade", "report_publication_20260906_01")
    with engine.connect() as connection:
        assert connection.execute(text(
            "SELECT to_jsonb(v) FROM public.experiment_response_spec_versions v ORDER BY id"
        )).scalars().all() == versions
        if admission is None:
            assert downgraded.returncode == 0, downgraded.stderr
            assert connection.execute(text("SELECT to_regclass('public.response_job_admission_order_seq')")).scalar() is None
            assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "report_publication_20260906_01"
        else:
            assert downgraded.returncode != 0
            assert "Cannot downgrade retained response refresh admissions" in downgraded.stderr
            assert connection.execute(text("SELECT to_jsonb(j) FROM public.response_jobs j ORDER BY id")).scalars().all() == jobs
            assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == original_revision
    if admission is None:
        upgraded = _alembic(guarded_database, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        checked = _alembic(guarded_database, "check")
        assert checked.returncode == 0, checked.stdout + checked.stderr
