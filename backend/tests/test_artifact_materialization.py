"""Durable asynchronous materialization: claims, reauthorization and publication fences."""

from contextlib import contextmanager, suppress
from functools import partial
from datetime import datetime, timedelta, timezone
from threading import Event, Thread
from time import monotonic
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError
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
    ArtifactMaterializationAttempt,
    ArtifactMaterializationRequest,
    ArtifactVersion,
    ScientificPreparationAdmission,
    WorkspaceMembership,
)
from app.services import scientific_queries
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.scientific_admission import admit_preparation, finish_preparation
from app.workers.artifact_child import run_attempt
from app.workers.artifact_control import (
    ArtifactAttemptGuard,
    claim_next_request,
    finalize_attempt,
)
from app.workers.artifact_supervisor import ARTIFACT_CONSUMER
from app.workers.process_identity import HostIdentity
from app.workers.response_control import AttemptRefused, control_engine
from app.workers.response_watchdog import ResponseWatchdog
from tests.database_synchronization import wait_for_blocked_session
from tests.export_control_fixtures import await_database_clock
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _database_url,
    _detail,
    _table_spec,
    _timeseries_spec,
)
from tests.artifact_fixtures import (
    artifact_study as artifact_study,
    series_study as series_study,
)
from tests.preview_fixtures import _dead_pid
from tests.response_fixtures import clock_after, runtime_supervisor_settings

pytestmark = pytest.mark.integration

HOST = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026531836, service_instance_id=uuid4())
_finalize = partial(finalize_attempt, actor_name="artifact-test-supervisor")


def _claim(engine, **overrides):
    with Session(engine) as db:
        return claim_next_request(
            db, host=HOST, supervisor_pid=4243, supervisor_start_ticks=7, **overrides
        )


