"""PostgreSQL race coverage for operator retry against an active sibling (#660)."""

from __future__ import annotations

import inspect
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.endpoints import ingestion as ingestion_endpoint
from app.models.domain import DataSource, IngestionJob, Run, UploadedFile, Workspace
from app.schemas.auth import Principal, WorkspaceAccess
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job
from tests.postgres_session_barrier import PostgresSessionBarrier, SessionStep

pytestmark = pytest.mark.integration

_RETRY = inspect.unwrap(ingestion_endpoint.retry_ingestion_job)
_REPROCESS = inspect.unwrap(ingestion_endpoint.reprocess_data_source)


def _technician(workspace_id: UUID) -> Principal:
    workspace = WorkspaceAccess(
        id=workspace_id,
        slug=f"retry-race-{workspace_id.hex}",
        name="Retry race tests",
        role="technician",
    )
    return Principal(
        id=uuid4(),
        display_name="Retry race technician",
        principal_type="user",
        roles=["technician"],
        workspaces=[workspace],
        active_workspace=workspace,
    )


def _terminal_job(source_id: UUID, *, code: str) -> IngestionJob:
    """Build a dead-lettered generation an operator is allowed to retry."""
    return IngestionJob(
        id=uuid4(),
        data_source_id=source_id,
        status="dead_letter",
        current_step="intake",
        step_details={"worker": {"kind": "reprocess"}},
        failure_kind="permanent",
        terminal_failure=True,
        error_message="Source file not found",
        error_detail={"code": code, "step": "intake", "message": "Source file not found"},
        completed_at=datetime.now(timezone.utc),
    )


def _seed_source_with_two_terminal_jobs(engine) -> tuple[UUID, UUID, list[UUID]]:
    """Create one source whose two generations both ended in a retryable failure."""
    workspace_id = uuid4()
    run_id = uuid4()
    source_id = uuid4()
    uploaded_file_id = uuid4()
    jobs = [_terminal_job(source_id, code="source_file_missing") for _ in range(2)]
    job_ids = [job.id for job in jobs]
    with Session(engine) as db:
        db.add(
            Workspace(
                id=workspace_id,
                slug=f"retry-race-{workspace_id.hex}",
                name="Retry race tests",
            )
        )
        db.flush()
        db.add(
            Run(
                id=run_id,
                workspace_id=workspace_id,
                name="Retry race run",
                status="completed",
                timezone="UTC",
            )
        )
        db.add(
            UploadedFile(
                id=uploaded_file_id,
                workspace_id=workspace_id,
                filename="retry-race.csv",
                file_path="/nonexistent/retry-race.csv",
                file_size=0,
                status="failed",
            )
        )
        db.flush()
        db.add(
            DataSource(
                id=source_id,
                workspace_id=workspace_id,
                run_id=run_id,
                uploaded_file_id=uploaded_file_id,
                source_type="csv_upload",
                source_kind="timeseries",
                source_name="retry-race.csv",
                checksum=f"race-{uuid4()}",
            )
        )
        db.flush()
        db.add_all(jobs)
        db.commit()
    return workspace_id, source_id, job_ids


def _active_job_ids(engine, source_id: UUID) -> list[UUID]:
    with Session(engine) as db:
        return [
            job.id
            for job in db.query(IngestionJob)
            .filter(
                IngestionJob.data_source_id == source_id,
                IngestionJob.status.in_(("pending", "running")),
            )
            .all()
        ]


def _race_sibling_into(
    monkeypatch: pytest.MonkeyPatch,
    barrier: PostgresSessionBarrier,
    *,
    label: str,
    sibling,
) -> None:
    """Commit the sibling's claim inside the first active-job read of the racer.

    The precondition cannot be the guard: the sibling takes the source's only
    active slot after that read and before the racer commits (#660).
    """
    original = ingestion_endpoint._active_ingestion_job
    calls = {"count": 0}

    def read_then_let_the_sibling_commit(db, data_source_id, **kwargs):
        result = original(db, data_source_id, **kwargs)
        calls["count"] += 1
        if calls["count"] == 1:
            barrier.step("sibling", label, sibling)
        return result

    monkeypatch.setattr(
        ingestion_endpoint,
        "_active_ingestion_job",
        read_then_let_the_sibling_commit,
    )


