"""Real Linux containment of artifact materialization; run by `make ci-response-containment`.

The supervisor drives its child through the production handshake, its own address-space
cap, its pidfd and the token fence. A skipped native run is not containment evidence.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Thread
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.domain import (
    ArtifactMaterialization,
    ArtifactMaterializationAttempt,
    ArtifactMaterializationRequest,
)
from app.workers.artifact_control import (
    BACKEND_APPLICATION_PREFIX,
    PUBLISHED,
    claim_next_request,
)
from app.workers.artifact_supervisor import ARTIFACT_CONSUMER
from app.workers.process_identity import HostIdentity, require_linux_pidfd
from app.workers.response_control import control_engine
from app.workers.response_supervisor import ResponseSupervisor
from tests.containment_fixtures import _wait
from tests.artifact_fixtures import (
    _async_refresh,
    _database_url,
)
from tests.artifact_fixtures import (
    _created_artifact,
    _detail,
    _timeseries_spec,
    series_study as series_study,
)

pytestmark = [pytest.mark.integration, pytest.mark.containment]
HOST = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026531836, service_instance_id=uuid4())


@pytest.fixture
def supervisor(series_study, monkeypatch):
    require_linux_pidfd()
    monkeypatch.setenv("DATABASE_URL", _database_url(series_study.engine))
    engine = control_engine(_database_url(series_study.engine), "fermplot-artifact-test")
    try:
        yield ResponseSupervisor(
            engine, host=HOST, consumer=ARTIFACT_CONSUMER, heartbeat_seconds=1.0
        )
    finally:
        engine.dispose()


def test_the_supervisor_publishes_through_a_contained_identified_child(series_study, supervisor):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])

    assert supervisor.run_once() is True
    with Session(series_study.engine) as db:
        attempt = db.query(ArtifactMaterializationAttempt).one()
        assert attempt.child_pid and attempt.child_start_ticks is not None
        assert attempt.terminal_reason == PUBLISHED
        assert attempt.exit_confirmed_at is not None and attempt.released_at is not None
    read = series_study.client.get(f"/api/artifact-materialization-requests/{request_id}").json()
    assert read["state"] == "succeeded"
    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == read[
        "materialization_id"
    ]


def test_a_child_that_never_receives_go_publishes_nothing(series_study, supervisor, monkeypatch):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    head = _detail(series_study, artifact_id)["head_materialization"]["id"]
    _async_refresh(series_study, artifact_id)
    with Session(series_study.engine) as db:
        claim = claim_next_request(
            db, host=HOST, supervisor_pid=os.getpid(), supervisor_start_ticks=1
        )
    monkeypatch.setattr(
        supervisor, "_consumer",
        replace(ARTIFACT_CONSUMER, record_child_identity=lambda *a, **k: False),
    )
    supervisor.run_attempt(claim)
    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == head
    with Session(series_study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1
        assert db.query(ArtifactMaterializationAttempt).one().released_at is not None


def _registered_backends(db: Session, application_name: str) -> list[tuple[int, object]]:
    db.execute(text("SELECT pg_stat_clear_snapshot()"))
    return [
        (row[0], row[1])
        for row in db.execute(
            text(
                "SELECT pid, backend_start FROM pg_stat_activity"
                " WHERE application_name = :name"
            ),
            {"name": application_name},
        ).all()
    ]


def test_the_child_registers_its_science_backend_and_leaves_none_behind(series_study, supervisor):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    head = _detail(series_study, artifact_id)["head_materialization"]["id"]
    _async_refresh(series_study, artifact_id)
    with Session(series_study.engine) as db:
        claim = claim_next_request(
            db, host=HOST, supervisor_pid=os.getpid(), supervisor_start_ticks=1
        )
    application_name = f"{BACKEND_APPLICATION_PREFIX}:{claim.attempt_id}"

    observed: list[tuple[int, object]] = []
    with Session(series_study.engine) as blocker:
        # The preparation reads measurements, so it registers its backend and then waits
        # here, which is what makes the registration observable rather than momentary.
        blocker.execute(text("LOCK TABLE measurements IN ACCESS EXCLUSIVE MODE"))
        attempt = Thread(target=supervisor.run_attempt, args=(claim,))
        attempt.start()
        deadline = monotonic() + 30
        while monotonic() < deadline and not observed:
            observed.extend(_registered_backends(blocker, application_name))
            sleep(0.005)
        attempt.join(60)
        assert not attempt.is_alive()
        assert observed, "the child never registered its science backend"
        with Session(series_study.engine) as db:
            recorded = db.query(ArtifactMaterializationAttempt).one()
            assert recorded.terminal_reason != PUBLISHED
            assert recorded.backend_pid is None and recorded.backend_start is None
            assert recorded.backend_application_name is None
            assert recorded.released_at is not None
        assert _registered_backends(blocker, application_name) == []
        blocker.rollback()

    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == head
    with Session(series_study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1
        assert db.query(ArtifactMaterializationRequest).one().materialization_id is None


@pytest.mark.parametrize("stage,mode", [
    (stage, mode) for stage in ["startup", "final"]
    for mode in ["partial", "steady", "oversize", "exit"]
] + [("final", "valid")])
def test_incomplete_artifact_frames_preserve_control_and_release_proofs(
    series_study, supervisor, monkeypatch, tmp_path, stage, mode
):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    head = _detail(series_study, artifact_id)["head_materialization"]["id"]
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    marker = tmp_path / "framing-ready"
    monkeypatch.setenv("FRAMING_STAGE", stage)
    monkeypatch.setenv("FRAMING_MODE", mode)
    monkeypatch.setenv("FRAMING_MARKER", str(marker))
    supervisor._child_module = "tests.framing_child"
    supervisor._heartbeat_seconds = 0.2
    with Session(series_study.engine) as db:
        claim = claim_next_request(
            db, host=HOST, supervisor_pid=os.getpid(), supervisor_start_ticks=1,
            wall_deadline_seconds=3, sql_deadline_seconds=1,
        )

    def attempt():
        with Session(series_study.engine) as db:
            return db.get(ArtifactMaterializationAttempt, claim.attempt_id)

    with ThreadPoolExecutor(max_workers=1) as executor:
        running = executor.submit(supervisor.run_attempt, claim)
        _wait(marker.exists, timeout=5)
        if mode == "steady":
            held = attempt()
            assert held.released_at is None and held.exit_confirmed_at is None
            initial = held.heartbeat_at
            _wait(lambda: attempt().heartbeat_at > initial, timeout=2)
            cancelled = series_study.client.post(
                f"/api/artifact-materialization-requests/{request_id}/cancel",
                headers={"Idempotency-Key": str(uuid4())},
            )
            assert cancelled.status_code == 200, cancelled.text
        running.result(timeout=10)
    final = attempt()
    expected = {
        "partial": "deadline_exceeded",
        "steady": "cancelled",
        "valid": "preparation_refused",
        "oversize": "child_start_failed" if stage == "startup" else "internal_error",
        "exit": "child_start_failed" if stage == "startup" else "internal_error",
    }[mode]
    assert final.terminal_reason == expected
    assert final.exit_confirmed_at is not None and final.released_at is not None
    assert final.backend_pid is None
    assert (final.child_pid is not None) == (stage == "final")
    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == head
    with Session(series_study.engine) as db:
        assert db.query(ArtifactMaterialization).count() == 1
        request = db.get(ArtifactMaterializationRequest, request_id)
        assert request.materialization_id is None
        if mode == "steady":
            assert final.cancel_requested_at is not None
            assert request.state == "cancelled" and request.cancel_requested_at is not None
