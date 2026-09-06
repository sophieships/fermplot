"""Real Linux containment of artifact materialization; run by `make ci-response-containment`.

The supervisor drives its child through the production handshake, its own address-space
cap, its pidfd and the token fence. A skipped native run is not containment evidence.
This lane was written without Docker, so these cases have not been executed; the
orchestrator owns the Linux run.
"""

import os
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import ArtifactMaterialization, ArtifactMaterializationAttempt
from app.workers.artifact_control import PUBLISHED, claim_next_request
from app.workers.artifact_supervisor import ArtifactSupervisor
from app.workers.process_identity import HostIdentity, require_linux_pidfd
from app.workers.response_control import control_engine
from tests.test_artifact_materialization import _async_refresh, _database_url
from tests.test_artifacts_api import (  # noqa: F401
    _created_artifact,
    _detail,
    _timeseries_spec,
    study,
)

pytestmark = [pytest.mark.integration, pytest.mark.containment]
HOST = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026531836, service_instance_id=uuid4())


@pytest.fixture
def supervisor(study, monkeypatch):
    require_linux_pidfd()
    monkeypatch.setenv("DATABASE_URL", _database_url(study.engine))
    engine = control_engine(_database_url(study.engine), "fermplot-artifact-test")
    try:
        yield ArtifactSupervisor(engine, host=HOST, heartbeat_seconds=1.0)
    finally:
        engine.dispose()


def test_the_supervisor_publishes_through_a_contained_identified_child(study, supervisor):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    accepted = _async_refresh(study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])

    assert supervisor.run_once() is True
    with Session(study.engine) as db:
        attempt = db.query(ArtifactMaterializationAttempt).one()
        assert attempt.child_pid and attempt.child_start_ticks is not None
        assert attempt.terminal_reason == PUBLISHED
        assert attempt.exit_confirmed_at is not None and attempt.released_at is not None
    read = study.client.get(f"/api/artifact-materialization-requests/{request_id}").json()
    assert read["state"] == "succeeded"
    assert _detail(study, artifact_id)["head_materialization"]["id"] == read[
        "materialization_id"
    ]


def test_a_child_that_never_receives_go_publishes_nothing(study, supervisor, monkeypatch):
    artifact_id = _created_artifact(study, _timeseries_spec(study))
    head = _detail(study, artifact_id)["head_materialization"]["id"]
    _async_refresh(study, artifact_id)
    with Session(study.engine) as db:
        claim = claim_next_request(
            db, host=HOST, supervisor_pid=os.getpid(), supervisor_start_ticks=1
        )
    monkeypatch.setattr(
        "app.workers.artifact_supervisor.record_child_identity", lambda *a, **k: False
    )
    supervisor.run_attempt(claim)
    assert _detail(study, artifact_id)["head_materialization"]["id"] == head
    with Session(study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1
        assert db.query(ArtifactMaterializationAttempt).one().released_at is not None