def test_two_concurrent_retries_leave_one_active_job_and_a_named_conflict(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    try:
        workspace_id, source_id, [loser_id, winner_id] = _seed_source_with_two_terminal_jobs(
            engine
        )
        principal = _technician(workspace_id)
        with PostgresSessionBarrier(
            engine,
            session_names=("racer", "sibling"),
            steps=(SessionStep("sibling", "retry-the-other-generation"),),
        ) as barrier:

            def retry_winner(sibling: Session):
                return _RETRY(
                    request=SimpleNamespace(),
                    job_id=str(winner_id),
                    principal=principal,
                    db=sibling,
                )

            _race_sibling_into(
                monkeypatch,
                barrier,
                label="retry-the-other-generation",
                sibling=retry_winner,
            )

            with pytest.raises(HTTPException) as conflict:
                _RETRY(
                    request=SimpleNamespace(),
                    job_id=str(loser_id),
                    principal=principal,
                    db=barrier.session("racer"),
                )

        assert conflict.value.status_code == 409
        assert conflict.value.detail["code"] == "ingestion_already_active"
        assert conflict.value.detail["job_id"] == str(winner_id)
        assert _active_job_ids(engine, source_id) == [winner_id]
    finally:
        engine.dispose()


def test_a_retry_racing_a_requeue_conflicts_instead_of_failing(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    try:
        workspace_id, source_id, [retried_id, _spare_id] = _seed_source_with_two_terminal_jobs(
            engine
        )
        principal = _technician(workspace_id)
        with PostgresSessionBarrier(
            engine,
            session_names=("racer", "sibling"),
            steps=(SessionStep("sibling", "retry-during-the-requeue"),),
        ) as barrier:

            def retry_during_requeue(sibling: Session):
                return _RETRY(
                    request=SimpleNamespace(),
                    job_id=str(retried_id),
                    principal=principal,
                    db=sibling,
                )

            _race_sibling_into(
                monkeypatch,
                barrier,
                label="retry-during-the-requeue",
                sibling=retry_during_requeue,
            )

            with pytest.raises(HTTPException) as conflict:
                _REPROCESS(
                    request=SimpleNamespace(),
                    data_source_id=str(source_id),
                    actor=principal,
                    db=barrier.session("racer"),
                )

        assert conflict.value.status_code == 409
        assert conflict.value.detail["code"] == "ingestion_already_active"
        assert conflict.value.detail["job_id"] == str(retried_id)
        assert _active_job_ids(engine, source_id) == [retried_id]
    finally:
        engine.dispose()


def test_a_requeue_racing_a_retry_conflicts_instead_of_failing(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    try:
        workspace_id, source_id, [retried_id, _spare_id] = _seed_source_with_two_terminal_jobs(
            engine
        )
        principal = _technician(workspace_id)
        requeued: dict[str, UUID] = {}
        with PostgresSessionBarrier(
            engine,
            session_names=("racer", "sibling"),
            steps=(SessionStep("sibling", "requeue-during-the-retry"),),
        ) as barrier:

            def requeue_during_retry(sibling: Session):
                job = enqueue_reprocess_job(
                    sibling,
                    data_source_id=str(source_id),
                    actor="sibling-operator",
                    workspace_id=workspace_id,
                )
                sibling.commit()
                requeued["id"] = job.id
                return job.id

            _race_sibling_into(
                monkeypatch,
                barrier,
                label="requeue-during-the-retry",
                sibling=requeue_during_retry,
            )

            with pytest.raises(HTTPException) as conflict:
                _RETRY(
                    request=SimpleNamespace(),
                    job_id=str(retried_id),
                    principal=principal,
                    db=barrier.session("racer"),
                )

        assert conflict.value.status_code == 409
        assert conflict.value.detail["code"] == "ingestion_already_active"
        assert conflict.value.detail["job_id"] == str(requeued["id"])
        assert _active_job_ids(engine, source_id) == [requeued["id"]]
    finally:
        engine.dispose()


def test_an_unrelated_integrity_error_is_not_reported_as_an_active_sibling(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    try:
        workspace_id, _source_id, [job_id, _spare_id] = _seed_source_with_two_terminal_jobs(
            engine
        )
        principal = _technician(workspace_id)

        def raise_unrelated(self, retried_job_id):
            raise IntegrityError(
                "INSERT INTO ingestion_jobs ...",
                {},
                Exception("violates foreign key constraint"),
            )

        monkeypatch.setattr(IngestionWorker, "operator_retry", raise_unrelated)
        with Session(engine) as db:
            with pytest.raises(IntegrityError):
                _RETRY(
                    request=SimpleNamespace(),
                    job_id=str(job_id),
                    principal=principal,
                    db=db,
                )
    finally:
        engine.dispose()
