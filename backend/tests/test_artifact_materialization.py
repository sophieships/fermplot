"""Durable asynchronous materialization: claims, reauthorization and publication fences."""

from threading import Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    Artifact,
    ArtifactMaterialization,
    ArtifactMaterializationAttempt,
    ArtifactMaterializationRequest,
    ArtifactVersion,
)
from app.services.run_data_revisions import bump_run_data_revisions
from app.workers.artifact_child import run_attempt
from app.workers.artifact_control import claim_next_request
from app.workers.process_identity import HostIdentity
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


def test_a_revoked_membership_publishes_nothing(study, monkeypatch):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(study.engine)
    assert claim is not None

    from app.workers import artifact_control

    def revoked(db, principal, minimum_role):
        raise RuntimeError("membership revoked")

    monkeypatch.setattr(artifact_control, "assert_live_workspace_authority", revoked)
    outcome = run_attempt(claim, database_url=_database_url(study.engine), stop=Event())
    assert outcome == {
        "outcome": "failed",
        "code": "authorization_revoked",
        "transient": False,
    }
    assert _request(study.engine, request_id).materialization_id is None
    with Session(study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1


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
    assert {claim.token for claim in claims} == {claims[0].token, claims[1].token}
    assert _claim(study.engine) is None, "the workspace holds only two preparation slots"
    with Session(study.engine) as db:
        held = db.query(ArtifactMaterializationAttempt).all()
        assert len(held) == 2 and all(row.released_at is None for row in held)


def test_a_failed_attempt_leaves_the_request_discoverable_with_its_reason(study):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(study.engine)

    from app.workers.artifact_control import finalize_attempt

    with Session(study.engine) as db:
        state = finalize_attempt(
            db, claim, code="internal_error", exit_confirmed=True, backend_confirmed=True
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
