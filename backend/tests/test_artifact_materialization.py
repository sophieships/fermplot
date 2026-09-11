"""Durable asynchronous materialization: claims, reauthorization and publication fences."""

from contextlib import contextmanager, suppress
from threading import Event, Thread
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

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
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.scientific_admission import admit_preparation, finish_preparation
from app.workers.artifact_child import run_attempt
from app.workers.artifact_control import (
    ArtifactAttemptGuard,
    claim_next_request,
    finalize_attempt,
)
from app.workers.process_identity import HostIdentity
from app.workers.response_control import control_engine
from app.workers.response_watchdog import ResponseWatchdog
from tests.database_synchronization import wait_for_blocked_session
from tests.preview_fixtures import _dead_pid
from tests.test_artifacts_api import (  # noqa: F401
    _created_artifact,
    _detail,
    _timeseries_spec,
    study,
)

pytestmark = pytest.mark.integration

HOST = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026531836, service_instance_id=uuid4())


def _database_url(engine):
    return engine.url.render_as_string(hide_password=False)


def _claim(engine, **overrides):
    with Session(engine) as db:
        return claim_next_request(
            db, host=HOST, supervisor_pid=4243, supervisor_start_ticks=7, **overrides
        )


def _async_refresh(study, artifact_id, *, key=None):
    return study.client.post(
        f"/api/artifacts/{artifact_id}/refresh",
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": study.etag(artifact_id)},
        json={"preparation": "async"},
    )


def _async_version(study, artifact_id, spec, *, key=None):
    return study.client.post(
        f"/api/artifacts/{artifact_id}/versions",
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": study.etag(artifact_id)},
        json={"spec": spec, "preparation": "async"},
    )


def _request(engine, request_id):
    with Session(engine) as db:
        return db.get(ArtifactMaterializationRequest, request_id)


def test_an_async_create_publishes_only_through_its_claimed_attempt(study):
    accepted = study.client.post(
        "/api/artifacts",
        headers={"Idempotency-Key": str(uuid4())},
        json={"spec": _timeseries_spec(study), "preparation": "async"},
    )
    assert accepted.status_code == 202, accepted.text
    request_id = UUID(accepted.json()["result"]["id"])
    assert accepted.json()["result"]["kind"] == "artifact_request"

    listed = study.client.get("/api/artifact-materialization-requests").json()
    assert [item["id"] for item in listed["items"]] == [str(request_id)]
    assert listed["items"][0]["state"] == "queued"

    pending = _request(study.engine, request_id)
    with Session(study.engine) as db:
        artifact = db.get(Artifact, pending.artifact_id)
        assert artifact.head_version_id == pending.target_version_id
        assert artifact.head_materialization_id is None
        assert db.query(ArtifactMaterialization).count() == 0

    claim = _claim(study.engine)
    assert claim is not None and claim.request_id == request_id
    assert _request(study.engine, request_id).state == "running"

    outcome = run_attempt(claim, database_url=_database_url(study.engine), stop=Event())
    assert outcome["outcome"] == "published", outcome

    finished = _request(study.engine, request_id)
    assert finished.state == "succeeded"
    assert str(finished.materialization_id) == outcome["materialization_id"]
    detail = _detail(study, finished.artifact_id)
    assert detail["head_materialization"]["id"] == outcome["materialization_id"]
    assert detail["artifact"]["freshness"]["data_state"] == "fresh"
    assert detail["head_materialization"]["version_id"] == str(finished.target_version_id)


