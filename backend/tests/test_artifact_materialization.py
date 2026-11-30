"""Durable asynchronous materialization: claims, reauthorization and publication fences."""

from contextlib import contextmanager, suppress
from dataclasses import replace
from datetime import timedelta
from threading import Thread
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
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
    ScientificPreparationAdmission,
    WorkspaceMembership,
)
from app.services import scientific_queries
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.scientific_admission import admit_preparation, finish_preparation
from app.workers import artifact_control, job_queue
from app.workers.artifact_control import ARTIFACT_KIND
from app.workers.attempt_updates import control_engine
from app.workers.job_queue import transact
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _database_url,
    _detail,
    _table_spec,
    _timeseries_spec,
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

_CLAIM_STAMPS = ("claimed_at", "lease_expires_at", "sql_deadline_at", "wall_deadline_at")


def _heartbeat(engine, claim):
    return transact(engine, lambda db: job_queue.heartbeat(db, claim))


def _job(engine, request_id):
    with Session(engine) as db:
        return db.get(Job, request_id)


def _held(db):
    """Return the preparation admissions that claims of jobs hold."""
    return (
        db.query(ScientificPreparationAdmission)
        .filter(
            ScientificPreparationAdmission.job_id.is_not(None),
            ScientificPreparationAdmission.finished_at.is_(None),
        )
        .all()
    )


def _async_version(series_study, artifact_id, spec, *, key=None):
    return series_study.client.post(
        f"/api/artifacts/{artifact_id}/versions",
        headers={
            "Idempotency-Key": key or str(uuid4()),
            "If-Match": series_study.etag(artifact_id),
        },
        json={"spec": spec, "preparation": "async"},
    )


def _request(engine, request_id):
    with Session(engine) as db:
        return db.get(ArtifactMaterializationRequest, request_id)


def test_an_async_create_publishes_only_through_its_claimed_attempt(series_study):
    spec = _timeseries_spec(series_study)
    inline_id = _created_artifact(series_study, spec)
    inline = _detail(series_study, inline_id)
    accepted = series_study.client.post(
        "/api/artifacts",
        headers={"Idempotency-Key": str(uuid4())},
        json={"spec": spec, "preparation": "async"},
    )
    assert accepted.status_code == 202, accepted.text
    request_id = UUID(accepted.json()["result"]["id"])
    assert accepted.json()["result"]["kind"] == "artifact_request"

    listed = series_study.client.get("/api/artifact-materialization-requests").json()
    assert [item["id"] for item in listed["items"]] == [str(request_id)]
    assert listed["items"][0]["state"] == "queued"

    pending = _request(series_study.engine, request_id)
    with Session(series_study.engine) as db:
        artifact = db.get(Artifact, pending.artifact_id)
        assert artifact.head_version_id == pending.target_version_id
        assert artifact.head_materialization_id is None
        assert db.query(ArtifactMaterialization).count() == 1
        queued = db.get(ArtifactVersion, pending.target_version_id)
        assert queued.definition_hash == inline["head_version"]["definition_hash"]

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

    with Session(series_study.engine) as db:
        published = db.get(ArtifactMaterialization, finished.materialization_id)
        inline_head = db.get(ArtifactMaterialization, UUID(inline["head_materialization"]["id"]))
        assert published.dedup_key == inline_head.dedup_key


def test_an_old_completion_cannot_replace_a_newer_head(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(series_study.engine)
    assert claim is not None

    versioned = series_study.client.post(
        f"/api/artifacts/{artifact_id}/versions",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(artifact_id)},
        json={"spec": _timeseries_spec(series_study, point_budget=4)},
    )
    assert versioned.status_code == 200, versioned.text
    newer = _detail(series_study, artifact_id)["head_materialization"]["id"]

    assert materialize(claim, series_study.engine) == "head_advanced"
    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == newer
    assert _request(series_study.engine, request_id).materialization_id is None