def _async_version(series_study, artifact_id, spec, *, key=None):
    return series_study.client.post(
        f"/api/artifacts/{artifact_id}/versions",
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": series_study.etag(artifact_id)},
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
    assert claim is not None and claim.request_id == request_id
    assert _request(series_study.engine, request_id).state == "running"

    outcome = run_attempt(claim, database_url=_database_url(series_study.engine), stop=Event())
    assert outcome["outcome"] == "published", outcome

    finished = _request(series_study.engine, request_id)
    assert finished.state == "succeeded"
    assert str(finished.materialization_id) == outcome["materialization_id"]
    detail = _detail(series_study, finished.artifact_id)
    assert detail["head_materialization"]["id"] == outcome["materialization_id"]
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

    outcome = run_attempt(claim, database_url=_database_url(series_study.engine), stop=Event())
    assert outcome == {"outcome": "failed", "code": "head_advanced", "transient": False}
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
    row = _request(series_study.engine, request_id)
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

    outcome = run_attempt(claim, database_url=_database_url(series_study.engine), stop=Event())
    assert outcome == {"outcome": "failed", "code": "cancelled", "transient": False}
    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == head
    with Session(series_study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1
    assert _request(series_study.engine, request_id).cancel_requested_at is not None


def test_an_input_edit_between_claim_and_publication_is_refused(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    head = _detail(series_study, artifact_id)["head_materialization"]["id"]
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(series_study.engine)
    assert claim is not None

    from app.workers import artifact_child

    original = artifact_child.publish_materialization

    def edit_then_publish(db, published_claim, prepared):
        with Session(series_study.engine) as writer:
            bump_run_data_revisions(
                writer, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[series_study.run_ids[0]]
            )
            writer.commit()
        return original(db, published_claim, prepared)

    artifact_child.publish_materialization = edit_then_publish
    try:
        outcome = run_attempt(claim, database_url=_database_url(series_study.engine), stop=Event())
    finally:
        artifact_child.publish_materialization = original
    assert outcome == {"outcome": "failed", "code": "inputs_changed", "transient": False}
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
    outcome = run_attempt(claim, database_url=_database_url(artifact_study.engine), stop=Event())
    assert outcome == {"outcome": "failed", "code": "not_found", "transient": False}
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

    outcome = run_attempt(claim, database_url=_database_url(series_study.engine), stop=Event())
    assert outcome == {
        "outcome": "failed",
        "code": "authorization_revoked",
        "transient": False,
    }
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

    from app.workers import artifact_control

    original = artifact_control.assert_live_workspace_authority

    def unreachable(db, principal, minimum_role):
        raise OSError("control connection lost")

    artifact_control.assert_live_workspace_authority = unreachable
    try:
        outcome = run_attempt(claim, database_url=_database_url(series_study.engine), stop=Event())
    finally:
        artifact_control.assert_live_workspace_authority = original
    assert outcome == {"outcome": "failed", "code": "internal_error", "transient": False}
    assert _request(series_study.engine, request_id).materialization_id is None


def test_a_transient_failure_requeues_only_once_its_containment_is_proven(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(series_study.engine)
    assert claim is not None

    with Session(series_study.engine) as db:
        unproven = _finalize(
            db,
            request_id=claim.request_id,
            attempt_id=claim.attempt_id,
            token=claim.token,
            code="supervisor_lost",
            exit_confirmed=False,
            backend_confirmed=False,
        )
        db.commit()
    assert unproven == "running"
    assert _claim(series_study.engine) is None, "an unreleased attempt keeps its request"

    with Session(series_study.engine) as db:
        released = _finalize(
            db,
            request_id=claim.request_id,
            attempt_id=claim.attempt_id,
            token=claim.token,
            code="supervisor_lost",
            exit_confirmed=True,
            backend_confirmed=True,
        )
        db.commit()
    assert released == "queued"
    assert _request(series_study.engine, request_id).state == "queued"
    second = _claim(series_study.engine)
    assert second is not None and second.attempt_number == 2


def test_an_artifact_request_runs_three_immediate_attempts_on_a_two_minute_lease(
    series_study, monkeypatch, tmp_path
):
    settings = runtime_supervisor_settings(monkeypatch, tmp_path, "build_artifact_supervisor")
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    _async_refresh(series_study, artifact_id)
    states = []
    while (claim := _claim(
        series_study.engine,
        lease_seconds=settings["lease_seconds"],
        sql_deadline_seconds=settings["sql_deadline_seconds"],
        wall_deadline_seconds=settings["wall_deadline_seconds"],
    )) is not None:
        with Session(series_study.engine) as db:
            states.append(_finalize(
                db,
                request_id=claim.request_id,
                attempt_id=claim.attempt_id,
                token=claim.token,
                code="supervisor_lost",
                exit_confirmed=True,
                backend_confirmed=True,
            ))
            db.commit()
    with series_study.engine.connect() as connection:
        windows = connection.execute(text(
            "SELECT lease_expires_at - claimed_at, sql_deadline_at - claimed_at,"
            " wall_deadline_at - claimed_at FROM artifact_materialization_attempts"
            " ORDER BY attempt_number"
        )).all()
    assert states == ["queued", "queued", "failed"]
    assert [tuple(window) for window in windows] == [
        (timedelta(seconds=120), timedelta(seconds=300), timedelta(seconds=600))
    ] * 3
    assert settings["heartbeat_seconds"] == 20


def test_a_superseded_attempt_can_no_longer_transition_its_request(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    first = _claim(series_study.engine)
    with Session(series_study.engine) as db:
        _finalize(
            db,
            request_id=first.request_id,
            attempt_id=first.attempt_id,
            token=first.token,
            code="lease_expired",
            exit_confirmed=True,
            backend_confirmed=True,
        )
        db.commit()
    second = _claim(series_study.engine)
    assert second is not None and second.attempt_number == 2

    with Session(series_study.engine) as db:
        late = _finalize(
            db,
            request_id=first.request_id,
            attempt_id=first.attempt_id,
            token=first.token,
            code="internal_error",
            exit_confirmed=True,
            backend_confirmed=True,
        )
        db.commit()
    assert late is None
    assert _request(series_study.engine, request_id).state == "running"
    outcome = run_attempt(second, database_url=_database_url(series_study.engine), stop=Event())
    assert outcome["outcome"] == "published", outcome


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
    outcome = run_attempt(claim, database_url=_database_url(series_study.engine), stop=Event())
    assert outcome["outcome"] == "published", outcome
    after = _detail(series_study, artifact_id)
    assert after["artifact"]["head_version_id"] != before["artifact"]["head_version_id"]
    assert after["head_materialization"]["version_id"] == after["artifact"]["head_version_id"]
    assert after["artifact"]["freshness"]["definition_state"] == "current"
    assert _request(series_study.engine, request_id).state == "succeeded"
    assert after["artifact"]["title"] == "Renamed chart"
    assert after["head_version"]["title"] == "Renamed chart"
    listed = series_study.client.get("/api/artifacts").json()["items"]
    assert [item["title"] for item in listed if item["id"] == str(artifact_id)] == [
        "Renamed chart"
    ]


def test_only_one_live_request_exists_per_version_and_slots_are_bounded(series_study):
    first_id = _created_artifact(series_study, _timeseries_spec(series_study))
    second_id = _created_artifact(series_study, {**_timeseries_spec(series_study), "title": "Second chart"})
    third_id = _created_artifact(series_study, {**_timeseries_spec(series_study), "title": "Third chart"})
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
        held = db.query(ArtifactMaterializationAttempt).all()
        assert len(held) == 2 and all(row.released_at is None for row in held)
        assert len({row.admission_id for row in held}) == 2


def _queue_for_colleague(series_study, artifact_id):
    """Queue a refresh of ``artifact_id`` initiated by a second principal in the workspace."""
    colleague_id = uuid4()
    with Session(series_study.engine) as db:
        template = (
            db.query(ArtifactMaterializationRequest)
            .order_by(ArtifactMaterializationRequest.created_at)
            .first()
        )
        request = ArtifactMaterializationRequest(
            id=uuid4(),
            workspace_id=template.workspace_id,
            artifact_id=artifact_id,
            target_version_id=db.get(Artifact, artifact_id).head_version_id,
            kind=template.kind,
            request_digest=template.request_digest,
            intent=template.intent,
            receipt_id=template.receipt_id,
            state="queued",
            attempt_count=0,
            control_revision=1,
            principal_id=colleague_id,
            principal_type="user",
            actor_name="Colleague",
            credential_kind=template.credential_kind,
            session_id=template.session_id,
            credential_expires_at=template.credential_expires_at,
            api_key_fingerprint=template.api_key_fingerprint,
        )
        db.add(request)
        db.commit()
        return request.id, colleague_id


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
    second_id = _created_artifact(series_study, {**_timeseries_spec(series_study), "title": "Second chart"})
    assert _async_refresh(series_study, first_id).status_code == 202
    colleague_request_id, colleague_id = _queue_for_colleague(series_study, second_id)
    _hold_slots(series_study.engine, [DEVELOPER_USER_ID, DEVELOPER_USER_ID])

    claim = _claim(series_study.engine)

    assert claim is not None
    assert claim.request_id == colleague_request_id
    with Session(series_study.engine) as db:
        admission = db.get(ScientificPreparationAdmission, claim.admission_id)
        assert admission.principal_id == colleague_id
        states = {
            row.principal_id: row.state for row in db.query(ArtifactMaterializationRequest).all()
        }
    assert states == {DEVELOPER_USER_ID: "queued", colleague_id: "running"}
    assert _claim(series_study.engine) is None


def test_a_workspace_at_its_limit_claims_none_of_its_requests(series_study):
    first_id = _created_artifact(series_study, _timeseries_spec(series_study))
    second_id = _created_artifact(series_study, {**_timeseries_spec(series_study), "title": "Second chart"})
    assert _async_refresh(series_study, first_id).status_code == 202
    colleague_request_id, _ = _queue_for_colleague(series_study, second_id)
    _hold_slots(series_study.engine, [uuid4() for _ in range(7)])

    claim = _claim(series_study.engine)
    assert claim is not None and claim.request_id != colleague_request_id

    assert _claim(series_study.engine) is None
    with Session(series_study.engine) as db:
        assert db.get(ArtifactMaterializationRequest, colleague_request_id).state == "queued"
        assert db.query(ArtifactMaterializationAttempt).count() == 1


def test_a_failed_attempt_leaves_the_request_discoverable_with_its_reason(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(series_study.engine)

    with Session(series_study.engine) as db:
        state = _finalize(
            db,
            request_id=claim.request_id,
            attempt_id=claim.attempt_id,
            token=claim.token,
            code="internal_error",
            exit_confirmed=True,
            backend_confirmed=True,
        )
        db.commit()
    assert state == "failed"
    read = series_study.client.get(f"/api/artifact-materialization-requests/{request_id}").json()
    assert read["state"] == "failed" and read["failure_code"] == "internal_error"
    assert read["materialization_id"] is None
    with Session(series_study.engine) as db:
        assert db.get(ArtifactMaterializationAttempt, claim.attempt_id).released_at is not None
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
    from dataclasses import replace

    from app.workers.artifact_control import heartbeat_attempt

    stale = replace(claim, token=uuid4())
    with Session(series_study.engine) as db:
        assert heartbeat_attempt(db, claim)
        assert not heartbeat_attempt(db, stale)
    outcome = run_attempt(stale, database_url=_database_url(series_study.engine), stop=Event())
    assert outcome == {"outcome": "failed", "code": "lease_expired", "transient": True}
    with Session(series_study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1


def test_the_version_a_request_names_is_the_only_one_it_can_publish_to(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    with Session(series_study.engine) as db:
        request = db.get(ArtifactMaterializationRequest, request_id)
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
            principal_id=request.principal_id,
            principal_type=request.principal_type,
            actor_name=request.actor_name,
            credential_kind=request.credential_kind,
        )
        db.add(other)
        db.commit()
        with pytest.raises(Exception) as error:
            db.execute(
                ArtifactMaterializationRequest.__table__.update()
                .where(ArtifactMaterializationRequest.id == request_id)
                .values(target_version_id=other.id)
            )
        assert "immutable" in str(error.value)
        db.rollback()


def test_a_claim_and_an_interactive_query_contend_for_one_shared_allowance(series_study):
    """One principal's two slots cover materialization and interactive reads together."""
    first_id = _created_artifact(series_study, _timeseries_spec(series_study))
    second_id = _created_artifact(series_study, {**_timeseries_spec(series_study), "title": "Second chart"})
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
        held = db.get(ArtifactMaterializationAttempt, claim.attempt_id)
        admission = db.get(ScientificPreparationAdmission, held.admission_id)
        assert admission.finished_at is None
        assert admission.principal_id == DEVELOPER_USER_ID
        assert admission.workspace_id == DEVELOPMENT_SANDBOX_ID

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


def test_finalising_an_attempt_gives_its_shared_slot_back(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    _async_refresh(series_study, artifact_id)
    claim = _claim(series_study.engine)
    with Session(series_study.engine) as db:
        admission_id = db.get(ArtifactMaterializationAttempt, claim.attempt_id).admission_id
        assert db.get(ScientificPreparationAdmission, admission_id).finished_at is None
        # Containment is not yet proven, so the slot must stay charged.
        _finalize(
            db,
            request_id=claim.request_id,
            attempt_id=claim.attempt_id,
            token=claim.token,
            code="internal_error",
            exit_confirmed=False,
            backend_confirmed=False,
        )
        db.commit()
        assert db.get(ScientificPreparationAdmission, admission_id).finished_at is None
        assert db.get(ArtifactMaterializationAttempt, claim.attempt_id).released_at is None
        _finalize(
            db,
            request_id=claim.request_id,
            attempt_id=claim.attempt_id,
            token=claim.token,
            code="internal_error",
            exit_confirmed=True,
            backend_confirmed=True,
        )
        db.commit()
        assert db.get(ScientificPreparationAdmission, admission_id).finished_at is not None
        assert db.get(ArtifactMaterializationAttempt, claim.attempt_id).released_at is not None


def test_the_watchdog_releases_an_orphaned_attempt_and_ends_its_backend(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    head = _detail(series_study, artifact_id)["head_materialization"]["id"]
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    with Session(series_study.engine) as db:
        claim = claim_next_request(
            db,
            host=HOST,
            supervisor_pid=_dead_pid(),
            supervisor_start_ticks=1,
            lease_seconds=60,
            wall_deadline_seconds=60,
            sql_deadline_seconds=60,
        )
    assert claim is not None

    science = control_engine(_database_url(series_study.engine), "fermplot-artifact-orphan")
    connection = science.connect()
    try:
        guard = ArtifactAttemptGuard(
            control_engine(_database_url(series_study.engine), "fermplot-artifact-orphan-control"),
            claim,
            stop=Event(),
            wall_deadline_monotonic=monotonic() + 60,
        )
        guard.register_backend(connection)
        with Session(series_study.engine) as db:
            attempt = db.get(ArtifactMaterializationAttempt, claim.attempt_id)
            assert attempt.backend_pid is not None
            assert attempt.admission_id is not None
            backend_pid = attempt.backend_pid

        watchdog = ResponseWatchdog(
            control_engine(_database_url(series_study.engine), "fermplot-artifact-watchdog"),
            host=HOST,
            now=clock_after(61),
        )
        assert watchdog.run_once() >= 1
    finally:
        # The watchdog proved this backend absent by terminating it, so closing the
        # client side of that same connection reports the shutdown it caused.
        with suppress(OperationalError):
            connection.close()
        science.dispose()

    with Session(series_study.engine) as db:
        attempt = db.get(ArtifactMaterializationAttempt, claim.attempt_id)
        assert attempt.finished_at is not None
        assert attempt.terminal_reason == "deadline_exceeded"
        assert attempt.exit_confirmed_at is not None
        assert attempt.backend_pid is None and attempt.released_at is not None
        assert db.get(ScientificPreparationAdmission, attempt.admission_id).finished_at is not None
        alive = db.execute(
            text("SELECT count(*) FROM pg_stat_activity WHERE pid = :pid"), {"pid": backend_pid}
        ).scalar_one()
        assert alive == 0, "the registered science backend must be proven absent"
    read = series_study.client.get(f"/api/artifact-materialization-requests/{request_id}").json()
    assert read["state"] == "failed" and read["materialization_id"] is None
    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == head
    assert _claim(series_study.engine) is None, "a failed request keeps no queued work"


def test_a_second_request_for_one_version_is_refused_not_a_server_error(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    version_id = UUID(_detail(series_study, artifact_id)["artifact"]["head_version_id"])
    other_id = _created_artifact(series_study, {**_timeseries_spec(series_study), "title": "Other chart"})
    assert _async_refresh(series_study, other_id).status_code == 202

    contended: list = []

    def contend() -> None:
        try:
            contended.append(_async_refresh(series_study, artifact_id))
        except Exception as exc:  # noqa: BLE001 - the unfenced insert raised here
            contended.append(exc)

    with Session(series_study.engine) as blocker:
        template = blocker.query(ArtifactMaterializationRequest).one()
        blocker.execute(
            select(ArtifactVersion.id)
            .where(ArtifactVersion.id == version_id)
            .with_for_update()
        )
        blocker.add(
            ArtifactMaterializationRequest(
                id=uuid4(),
                workspace_id=template.workspace_id,
                artifact_id=artifact_id,
                target_version_id=version_id,
                kind=template.kind,
                request_digest=template.request_digest,
                intent=template.intent,
                receipt_id=template.receipt_id,
                state="queued",
                attempt_count=0,
                control_revision=1,
                principal_id=template.principal_id,
                principal_type=template.principal_type,
                actor_name=template.actor_name,
                credential_kind=template.credential_kind,
                session_id=template.session_id,
                credential_expires_at=template.credential_expires_at,
                api_key_fingerprint=template.api_key_fingerprint,
            )
        )
        blocker.flush()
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
            db.query(ArtifactMaterializationRequest)
            .filter_by(target_version_id=version_id)
            .count()
            == 1
        )


def _claimed_refresh(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    _async_refresh(series_study, artifact_id)
    claim = _claim(series_study.engine)
    assert claim is not None
    return claim


def test_a_supervisor_whose_attempt_was_finished_elsewhere_stops_on_its_next_heartbeat(
    series_study,
):
    claim = _claimed_refresh(series_study)
    with Session(series_study.engine) as db:
        _finalize(
            db,
            request_id=claim.request_id,
            attempt_id=claim.attempt_id,
            token=claim.token,
            code="supervisor_lost",
            exit_confirmed=True,
            backend_confirmed=True,
        )
        db.commit()
    assert _request(series_study.engine, claim.request_id).state == "queued"

    assert ARTIFACT_CONSUMER.heartbeat(series_study.engine, claim, 120) == "lease_expired"
    guard = ArtifactAttemptGuard(
        series_study.engine, claim, stop=Event(), wall_deadline_monotonic=monotonic() + 60
    )
    with pytest.raises(AttemptRefused) as refused:
        guard.check_active()
    assert refused.value.code == "lease_expired"


def test_an_attempt_whose_lease_lapsed_is_refused_and_not_renewed(series_study):
    _async_refresh(series_study, _created_artifact(series_study, _timeseries_spec(series_study)))
    claim = _claim(series_study.engine, lease_seconds=1)
    with Session(series_study.engine) as db:
        expiry = db.get_one(ArtifactMaterializationAttempt, claim.attempt_id).lease_expires_at
        await_database_clock(db, expiry)

    assert ARTIFACT_CONSUMER.heartbeat(series_study.engine, claim, 120) == "lease_expired"
    with Session(series_study.engine) as db:
        assert db.get(ArtifactMaterializationAttempt, claim.attempt_id).lease_expires_at == expiry


def test_an_attempt_whose_request_failed_is_a_lost_lease_not_a_cancellation(series_study):
    claim = _claimed_refresh(series_study)
    with Session(series_study.engine) as db:
        _finalize(
            db,
            request_id=claim.request_id,
            attempt_id=claim.attempt_id,
            token=claim.token,
            code="internal_error",
            exit_confirmed=False,
            backend_confirmed=True,
        )
        db.commit()
    request = _request(series_study.engine, claim.request_id)
    assert (request.state, request.cancel_requested_at) == ("failed", None)

    assert ARTIFACT_CONSUMER.heartbeat(series_study.engine, claim, 120) == "lease_expired"


def test_a_heartbeat_renews_the_lease_from_database_time(series_study, monkeypatch):
    claim = _claimed_refresh(series_study)
    monkeypatch.setattr(
        "app.workers.artifact_control.utc_now",
        lambda: datetime(2099, 1, 1, tzinfo=timezone.utc),
    )

    assert ARTIFACT_CONSUMER.heartbeat(series_study.engine, claim, 120) is None
    with Session(series_study.engine) as db:
        remaining = db.scalar(
            select(ArtifactMaterializationAttempt.lease_expires_at - func.clock_timestamp()).where(
                ArtifactMaterializationAttempt.id == claim.attempt_id
            )
        )
    assert timedelta(0) < remaining <= timedelta(seconds=120)
