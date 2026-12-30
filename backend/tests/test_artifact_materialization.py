"""Durable asynchronous materialization: claims, reauthorization and publication fences."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from threading import Thread
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import workspace_not_found
from app.db.seeds.workspaces import (
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
    membership_id,
)
from app.models.domain import (
    Artifact,
    ArtifactMaterialization,
    ArtifactMaterializationRequest,
    ArtifactVersion,
    Job,
    WorkspaceMembership,
)
from app.services import scientific_queries
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.scientific_admission import admit_preparation, finish_preparation
from app.workers import artifact_control, job_queue
from app.workers.artifact_control import ARTIFACT_KIND
from app.workers.job_queue import transact
from tests.artifact_fixtures import (
    _async_refresh,
    _create,
    _created_artifact,
    _detail,
    _held,
    _job,
    _table_spec,
    _timeseries_spec,
    cancel_request,
    materialize,
)
from tests.artifact_fixtures import (
    artifact_study as artifact_study,
)
from tests.artifact_fixtures import (
    claim_materialization as _claim,
)
from tests.artifact_fixtures import (
    release_materialization as _release,
)
from tests.artifact_fixtures import (
    series_study as series_study,
)
from tests.database_synchronization import await_database_clock, wait_for_blocked_session
from tests.response_fixtures import skewed_application_clock

pytestmark = pytest.mark.integration


def _heartbeat(engine, claim):
    return transact(engine, lambda db: job_queue.heartbeat(db, claim))


def _async_version(series_study, artifact_id, spec, *, key=None):
    return series_study.client.post(
        f"/api/artifacts/{artifact_id}/versions",
        headers={
            "Idempotency-Key": key or str(uuid4()),
            "If-Match": series_study.etag(artifact_id),
        },
        json={"spec": spec},
    )


def _request(engine, request_id):
    with Session(engine) as db:
        return db.get(ArtifactMaterializationRequest, request_id)


def test_an_async_create_publishes_only_through_its_claimed_attempt(series_study):
    spec = _timeseries_spec(series_study)
    accepted = series_study.client.post(
        "/api/artifacts",
        headers={"Idempotency-Key": str(uuid4())},
        json={"spec": spec},
    )
    assert accepted.status_code == 202, accepted.text
    request_id = UUID(accepted.json()["result"]["id"])
    assert accepted.json()["result"]["kind"] == "artifact_request"

    later = _create(series_study, {**spec, "title": "Later chart"}).json()["result"]["id"]

    def listed(**params):
        return series_study.client.get("/api/artifact-materialization-requests", params=params)

    first = listed(limit=1).json()
    assert [(item["id"], item["state"]) for item in first["items"]] == [(later, "queued")]
    second = listed(limit=1, cursor=first["next_cursor"]).json()
    assert [item["id"] for item in second["items"]] == [str(request_id)]
    assert second["next_cursor"] is None
    foreign = listed(limit=1, cursor=first["next_cursor"], state="queued")
    assert foreign.status_code == 422
    assert foreign.json()["detail"]["code"] == "invalid_cursor"

    pending = _request(series_study.engine, request_id)
    with Session(series_study.engine) as db:
        artifact = db.get_one(Artifact, pending.artifact_id)
        assert artifact.head_version_id == pending.target_version_id
        assert artifact.head_materialization_id is None
        assert db.query(ArtifactMaterialization).count() == 0

    claim = _claim(series_study.engine)
    assert claim is not None and claim.job_id == request_id
    assert _job(series_study.engine, request_id).state == "running"

    assert materialize(claim, series_study.engine) is None

    finished = _request(series_study.engine, request_id)
    assert _job(series_study.engine, request_id).state == "succeeded"
    detail = _detail(series_study, finished.artifact_id)
    assert detail["head_materialization"]["id"] == str(finished.materialization_id)
    assert detail["artifact"]["freshness"]["data_state"] == "fresh"
    assert detail["head_materialization"]["version_id"] == str(finished.target_version_id)

    assert {
        item["run_id"]: item["values"]
        for item in detail["head_materialization"]["payload"]["series"]
    } == {
        str(series_study.run_ids[0]): [1.0, 3.0, 5.0],
        str(series_study.run_ids[1]): [2.0, 6.0, 10.0],
    }


def test_an_attempt_that_cannot_publish_keeps_the_head_it_found(series_study, monkeypatch):
    study = series_study
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    head = _detail(study, artifact_id)["head_materialization"]["id"]

    def refresh():
        accepted = _async_refresh(study, artifact_id)
        assert accepted.status_code == 202, accepted.text
        return UUID(accepted.json()["result"]["id"])

    def refuse(claim, code):
        assert materialize(claim, study.engine) == code
        _release(study.engine, claim, code)
        assert _request(study.engine, claim.job_id).materialization_id is None
        assert _detail(study, artifact_id)["head_materialization"]["id"] == head
        with Session(study.engine) as db:
            assert db.query(ArtifactMaterialization).count() == 1

    queued = refresh()
    cancel_request(study, queued)
    row = _job(study.engine, queued)
    assert row.state == "cancelled" and row.finished_at is not None
    assert _claim(study.engine) is None

    refresh()
    claim = _claim(study.engine)
    cancel_request(study, claim.job_id)
    assert _job(study.engine, claim.job_id).cancel_requested_at is not None
    refuse(claim, "cancelled")

    refresh()
    # A publication that cannot reach the database is not a revoked credential.
    with monkeypatch.context() as patched:
        patched.setattr(
            artifact_control,
            "assert_live_workspace_authority",
            Mock(side_effect=OSError("control connection lost")),
        )
        refuse(_claim(study.engine), "internal_error")

    refresh()
    publish = artifact_control.publish_materialization

    def edit_then_publish(db, published_claim, prepared):
        with Session(study.engine) as writer, writer.begin():
            bump_run_data_revisions(
                writer, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[study.run_ids[0]]
            )
        return publish(db, published_claim, prepared)

    with monkeypatch.context() as patched:
        patched.setattr(artifact_control, "publish_materialization", edit_then_publish)
        refuse(_claim(study.engine), "inputs_changed")

    refresh()
    claim = _claim(study.engine)
    with Session(study.engine) as db, db.begin():
        db.get_one(
            WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
        ).is_active = False
    assert materialize(claim, study.engine) == "authority_revoked"
    with Session(study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1


def test_a_study_hidden_before_preparation_records_not_found(artifact_study, monkeypatch):
    artifact_id = _created_artifact(artifact_study, _table_spec(artifact_study))
    accepted = _async_refresh(artifact_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(artifact_study.engine)
    assert claim is not None

    def hidden(*_args, **_kwargs):
        raise workspace_not_found()

    monkeypatch.setattr(scientific_queries, "visible_experiment", hidden)
    assert materialize(claim, artifact_study.engine) == "not_found"
    assert _request(artifact_study.engine, request_id).materialization_id is None


def test_only_the_current_attempt_moves_its_request(series_study, monkeypatch):
    study = series_study
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    request_id = UUID(_async_refresh(study, artifact_id).json()["result"]["id"])
    windows = []

    def claim_next():
        claim = _claim(study.engine)
        job = _job(study.engine, request_id)
        windows.append(
            (
                job.lease_expires_at - job.claimed_at,
                job.sql_deadline_at - job.claimed_at,
                job.wall_deadline_at - job.claimed_at,
            )
        )
        return claim

    first = claim_next()
    with monkeypatch.context() as patched:
        skewed_application_clock(patched)
        assert _heartbeat(study.engine, first) is None
    with Session(study.engine) as db:
        remaining = db.scalar(
            select(Job.lease_expires_at - func.clock_timestamp()).where(Job.id == request_id)
        )
    assert timedelta(0) < remaining <= timedelta(seconds=120)
    stale = replace(first, token=uuid4())
    assert _heartbeat(study.engine, stale) == "lease_lost"
    assert materialize(stale, study.engine) == "lease_lost"

    assert _release(study.engine, first, "worker_stopped") == "queued"
    assert _heartbeat(study.engine, first) == "lease_lost"
    second = claim_next()
    assert second.attempt == 2
    assert _release(study.engine, first, "internal_error") is None
    assert _job(study.engine, request_id).state == "running"
    assert materialize(first, study.engine) == "lease_lost"

    assert _release(study.engine, second, "worker_stopped") == "queued"
    third = claim_next()
    assert _release(study.engine, third, "worker_stopped") == "failed"
    assert windows == [(timedelta(seconds=120), timedelta(seconds=300), timedelta(seconds=600))] * 3
    assert _heartbeat(study.engine, third) == "lease_lost"
    assert _claim(study.engine) is None

    read = study.client.get(f"/api/artifact-materialization-requests/{request_id}").json()
    assert (read["state"], read["failure_code"]) == ("failed", "worker_stopped")
    assert read["materialization_id"] is None
    failed = study.client.get(
        "/api/artifact-materialization-requests", params={"state": "failed"}
    ).json()
    assert [item["id"] for item in failed["items"]] == [str(request_id)]
    with Session(study.engine) as db:
        assert _held(db) == []
        assert db.query(ArtifactMaterialization).count() == 1


def test_an_async_version_installs_its_definition_and_head_together(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    assert _async_refresh(series_study, artifact_id).status_code == 202
    overtaken = _claim(series_study.engine)
    before = _detail(series_study, artifact_id)
    renamed = {**_timeseries_spec(series_study, point_budget=4), "title": "Renamed chart"}
    accepted = _async_version(series_study, artifact_id, renamed)
    assert accepted.status_code == 202, accepted.text
    request_id = UUID(accepted.json()["result"]["id"])

    pending = _detail(series_study, artifact_id)
    assert pending["artifact"]["version_count"] == 2
    assert pending["artifact"]["title"] == "Titer over time"
    assert pending["artifact"]["head_version_id"] == before["artifact"]["head_version_id"]
    assert (
        pending["artifact"]["head_materialization_id"]
        == before["artifact"]["head_materialization_id"]
    )
    history = series_study.client.get(f"/api/artifacts/{artifact_id}/versions").json()
    assert len(history["items"]) == 2

    claim = _claim(series_study.engine)
    assert materialize(claim, series_study.engine) is None
    after = _detail(series_study, artifact_id)
    assert after["artifact"]["head_version_id"] != before["artifact"]["head_version_id"]
    assert after["head_materialization"]["version_id"] == after["artifact"]["head_version_id"]
    assert after["artifact"]["freshness"]["definition_state"] == "current"
    assert _job(series_study.engine, request_id).state == "succeeded"
    assert after["artifact"]["title"] == "Renamed chart"
    assert after["head_version"]["title"] == "Renamed chart"
    listed = series_study.client.get("/api/artifacts").json()["items"]
    assert [item["title"] for item in listed if item["id"] == str(artifact_id)] == ["Renamed chart"]

    assert materialize(overtaken, series_study.engine) == "head_advanced"
    assert _request(series_study.engine, overtaken.job_id).materialization_id is None
    assert (
        _detail(series_study, artifact_id)["head_materialization"] == after["head_materialization"]
    )


def _queue(db, artifact_id, version_id, **authority):
    """Stage a queued job and its request for ``version_id``, copied from the first request."""
    template = (
        db.query(ArtifactMaterializationRequest)
        .order_by(ArtifactMaterializationRequest.created_at)
        .first()
    )
    asked = db.get_one(Job, template.id)
    job = Job(
        id=uuid4(),
        workspace_id=asked.workspace_id,
        kind=asked.kind,
        dedupe_key=str(version_id),
        max_attempts=asked.max_attempts,
        receipt_id=asked.receipt_id,
        **{
            "principal_id": asked.principal_id,
            "principal_type": asked.principal_type,
            "actor_name": asked.actor_name,
            "credential_kind": asked.credential_kind,
            "session_id": asked.session_id,
            "credential_expires_at": asked.credential_expires_at,
            **authority,
        },
    )
    db.add(job)
    db.flush()
    db.add(
        ArtifactMaterializationRequest(
            id=job.id,
            workspace_id=job.workspace_id,
            artifact_id=artifact_id,
            target_version_id=version_id,
            kind=template.kind,
            request_digest=template.request_digest,
            intent=template.intent,
        )
    )
    db.flush()
    return job.id


def _queue_for_colleague(series_study, artifact_id):
    """Queue a refresh of ``artifact_id`` initiated by a second principal in the workspace."""
    colleague_id = uuid4()
    with Session(series_study.engine) as db:
        request_id = _queue(
            db,
            artifact_id,
            db.get_one(Artifact, artifact_id).head_version_id,
            principal_id=colleague_id,
            principal_type="user",
            actor_name="Colleague",
        )
        db.commit()
        return request_id, colleague_id


def _hold_slots(engine, principal_ids):
    with Session(engine) as db:
        for principal_id in principal_ids:
            admit_preparation(
                db,
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                principal_id=principal_id,
                ttl_seconds=60,
            )
            db.commit()


def test_a_principal_at_its_limit_does_not_hold_back_a_colleagues_newer_request(series_study):
    first_id = _created_artifact(series_study, _timeseries_spec(series_study))
    second_id = _created_artifact(
        series_study, {**_timeseries_spec(series_study), "title": "Second chart"}
    )
    assert _async_refresh(series_study, first_id).status_code == 202
    colleague_request_id, colleague_id = _queue_for_colleague(series_study, second_id)
    _hold_slots(series_study.engine, [DEVELOPER_USER_ID, DEVELOPER_USER_ID])

    claim = _claim(series_study.engine)

    assert claim is not None
    assert claim.job_id == colleague_request_id
    with Session(series_study.engine) as db:
        assert [(row.job_id, row.principal_id) for row in _held(db)] == [
            (colleague_request_id, colleague_id)
        ]
        states = {row.principal_id: row.state for row in db.query(Job).all()}
    assert states == {DEVELOPER_USER_ID: "queued", colleague_id: "running"}
    assert _claim(series_study.engine) is None


def test_a_workspace_at_its_limit_claims_none_of_its_requests(series_study):
    first_id = _created_artifact(series_study, _timeseries_spec(series_study))
    second_id = _created_artifact(
        series_study, {**_timeseries_spec(series_study), "title": "Second chart"}
    )
    assert _async_refresh(series_study, first_id).status_code == 202
    colleague_request_id, _ = _queue_for_colleague(series_study, second_id)
    _hold_slots(series_study.engine, [uuid4() for _ in range(7)])

    claim = _claim(series_study.engine)
    assert claim is not None and claim.job_id != colleague_request_id

    assert _claim(series_study.engine) is None
    with Session(series_study.engine) as db:
        assert db.get_one(Job, colleague_request_id).state == "queued"
        assert [row.job_id for row in _held(db)] == [claim.job_id]


def test_the_version_a_request_names_is_the_only_one_it_can_publish_to(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    with Session(series_study.engine) as db:
        request = db.get_one(ArtifactMaterializationRequest, request_id)
        asked = db.get_one(Job, request_id)
        other = ArtifactVersion(
            id=uuid4(),
            artifact_id=request.artifact_id,
            workspace_id=request.workspace_id,
            kind=request.kind,
            version_number=99,
            title="Unrelated definition",
            spec_schema_version=1,
            spec={"schema_version": 1},
            definition_hash="d" * 64,
            principal_id=asked.principal_id,
            principal_type=asked.principal_type,
            actor_name=asked.actor_name,
            credential_kind=asked.credential_kind,
        )
        db.add(other)
        db.commit()
        with pytest.raises(IntegrityError, match="request identity is immutable"):
            db.execute(
                ArtifactMaterializationRequest.__table__.update()
                .where(ArtifactMaterializationRequest.id == request_id)
                .values(target_version_id=other.id)
            )
        db.rollback()


def test_a_claim_and_an_interactive_query_contend_for_one_shared_allowance(series_study):
    """One principal's two slots cover materialization and interactive reads together."""
    charts = [
        _created_artifact(series_study, {**_timeseries_spec(series_study), "title": title})
        for title in ("First chart", "Second chart", "Third chart")
    ]
    for artifact_id in charts:
        assert _async_refresh(series_study, artifact_id).status_code == 202
    duplicate = _async_refresh(series_study, charts[-1])
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "artifact_materialization_in_flight"

    query = {
        "kind": "series",
        "series_representation": "acquisition-v1",
        "run_ids": [str(run_id) for run_id in series_study.run_ids],
    }
    assert series_study.client.post("/api/scientific-queries", json=query).status_code == 200

    claim = _claim(series_study.engine)
    assert claim is not None
    with Session(series_study.engine) as db:
        assert [(row.job_id, row.principal_id, row.workspace_id) for row in _held(db)] == [
            (claim.job_id, DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
        ]

    # One slot is held by the claim, so the interactive routes see one left, then none.
    with _held_slot(series_study):
        refused = series_study.client.post("/api/scientific-queries", json=query)
        assert refused.status_code == 429, refused.text
        assert refused.json()["detail"]["code"] == "preparation_concurrency_exceeded"
        assert _claim(series_study.engine) is None

        preview = series_study.client.post(
            "/api/artifacts/preview", json={"spec": _timeseries_spec(series_study)}
        )
        assert preview.status_code == 429
        assert preview.json()["detail"]["code"] == "preparation_concurrency_exceeded"

    assert series_study.client.post("/api/scientific-queries", json=query).status_code == 200
    second = _claim(series_study.engine)
    assert second is not None
    assert _claim(series_study.engine) is None, "one principal holds only two shared slots"
    with Session(series_study.engine) as db:
        assert {row.job_id for row in _held(db)} == {claim.job_id, second.job_id}


@contextmanager
def _held_slot(series_study):
    """Hold one shared preparation slot the way any interactive caller would."""
    with Session(series_study.engine) as db:
        token = admit_preparation(
            db,
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            principal_id=DEVELOPER_USER_ID,
            ttl_seconds=60,
        ).token
        db.commit()
    try:
        yield
    finally:
        with Session(series_study.engine) as db:
            finish_preparation(db, token)
            db.commit()


def test_a_second_request_for_one_version_is_refused_not_a_server_error(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    version_id = UUID(_detail(series_study, artifact_id)["artifact"]["head_version_id"])
    other_id = _created_artifact(
        series_study, {**_timeseries_spec(series_study), "title": "Other chart"}
    )
    assert _async_refresh(series_study, other_id).status_code == 202

    contended: list = []

    def contend() -> None:
        try:
            contended.append(_async_refresh(series_study, artifact_id))
        except Exception as exc:  # noqa: BLE001 - the unfenced insert raised here
            contended.append(exc)

    with Session(series_study.engine) as blocker:
        blocker.execute(
            select(ArtifactVersion.id).where(ArtifactVersion.id == version_id).with_for_update()
        )
        winning_request_id = _queue(blocker, artifact_id, version_id)
        thread = Thread(target=contend)
        thread.start()
        wait_for_blocked_session(blocker)
        assert not contended, "the second enqueue did not wait for the first"
        blocker.commit()
        thread.join(20)

    assert len(contended) == 1 and not isinstance(contended[0], Exception), contended
    assert contended[0].status_code == 409, contended[0].text
    assert contended[0].json()["detail"]["code"] == "artifact_materialization_in_flight"
    with Session(series_study.engine) as db:
        requests = db.scalars(
            select(ArtifactMaterializationRequest)
            .join(Job, Job.id == ArtifactMaterializationRequest.id)
            .where(
                ArtifactMaterializationRequest.target_version_id == version_id,
                Job.state == "queued",
            )
        ).all()
        assert [request.id for request in requests] == [winning_request_id]


def test_a_claim_whose_lease_lapsed_is_refused_and_not_renewed(series_study):
    _async_refresh(series_study, _created_artifact(series_study, _timeseries_spec(series_study)))
    brief = replace(ARTIFACT_KIND, policy=replace(ARTIFACT_KIND.policy, lease_seconds=1))
    claim = _claim(series_study.engine, brief)
    with Session(series_study.engine) as db:
        expiry = db.get_one(Job, claim.job_id).lease_expires_at
        assert expiry is not None
        await_database_clock(db, expiry)

    assert _heartbeat(series_study.engine, claim) == "lease_expired"
    assert _job(series_study.engine, claim.job_id).lease_expires_at == expiry