def test_cancelling_a_queued_request_ends_it_and_it_is_never_claimed(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    cancelled = series_study.client.post(
        f"/api/artifact-materialization-requests/{request_id}/cancel",
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert cancelled.status_code == 200, cancelled.text
    row = _job(series_study.engine, request_id)
    assert row.state == "cancelled" and row.finished_at is not None
    assert _claim(series_study.engine) is None
    repeated = series_study.client.post(
        f"/api/artifact-materialization-requests/{request_id}/cancel",
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert repeated.status_code == 409
    assert repeated.json()["detail"]["code"] == "artifact_request_terminal"


def test_cancelling_a_running_request_publishes_nothing(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    head = _detail(series_study, artifact_id)["head_materialization"]["id"]
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(series_study.engine)
    assert claim is not None
    cancelled = series_study.client.post(
        f"/api/artifact-materialization-requests/{request_id}/cancel",
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert cancelled.status_code == 200, cancelled.text

    assert materialize(claim, series_study.engine) == "cancelled"
    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == head
    with Session(series_study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1
    assert _job(series_study.engine, request_id).cancel_requested_at is not None


def test_an_input_edit_between_claim_and_publication_is_refused(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    head = _detail(series_study, artifact_id)["head_materialization"]["id"]
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(series_study.engine)
    assert claim is not None

    original = artifact_control.publish_materialization

    def edit_then_publish(db, published_claim, prepared):
        with Session(series_study.engine) as writer:
            bump_run_data_revisions(
                writer, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[series_study.run_ids[0]]
            )
            writer.commit()
        return original(db, published_claim, prepared)

    artifact_control.publish_materialization = edit_then_publish
    try:
        outcome = materialize(claim, series_study.engine)
    finally:
        artifact_control.publish_materialization = original
    assert outcome == "inputs_changed"
    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == head
    assert _request(series_study.engine, request_id).materialization_id is None
    with Session(series_study.engine) as db:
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


def test_a_revoked_membership_publishes_nothing(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(series_study.engine)
    assert claim is not None

    with Session(series_study.engine) as db:
        db.get(
            WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
        ).is_active = False
        db.commit()

    assert materialize(claim, series_study.engine) == "authority_revoked"
    assert _request(series_study.engine, request_id).materialization_id is None
    with Session(series_study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1


def test_a_lost_connection_during_reauthorization_is_not_a_revoked_credential(series_study):
    """A publication that cannot reach the database is transient, never a hard failure."""
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(series_study.engine)
    assert claim is not None

    original = artifact_control.assert_live_workspace_authority

    def unreachable(db, principal, minimum_role):
        raise OSError("control connection lost")

    artifact_control.assert_live_workspace_authority = unreachable
    try:
        outcome = materialize(claim, series_study.engine)
    finally:
        artifact_control.assert_live_workspace_authority = original
    assert outcome == "internal_error"
    assert _request(series_study.engine, request_id).materialization_id is None


def test_an_artifact_request_runs_three_immediate_attempts_on_a_two_minute_lease(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    request_id = UUID(_async_refresh(series_study, artifact_id).json()["result"]["id"])
    states, windows = [], []
    while (claim := _claim(series_study.engine)) is not None:
        job = _job(series_study.engine, request_id)
        windows.append(
            (
                job.lease_expires_at - job.claimed_at,
                job.sql_deadline_at - job.claimed_at,
                job.wall_deadline_at - job.claimed_at,
            )
        )
        states.append(_release(series_study.engine, claim, "worker_stopped"))

    assert states == ["queued", "queued", "failed"]
    assert windows == [(timedelta(seconds=120), timedelta(seconds=300), timedelta(seconds=600))] * 3
    assert _job(series_study.engine, request_id).error_code == "worker_stopped"


def test_a_superseded_attempt_can_no_longer_transition_its_request(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    first = _claim(series_study.engine)
    _release(series_study.engine, first, "lease_expired")
    second = _claim(series_study.engine)
    assert second is not None and second.attempt == 2

    assert _release(series_study.engine, first, "internal_error") is None
    assert _job(series_study.engine, request_id).state == "running"
    assert materialize(first, series_study.engine) == "lease_lost"
    assert materialize(second, series_study.engine) is None


def test_an_async_version_installs_its_definition_and_head_together(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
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


def test_only_one_live_request_exists_per_version_and_slots_are_bounded(series_study):
    first_id = _created_artifact(series_study, _timeseries_spec(series_study))
    second_id = _created_artifact(
        series_study, {**_timeseries_spec(series_study), "title": "Second chart"}
    )
    third_id = _created_artifact(
        series_study, {**_timeseries_spec(series_study), "title": "Third chart"}
    )
    assert _async_refresh(series_study, first_id).status_code == 202
    duplicate = _async_refresh(series_study, first_id)
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "artifact_materialization_in_flight"

    assert _async_refresh(series_study, second_id).status_code == 202
    assert _async_refresh(series_study, third_id).status_code == 202
    claims = [_claim(series_study.engine), _claim(series_study.engine)]
    assert all(claim is not None for claim in claims)
    assert _claim(series_study.engine) is None, "one principal holds only two shared slots"
    with Session(series_study.engine) as db:
        assert {row.job_id for row in _held(db)} == {claim.job_id for claim in claims}


def _queue(db, artifact_id, version_id, **authority):
    """Stage a queued job and its request for ``version_id``, copied from the first request."""
    template = (
        db.query(ArtifactMaterializationRequest)
        .order_by(ArtifactMaterializationRequest.created_at)
        .first()
    )
    asked = db.get(Job, template.id)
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
            "api_key_fingerprint": asked.api_key_fingerprint,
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
            db.get(Artifact, artifact_id).head_version_id,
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
        assert db.get(Job, colleague_request_id).state == "queued"
        assert [row.job_id for row in _held(db)] == [claim.job_id]


def test_a_failed_attempt_leaves_the_request_discoverable_with_its_reason(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(series_study.engine)

    assert _release(series_study.engine, claim, "internal_error") == "failed"
    read = series_study.client.get(f"/api/artifact-materialization-requests/{request_id}").json()
    assert read["state"] == "failed" and read["failure_code"] == "internal_error"
    assert read["materialization_id"] is None
    with Session(series_study.engine) as db:
        assert _held(db) == []
    filtered = series_study.client.get(
        "/api/artifact-materialization-requests", params={"state": "failed"}
    ).json()
    assert [item["id"] for item in filtered["items"]] == [str(request_id)]


def test_the_request_listing_pages_newest_first_behind_its_own_cursor(series_study):
    spec = _timeseries_spec(series_study)
    created = [
        series_study.client.post(
            "/api/artifacts",
            headers={"Idempotency-Key": str(uuid4())},
            json={"spec": spec, "preparation": "async"},
        ).json()["result"]["id"]
        for _ in range(2)
    ]
    first = series_study.client.get(
        "/api/artifact-materialization-requests", params={"limit": 1}
    ).json()
    assert [item["id"] for item in first["items"]] == [created[1]]
    second = series_study.client.get(
        "/api/artifact-materialization-requests",
        params={"limit": 1, "cursor": first["next_cursor"]},
    ).json()
    assert [item["id"] for item in second["items"]] == [created[0]]
    assert second["next_cursor"] is None
    foreign = series_study.client.get(
        "/api/artifact-materialization-requests",
        params={"limit": 1, "cursor": first["next_cursor"], "state": "queued"},
    )
    assert foreign.status_code == 422
    assert foreign.json()["detail"]["code"] == "invalid_cursor"


def test_a_stale_token_can_neither_heartbeat_nor_publish(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    _async_refresh(series_study, artifact_id)
    claim = _claim(series_study.engine)
    stale = replace(claim, token=uuid4())
    assert _heartbeat(series_study.engine, claim) is None
    assert _heartbeat(series_study.engine, stale) == "lease_lost"
    assert materialize(stale, series_study.engine) == "lease_lost"
    with Session(series_study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1


def test_the_version_a_request_names_is_the_only_one_it_can_publish_to(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    with Session(series_study.engine) as db:
        request = db.get(ArtifactMaterializationRequest, request_id)
        asked = db.get(Job, request_id)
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
    first_id = _created_artifact(series_study, _timeseries_spec(series_study))
    second_id = _created_artifact(
        series_study, {**_timeseries_spec(series_study), "title": "Second chart"}
    )
    assert _async_refresh(series_study, first_id).status_code == 202
    assert _async_refresh(series_study, second_id).status_code == 202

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


@contextmanager
def _registered_backend(series_study, claim):
    """Register a live scientific connection on the claimed job; yield its backend PID."""
    science = control_engine(_database_url(series_study.engine), "fermplot-artifact-orphan")
    connection = science.connect()
    try:
        assert transact(
            series_study.engine,
            lambda db: job_queue.register_backend(
                db, claim, connection, "fermplot-artifact-orphan"
            ),
        )
        yield _job(series_study.engine, claim.job_id).backend_pid
    finally:
        # The reaper proved this backend absent by terminating it, so closing the
        # client side of that same connection reports the shutdown it caused.
        with suppress(OperationalError):
            connection.close()
        science.dispose()


def _backends(engine, pid):
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT count(*) FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}
        ).scalar_one()


def test_a_failed_claim_keeps_its_shared_slot_until_its_backend_is_gone(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    _async_refresh(series_study, artifact_id)
    claim = _claim(series_study.engine)

    with _registered_backend(series_study, claim) as backend_pid:
        state = _release(series_study.engine, claim, "internal_error", backend_confirmed=False)
        with Session(series_study.engine) as db:
            assert state == "failed"
            assert [row.job_id for row in _held(db)] == [claim.job_id]

        assert transact(series_study.engine, job_queue.reap) == 1

    with Session(series_study.engine) as db:
        assert _held(db) == []
    assert _backends(series_study.engine, backend_pid) == 0


def test_the_reaper_requeues_an_orphaned_claim_and_ends_its_backend(series_study, backdate_row):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    head = _detail(series_study, artifact_id)["head_materialization"]["id"]
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(series_study.engine)

    with _registered_backend(series_study, claim) as backend_pid:
        backdate_row("jobs", request_id, timedelta(seconds=121), *_CLAIM_STAMPS)
        assert transact(series_study.engine, job_queue.reap) == 1

    job = _job(series_study.engine, request_id)
    assert (job.state, job.attempt_count, job.backend_pid) == ("queued", 1, None)
    with Session(series_study.engine) as db:
        assert _held(db) == []
    assert _backends(series_study.engine, backend_pid) == 0, (
        "the registered science backend must be proven absent"
    )
    assert materialize(claim, series_study.engine) == "lease_lost"
    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == head
    assert materialize(_claim(series_study.engine), series_study.engine) is None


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
        _queue(blocker, artifact_id, version_id)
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
        assert (
            db.query(ArtifactMaterializationRequest).filter_by(target_version_id=version_id).count()
            == 1
        )


def _claimed_refresh(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    _async_refresh(series_study, artifact_id)
    claim = _claim(series_study.engine)
    assert claim is not None
    return claim


def test_a_claim_whose_job_was_requeued_elsewhere_stops_on_its_next_heartbeat(series_study):
    claim = _claimed_refresh(series_study)
    assert _release(series_study.engine, claim, "worker_stopped") == "queued"

    assert _heartbeat(series_study.engine, claim) == "lease_lost"
    assert materialize(claim, series_study.engine) == "lease_lost"


def test_a_claim_whose_lease_lapsed_is_refused_and_not_renewed(series_study):
    _async_refresh(series_study, _created_artifact(series_study, _timeseries_spec(series_study)))
    brief = replace(ARTIFACT_KIND, policy=replace(ARTIFACT_KIND.policy, lease_seconds=1))
    claim = _claim(series_study.engine, brief)
    with Session(series_study.engine) as db:
        expiry = db.get_one(Job, claim.job_id).lease_expires_at
        await_database_clock(db, expiry)

    assert _heartbeat(series_study.engine, claim) == "lease_expired"
    assert _job(series_study.engine, claim.job_id).lease_expires_at == expiry


def test_a_claim_whose_job_failed_is_a_lost_lease_not_a_cancellation(series_study):
    claim = _claimed_refresh(series_study)
    assert _release(series_study.engine, claim, "internal_error") == "failed"
    assert _job(series_study.engine, claim.job_id).cancel_requested_at is None

    assert _heartbeat(series_study.engine, claim) == "lease_lost"


def test_a_heartbeat_renews_the_lease_from_database_time(series_study, monkeypatch):
    claim = _claimed_refresh(series_study)
    skewed_application_clock(monkeypatch)

    assert _heartbeat(series_study.engine, claim) is None
    with Session(series_study.engine) as db:
        remaining = db.scalar(
            select(Job.lease_expires_at - func.clock_timestamp()).where(Job.id == claim.job_id)
        )
    assert timedelta(0) < remaining <= timedelta(seconds=120)