def test_an_old_completion_cannot_replace_a_newer_head(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    assert accepted.status_code == 202, accepted.text
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(study.engine)
    assert claim is not None

    versioned = study.client.post(
        f"/api/artifacts/{artifact_id}/versions",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": study.etag(artifact_id)},
        json={"spec": _timeseries_spec(study, point_budget=4)},
    )
    assert versioned.status_code == 200, versioned.text
    newer = _detail(study, artifact_id)["head_materialization"]["id"]

    outcome = run_attempt(claim, database_url=_database_url(study.engine), stop=Event())
    assert outcome == {"outcome": "failed", "code": "head_advanced", "transient": False}
    assert _detail(study, artifact_id)["head_materialization"]["id"] == newer
    assert _request(study.engine, request_id).materialization_id is None


def test_cancelling_a_queued_request_ends_it_and_it_is_never_claimed(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    cancelled = study.client.post(
        f"/api/artifact-materialization-requests/{request_id}/cancel",
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert cancelled.status_code == 200, cancelled.text
    row = _request(study.engine, request_id)
    assert row.state == "cancelled" and row.finished_at is not None
    assert _claim(study.engine) is None
    repeated = study.client.post(
        f"/api/artifact-materialization-requests/{request_id}/cancel",
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert repeated.status_code == 409
    assert repeated.json()["detail"]["code"] == "artifact_request_terminal"


def test_cancelling_a_running_request_publishes_nothing(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    head = _detail(study, artifact_id)["head_materialization"]["id"]
    accepted = _async_refresh(study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(study.engine)
    assert claim is not None
    cancelled = study.client.post(
        f"/api/artifact-materialization-requests/{request_id}/cancel",
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert cancelled.status_code == 200, cancelled.text

    outcome = run_attempt(claim, database_url=_database_url(study.engine), stop=Event())
    assert outcome == {"outcome": "failed", "code": "cancelled", "transient": False}
    assert _detail(study, artifact_id)["head_materialization"]["id"] == head
    with Session(study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1
    assert _request(study.engine, request_id).cancel_requested_at is not None


def test_an_input_edit_between_claim_and_publication_is_refused(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    head = _detail(study, artifact_id)["head_materialization"]["id"]
    accepted = _async_refresh(study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(study.engine)
    assert claim is not None

    from app.workers import artifact_child

    original = artifact_child.publish_materialization

    def edit_then_publish(db, published_claim, prepared):
        with Session(study.engine) as writer:
            bump_run_data_revisions(
                writer, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[study.run_ids[0]]
            )
            writer.commit()
        return original(db, published_claim, prepared)

    artifact_child.publish_materialization = edit_then_publish
    try:
        outcome = run_attempt(claim, database_url=_database_url(study.engine), stop=Event())
    finally:
        artifact_child.publish_materialization = original
    assert outcome == {"outcome": "failed", "code": "inputs_changed", "transient": False}
    assert _detail(study, artifact_id)["head_materialization"]["id"] == head
    assert _request(study.engine, request_id).materialization_id is None
    with Session(study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1


def test_a_revoked_membership_publishes_nothing(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(study.engine)
    assert claim is not None

    with Session(study.engine) as db:
        db.get(
            WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
        ).is_active = False
        db.commit()

    outcome = run_attempt(claim, database_url=_database_url(study.engine), stop=Event())
    assert outcome == {
        "outcome": "failed",
        "code": "authorization_revoked",
        "transient": False,
    }
    assert _request(study.engine, request_id).materialization_id is None
    with Session(study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1


def test_a_lost_connection_during_reauthorization_is_not_a_revoked_credential(study):
    """A publication that cannot reach the database is transient, never a hard failure."""
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(study.engine)
    assert claim is not None

    from app.workers import artifact_control

    original = artifact_control.assert_live_workspace_authority

    def unreachable(db, principal, minimum_role):
        raise OSError("control connection lost")

    artifact_control.assert_live_workspace_authority = unreachable
    try:
        outcome = run_attempt(claim, database_url=_database_url(study.engine), stop=Event())
    finally:
        artifact_control.assert_live_workspace_authority = original
    assert outcome == {"outcome": "failed", "code": "internal_error", "transient": False}
    assert _request(study.engine, request_id).materialization_id is None


def test_an_async_version_publishes_the_title_it_declared(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    renamed = {**_timeseries_spec(study, point_budget=4), "title": "Renamed chart"}
    accepted = _async_version(study, artifact_id, renamed)
    assert accepted.status_code == 202, accepted.text
    assert _detail(study, artifact_id)["artifact"]["title"] == "Titer over time"

    claim = _claim(study.engine)
    outcome = run_attempt(claim, database_url=_database_url(study.engine), stop=Event())
    assert outcome["outcome"] == "published", outcome
    after = _detail(study, artifact_id)
    assert after["artifact"]["title"] == "Renamed chart"
    assert after["head_version"]["title"] == "Renamed chart"
    listed = study.client.get("/api/artifacts").json()["items"]
    assert [item["title"] for item in listed if item["id"] == str(artifact_id)] == [
        "Renamed chart"
    ]


def test_a_transient_failure_requeues_only_once_its_containment_is_proven(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(study.engine)
    assert claim is not None

    with Session(study.engine) as db:
        unproven = finalize_attempt(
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
    assert _claim(study.engine) is None, "an unreleased attempt keeps its request"

    with Session(study.engine) as db:
        released = finalize_attempt(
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
    assert _request(study.engine, request_id).state == "queued"
    second = _claim(study.engine)
    assert second is not None and second.attempt_number == 2


def test_a_superseded_attempt_can_no_longer_transition_its_request(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    first = _claim(study.engine)
    with Session(study.engine) as db:
        finalize_attempt(
            db,
            request_id=first.request_id,
            attempt_id=first.attempt_id,
            token=first.token,
            code="lease_expired",
            exit_confirmed=True,
            backend_confirmed=True,
        )
        db.commit()
    second = _claim(study.engine)
    assert second is not None and second.attempt_number == 2

    with Session(study.engine) as db:
        late = finalize_attempt(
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
    assert _request(study.engine, request_id).state == "running"
    outcome = run_attempt(second, database_url=_database_url(study.engine), stop=Event())
    assert outcome["outcome"] == "published", outcome


def test_an_async_version_installs_its_definition_and_head_together(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    before = _detail(study, artifact_id)
    accepted = _async_version(study, artifact_id, _timeseries_spec(study, point_budget=4))
    assert accepted.status_code == 202, accepted.text
    request_id = UUID(accepted.json()["result"]["id"])

    pending = _detail(study, artifact_id)
    assert pending["artifact"]["version_count"] == 2
    assert pending["artifact"]["head_version_id"] == before["artifact"]["head_version_id"]
    assert (
        pending["artifact"]["head_materialization_id"]
        == before["artifact"]["head_materialization_id"]
    )
    history = study.client.get(f"/api/artifacts/{artifact_id}/versions").json()
    assert len(history["items"]) == 2

    claim = _claim(study.engine)
    outcome = run_attempt(claim, database_url=_database_url(study.engine), stop=Event())
    assert outcome["outcome"] == "published", outcome
    after = _detail(study, artifact_id)
    assert after["artifact"]["head_version_id"] != before["artifact"]["head_version_id"]
    assert after["head_materialization"]["version_id"] == after["artifact"]["head_version_id"]
    assert after["artifact"]["freshness"]["definition_state"] == "current"
    assert _request(study.engine, request_id).state == "succeeded"


def test_only_one_live_request_exists_per_version_and_slots_are_bounded(study):
    first_id = _created_artifact(study, _timeseries_spec(study))
    second_id = _created_artifact(study, {**_timeseries_spec(study), "title": "Second chart"})
    third_id = _created_artifact(study, {**_timeseries_spec(study), "title": "Third chart"})
    assert _async_refresh(study, first_id).status_code == 202
    duplicate = _async_refresh(study, first_id)
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "artifact_materialization_in_flight"

    assert _async_refresh(study, second_id).status_code == 202
    assert _async_refresh(study, third_id).status_code == 202
    claims = [_claim(study.engine), _claim(study.engine)]
    assert all(claim is not None for claim in claims)
    assert _claim(study.engine) is None, "one principal holds only two shared slots"
    with Session(study.engine) as db:
        held = db.query(ArtifactMaterializationAttempt).all()
        assert len(held) == 2 and all(row.released_at is None for row in held)
        assert len({row.admission_id for row in held}) == 2


def test_a_failed_attempt_leaves_the_request_discoverable_with_its_reason(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(study.engine)

    with Session(study.engine) as db:
        state = finalize_attempt(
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
    read = study.client.get(f"/api/artifact-materialization-requests/{request_id}").json()
    assert read["state"] == "failed" and read["failure_code"] == "internal_error"
    assert read["materialization_id"] is None
    with Session(study.engine) as db:
        assert db.get(ArtifactMaterializationAttempt, claim.attempt_id).released_at is not None
    filtered = study.client.get(
        "/api/artifact-materialization-requests", params={"state": "failed"}
    ).json()
    assert [item["id"] for item in filtered["items"]] == [str(request_id)]


def test_a_stale_token_can_neither_heartbeat_nor_publish(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    _async_refresh(study, artifact_id)
    claim = _claim(study.engine)
    from dataclasses import replace

    from app.workers.artifact_control import heartbeat_attempt

    stale = replace(claim, token=uuid4())
    with Session(study.engine) as db:
        assert heartbeat_attempt(db, claim)
        assert not heartbeat_attempt(db, stale)
    outcome = run_attempt(stale, database_url=_database_url(study.engine), stop=Event())
    assert outcome == {"outcome": "failed", "code": "lease_expired", "transient": True}
    with Session(study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1


def test_the_version_a_request_names_is_the_only_one_it_can_publish_to(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    with Session(study.engine) as db:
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


def test_a_claim_and_an_interactive_query_contend_for_one_shared_allowance(study):
    """One principal's two slots cover materialization and interactive reads together."""
    first_id = _created_artifact(study, _timeseries_spec(study))
    second_id = _created_artifact(study, {**_timeseries_spec(study), "title": "Second chart"})
    assert _async_refresh(study, first_id).status_code == 202
    assert _async_refresh(study, second_id).status_code == 202

    query = {
        "kind": "series",
        "series_representation": "acquisition-v1",
        "run_ids": [str(run_id) for run_id in study.run_ids],
    }
    assert study.client.post("/api/scientific-queries", json=query).status_code == 200

    claim = _claim(study.engine)
    assert claim is not None
    with Session(study.engine) as db:
        held = db.get(ArtifactMaterializationAttempt, claim.attempt_id)
        admission = db.get(ScientificPreparationAdmission, held.admission_id)
        assert admission.finished_at is None
        assert admission.principal_id == DEVELOPER_USER_ID
        assert admission.workspace_id == DEVELOPMENT_SANDBOX_ID

    # One slot is held by the claim, so the interactive routes see one left, then none.
    with _held_slot(study):
        refused = study.client.post("/api/scientific-queries", json=query)
        assert refused.status_code == 429, refused.text
        assert refused.json()["detail"]["code"] == "preparation_concurrency_exceeded"
        assert _claim(study.engine) is None

        preview = study.client.post(
            "/api/artifacts/preview", json={"spec": _timeseries_spec(study)}
        )
        assert preview.status_code == 429
        assert preview.json()["detail"]["code"] == "preparation_concurrency_exceeded"

    assert study.client.post("/api/scientific-queries", json=query).status_code == 200


@contextmanager
def _held_slot(study):
    """Hold one shared preparation slot the way any interactive caller would."""
    with Session(study.engine) as db:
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
        with Session(study.engine) as db:
            finish_preparation(db, token)
            db.commit()


def test_finalising_an_attempt_gives_its_shared_slot_back(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    _async_refresh(study, artifact_id)
    claim = _claim(study.engine)
    with Session(study.engine) as db:
        admission_id = db.get(ArtifactMaterializationAttempt, claim.attempt_id).admission_id
        assert db.get(ScientificPreparationAdmission, admission_id).finished_at is None
        # Containment is not yet proven, so the slot must stay charged.
        finalize_attempt(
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
        finalize_attempt(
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


def test_the_watchdog_releases_an_orphaned_attempt_and_ends_its_backend(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    head = _detail(study, artifact_id)["head_materialization"]["id"]
    accepted = _async_refresh(study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    with Session(study.engine) as db:
        claim = claim_next_request(
            db,
            host=HOST,
            supervisor_pid=_dead_pid(),
            supervisor_start_ticks=1,
            lease_seconds=1,
            wall_deadline_seconds=2,
            sql_deadline_seconds=1,
        )
    assert claim is not None

    science = control_engine(_database_url(study.engine), "fermplot-artifact-orphan")
    connection = science.connect()
    try:
        guard = ArtifactAttemptGuard(
            control_engine(_database_url(study.engine), "fermplot-artifact-orphan-control"),
            claim,
            stop=Event(),
            wall_deadline_monotonic=monotonic() + 60,
        )
        guard.register_backend(connection)
        with Session(study.engine) as db:
            attempt = db.get(ArtifactMaterializationAttempt, claim.attempt_id)
            assert attempt.backend_pid is not None
            assert attempt.admission_id is not None
            backend_pid = attempt.backend_pid

        sleep(2.5)
        watchdog = ResponseWatchdog(
            control_engine(_database_url(study.engine), "fermplot-artifact-watchdog"),
            host=HOST,
        )
        assert watchdog.run_once() >= 1
    finally:
        # The watchdog proved this backend absent by terminating it, so closing the
        # client side of that same connection reports the shutdown it caused.
        with suppress(OperationalError):
            connection.close()
        science.dispose()

    with Session(study.engine) as db:
        attempt = db.get(ArtifactMaterializationAttempt, claim.attempt_id)
        assert attempt.finished_at is not None
        assert attempt.terminal_reason in ("deadline_exceeded", "supervisor_lost")
        assert attempt.exit_confirmed_at is not None
        assert attempt.backend_pid is None and attempt.released_at is not None
        assert db.get(ScientificPreparationAdmission, attempt.admission_id).finished_at is not None
        alive = db.execute(
            text("SELECT count(*) FROM pg_stat_activity WHERE pid = :pid"), {"pid": backend_pid}
        ).scalar_one()
        assert alive == 0, "the registered science backend must be proven absent"
    read = study.client.get(f"/api/artifact-materialization-requests/{request_id}").json()
    assert read["state"] == "failed" and read["materialization_id"] is None
    assert _detail(study, artifact_id)["head_materialization"]["id"] == head
    assert _claim(study.engine) is None, "a failed request keeps no queued work"


def test_an_async_definition_hashes_exactly_as_the_inline_one_does(study):
    spec = _timeseries_spec(study)
    inline_id = _created_artifact(study, spec)
    inline = _detail(study, inline_id)["head_version"]

    accepted = study.client.post(
        "/api/artifacts",
        headers={"Idempotency-Key": str(uuid4())},
        json={"spec": spec, "preparation": "async"},
    )
    assert accepted.status_code == 202, accepted.text
    pending = _request(study.engine, UUID(accepted.json()["result"]["id"]))
    with Session(study.engine) as db:
        queued = db.get(ArtifactVersion, pending.target_version_id)
        assert queued.definition_hash == inline["definition_hash"]

    claim = _claim(study.engine)
    outcome = run_attempt(claim, database_url=_database_url(study.engine), stop=Event())
    assert outcome["outcome"] == "published", outcome
    with Session(study.engine) as db:
        published = db.get(ArtifactMaterialization, UUID(outcome["materialization_id"]))
        inline_head = db.get(
            ArtifactMaterialization,
            UUID(_detail(study, inline_id)["head_materialization"]["id"]),
        )
        assert published.dedup_key == inline_head.dedup_key


def test_a_second_request_for_one_version_is_refused_not_a_server_error(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    version_id = UUID(_detail(study, artifact_id)["artifact"]["head_version_id"])
    other_id = _created_artifact(study, {**_timeseries_spec(study), "title": "Other chart"})
    assert _async_refresh(study, other_id).status_code == 202

    contended: list = []

    def contend() -> None:
        try:
            contended.append(_async_refresh(study, artifact_id))
        except Exception as exc:  # noqa: BLE001 - the unfenced insert raised here
            contended.append(exc)

    with Session(study.engine) as blocker:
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
    with Session(study.engine) as db:
        assert (
            db.query(ArtifactMaterializationRequest)
            .filter_by(target_version_id=version_id)
            .count()
            == 1
        )
