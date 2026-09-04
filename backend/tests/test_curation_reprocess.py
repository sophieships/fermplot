"""PostgreSQL coverage for correction replay across ingestion generations."""

from __future__ import annotations

import hashlib
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api.endpoints import upload as upload_endpoint
from app.api.endpoints.audit import verify_audit_logs
from app.db.database import SessionLocal
from app.db.seeds.runner import seed_metrics
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import (
    AuditLog,
    CurationAction,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
)
from app.schemas.auth import Principal
from app.services.audit_context import AuditContext
from app.services.correction_service import CorrectionService
from app.services.curation_errors import CurationNotFoundError
from app.services.ingestion_pipeline import IngestionPipeline
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job


def _ctx() -> AuditContext:
    return AuditContext(actor_name="curation-reprocess-test", source="test")


def _upload_and_ingest(
    client,
    monkeypatch,
    tmp_path: Path,
    *,
    filename: str = "curation-reprocess.csv",
) -> dict:
    api_key = f"curation-reprocess-{uuid4()}"
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(api_key.encode()).hexdigest())
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)
    with SessionLocal() as db:
        seed_metrics(db)

    response = client.post(
        "/api/upload",
        data={"timezone": "UTC"},
        files={
            "file": (
                filename,
                io.BytesIO(b"Time (h),Glucose (g/L),OD 600,pH\n0,13.0,0.10,7.0\n2,15.0,0.25,6.8\n"),
                "text/csv",
            )
        },
        headers={"X-Api-Key": api_key},
    )
    assert response.status_code == 202, response.text
    payload = response.json()
    with SessionLocal() as db:
        result = IngestionWorker(
            db,
            heartbeat_session_factory=None,
        ).run_once()
        assert isinstance(result, IngestionJob)
    return payload


def _measurement_for_source_cell(
    db: Session,
    *,
    source_id: str | UUID,
    column_name: str,
    row_index: int,
) -> Measurement:
    return (
        db.query(Measurement)
        .join(
            MeasurementNormalized,
            Measurement.normalized_measurement_id == MeasurementNormalized.id,
        )
        .join(
            MeasurementRaw,
            MeasurementNormalized.raw_measurement_id == MeasurementRaw.id,
        )
        .filter(
            MeasurementRaw.data_source_id == source_id,
            MeasurementRaw.column_name == column_name,
            MeasurementRaw.row_index == row_index,
        )
        .one()
    )


def _enqueue_reprocess(source_id: str | UUID) -> UUID:
    with SessionLocal() as db:
        job = enqueue_reprocess_job(
            db,
            data_source_id=str(source_id),
            actor="curation-reprocess-test",
            workspace_id=LEGACY_QUARANTINE_ID,
        )
        job_id = job.id
        db.commit()
    return job_id


def _run_reprocess(
    *,
    pipeline_cls: type[IngestionPipeline] = IngestionPipeline,
) -> IngestionJob:
    with SessionLocal() as db:
        result = IngestionWorker(
            db,
            pipeline_cls=pipeline_cls,
            heartbeat_session_factory=None,
        ).run_once()
        assert isinstance(result, IngestionJob)
        db.refresh(result)
        db.expunge(result)
        return result


def _audit_request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/audit-logs/verify",
            "headers": [],
            "query_string": b"",
            "client": ("127.0.0.1", 1),
            "server": ("testserver", 80),
            "scheme": "http",
        }
    )


@pytest.mark.integration
def test_reprocess_replays_then_reverses_current_rows_and_keeps_audit_chain_valid(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    with SessionLocal() as db:
        service = CorrectionService(db, workspace_id=LEGACY_QUARANTINE_ID)
        invalid_target = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        edit_target = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="OD 600",
            row_index=1,
        )
        invalid_action = service.mark_invalid(
            [invalid_target.id],
            ctx=_ctx(),
            reason="Confirmed glucose probe fault",
        )
        edit_action = service.edit_value(
            edit_target.id,
            ctx=_ctx(),
            reason="Corrected OD transcription",
            value_numeric=0.5,
        )
        action_ids = [str(invalid_action.id), str(edit_action.id)]
        old_measurement_ids = {invalid_target.id, edit_target.id}
        remap_action = service.remap_data_source_column(
            payload["data_source_id"],
            "pH",
            ctx=_ctx(),
            reason="The third column is a temperature probe",
            measurement_type_code="temperature",
        )
        replacement_job_id = UUID(remap_action.after_state["reprocess_job"]["id"])
        assert remap_action.after_state["reprocess_job"]["curation_replay"] == {
            "replayed_action_ids": action_ids,
            "orphaned_action_ids": [],
        }
        db.commit()

    with SessionLocal() as db:
        replayed_invalid = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        replayed_edit = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="OD 600",
            row_index=1,
        )
        remapped_third_column = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="pH",
            row_index=0,
        )
        job = db.get(IngestionJob, replacement_job_id)
        replay_events = (
            db.query(AuditLog)
            .filter(
                AuditLog.after_json["event"].astext == "curation_replayed",
                AuditLog.target_id.in_(action_ids),
            )
            .all()
        )
        assert replayed_invalid.quality == "bad"
        assert replayed_edit.value_numeric == 0.5
        invalid_reversal = CorrectionService(
            db,
            workspace_id=LEGACY_QUARANTINE_ID,
        ).reverse_action(
            action_ids[0],
            ctx=_ctx(),
            reason="Probe diagnosis was revised",
        )
        edit_reversal = CorrectionService(
            db,
            workspace_id=LEGACY_QUARANTINE_ID,
        ).reverse_action(
            action_ids[1],
            ctx=_ctx(),
            reason="Restore the uploaded OD value",
        )
        db.commit()
        db.refresh(replayed_invalid)
        db.refresh(replayed_edit)
        verification = verify_audit_logs(
            request=_audit_request(),
            from_id=None,
            limit=10000,
            actor=Principal(
                id=uuid4(),
                display_name="audit-verifier",
                principal_type="service",
                roles=["admin"],
            ),
            db=db,
        )

        assert replayed_invalid.id not in old_measurement_ids
        assert replayed_edit.id not in old_measurement_ids
        assert invalid_reversal.affected_measurement_ids == [str(replayed_invalid.id)]
        assert edit_reversal.affected_measurement_ids == [str(replayed_edit.id)]
        assert replayed_invalid.quality == "good"
        assert replayed_edit.value_numeric == 0.25
        assert db.get(MeasurementType, remapped_third_column.measurement_type_id).code == (
            "temperature"
        )
        assert job.step_details["curation_replay"] == {
            "replayed_action_ids": action_ids,
            "orphaned_action_ids": [],
        }
        assert {event.target_id for event in replay_events} == set(action_ids)
        assert verification.valid is True


@pytest.mark.integration
def test_removed_target_column_completes_with_orphan_warning_and_audit(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    with SessionLocal() as db:
        target = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        action = CorrectionService(
            db,
            workspace_id=LEGACY_QUARANTINE_ID,
        ).mark_invalid(
            [target.id],
            ctx=_ctx(),
            reason="Confirmed glucose probe fault",
        )
        action_id = str(action.id)
        db.commit()

    stored_path = upload_endpoint.resolve_upload_path(
        f"{payload['data_source_id']}/curation-reprocess.csv"
    )
    stored_path.write_text("Time (h),OD 600,pH\n0,0.10,7.0\n2,0.25,6.8\n")
    replacement_job_id = _enqueue_reprocess(payload["data_source_id"])
    completed = _run_reprocess()
    assert completed.id == replacement_job_id
    assert completed.status == "completed"

    with SessionLocal() as db:
        job = db.get(IngestionJob, replacement_job_id)
        result = job.step_details["result"]
        orphan_events = (
            db.query(AuditLog)
            .filter(
                AuditLog.after_json["event"].astext == "curation_orphaned",
                AuditLog.target_id == action_id,
            )
            .all()
        )
        assert job.step_details["curation_replay"] == {
            "replayed_action_ids": [],
            "orphaned_action_ids": [action_id],
        }
        assert result["warnings"] == [f"curation_orphaned: {action_id}"]
        assert len(orphan_events) == 1


@pytest.mark.integration
def test_replay_twice_after_partial_flush_is_idempotent(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    with SessionLocal() as db:
        target = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="OD 600",
            row_index=1,
        )
        action = CorrectionService(
            db,
            workspace_id=LEGACY_QUARANTINE_ID,
        ).edit_value(
            target.id,
            ctx=_ctx(),
            reason="Corrected OD transcription",
            value_numeric=0.5,
        )
        action_id = str(action.id)
        db.commit()

    class DoubleReplayPipeline(IngestionPipeline):
        states: list[list[tuple[str, str, float | None]]] = []

        def _replay_curation_actions(self, job, data_source, actions, ctx):
            for _ in range(2):
                super()._replay_curation_actions(job, data_source, actions, ctx)
                self._db.flush()
                rows = (
                    self._db.query(Measurement)
                    .filter(Measurement.ingestion_job_id == job.id)
                    .order_by(Measurement.id)
                    .all()
                )
                self.states.append([(str(row.id), row.quality, row.value_numeric) for row in rows])

    _enqueue_reprocess(payload["data_source_id"])
    completed = _run_reprocess(pipeline_cls=DoubleReplayPipeline)
    assert completed.status == "completed"

    with SessionLocal() as db:
        replay_events = (
            db.query(AuditLog)
            .filter(
                AuditLog.after_json["event"].astext == "curation_replayed",
                AuditLog.target_id == action_id,
            )
            .all()
        )
        assert DoubleReplayPipeline.states[0] == DoubleReplayPipeline.states[1]
        assert len(replay_events) == 1


@pytest.mark.integration
def test_multi_source_action_replays_only_one_source_and_reverses_both(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    source_a = _upload_and_ingest(
        client,
        monkeypatch,
        tmp_path,
        filename="source-a.csv",
    )
    source_b = _upload_and_ingest(
        client,
        monkeypatch,
        tmp_path,
        filename="source-b.csv",
    )
    with SessionLocal() as db:
        target_a = _measurement_for_source_cell(
            db,
            source_id=source_a["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        collision_a = _measurement_for_source_cell(
            db,
            source_id=source_a["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=1,
        )
        target_b = _measurement_for_source_cell(
            db,
            source_id=source_b["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=1,
        )
        target_b_id = target_b.id
        action = CorrectionService(
            db,
            workspace_id=LEGACY_QUARANTINE_ID,
        ).mark_invalid(
            [target_a.id, target_b.id],
            ctx=_ctx(),
            reason="Two source probes failed",
        )
        action_id = action.id
        assert collision_a.quality == "good"
        db.commit()

    _enqueue_reprocess(source_a["data_source_id"])
    completed = _run_reprocess()
    assert completed.status == "completed"

    with SessionLocal() as db:
        replayed_a = _measurement_for_source_cell(
            db,
            source_id=source_a["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        untouched_a = _measurement_for_source_cell(
            db,
            source_id=source_a["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=1,
        )
        target_b = db.get(Measurement, target_b_id)
        assert replayed_a.quality == "bad"
        assert untouched_a.quality == "good"
        assert target_b is not None and target_b.quality == "bad"

        reversal = CorrectionService(
            db,
            workspace_id=LEGACY_QUARANTINE_ID,
        ).reverse_action(
            action_id,
            ctx=_ctx(),
            reason="Both diagnoses were revised",
        )
        db.commit()
        db.refresh(replayed_a)
        db.refresh(target_b)

        assert reversal.affected_measurement_ids == [
            str(replayed_a.id),
            str(target_b.id),
        ]
        assert replayed_a.quality == "good"
        assert target_b.quality == "good"


@pytest.mark.integration
def test_reverse_action_does_not_fallback_across_primary_source(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    source_a = _upload_and_ingest(
        client,
        monkeypatch,
        tmp_path,
        filename="missing-source-a.csv",
    )
    source_b = _upload_and_ingest(
        client,
        monkeypatch,
        tmp_path,
        filename="fallback-source-b.csv",
    )
    with SessionLocal() as db:
        missing_target = _measurement_for_source_cell(
            db,
            source_id=source_a["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        unrelated_b = _measurement_for_source_cell(
            db,
            source_id=source_b["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        unrelated_b_id = unrelated_b.id
        action = CorrectionService(
            db,
            workspace_id=LEGACY_QUARANTINE_ID,
        ).mark_invalid(
            [missing_target.id],
            ctx=_ctx(),
            reason="Source A probe failed",
        )
        action_id = action.id
        db.delete(missing_target)
        db.commit()

    with SessionLocal() as db:
        with pytest.raises(CurationNotFoundError, match="stable correction targets"):
            CorrectionService(
                db,
                workspace_id=LEGACY_QUARANTINE_ID,
            ).reverse_action(
                action_id,
                ctx=_ctx(),
                reason="Missing source A point cannot target source B",
            )
        unrelated_b = db.get(Measurement, unrelated_b_id)
        assert unrelated_b is not None and unrelated_b.quality == "good"


@pytest.mark.integration
def test_reprocess_replays_reversal_in_ledger_order(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    with SessionLocal() as db:
        target = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        service = CorrectionService(db, workspace_id=LEGACY_QUARANTINE_ID)
        invalid = service.mark_invalid(
            [target.id],
            ctx=_ctx(),
            reason="Initial probe diagnosis",
        )
        suspect = service.mark_suspect(
            [target.id],
            ctx=_ctx(),
            reason="Later review remains cautious",
        )
        reversal = service.reverse_action(
            invalid.id,
            ctx=_ctx(),
            reason="Initial diagnosis was incorrect",
        )
        replayed_action_ids = [str(suspect.id), str(reversal.id)]
        assert target.quality == "good"
        assert reversal.target_identity == invalid.target_identity
        db.commit()

    replacement_job_id = _enqueue_reprocess(payload["data_source_id"])
    completed = _run_reprocess()
    assert completed.id == replacement_job_id

    with SessionLocal() as db:
        replayed = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        job = db.get(IngestionJob, replacement_job_id)
        assert replayed.quality == "good"
        assert job.step_details["curation_replay"] == {
            "replayed_action_ids": replayed_action_ids,
            "orphaned_action_ids": [],
        }


@pytest.mark.integration
def test_correction_committed_before_replay_lock_is_replayed(
    guarded_database,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    replacement_job_id = _enqueue_reprocess(payload["data_source_id"])
    monkeypatch.setattr(
        "app.services.correction_service.log_event",
        lambda *args, **kwargs: True,
    )
    monkeypatch.setattr(
        "app.services.ingestion_pipeline.load_replay_actions",
        lambda db, *, data_source: (
            db.query(CurationAction)
            .filter(
                CurationAction.workspace_id == data_source.workspace_id,
                CurationAction.status == "applied",
            )
            .order_by(CurationAction.created_at, CurationAction.id)
            .all()
        ),
    )
    lock_requested = Event()
    lock_acquired = Event()

    class LockObservedPipeline(IngestionPipeline):
        def _lock_data_source_for_curation_replay(self, data_source_id):
            lock_requested.set()
            super()._lock_data_source_for_curation_replay(data_source_id)
            lock_acquired.set()

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as correction_db:
            target = _measurement_for_source_cell(
                correction_db,
                source_id=payload["data_source_id"],
                column_name="Glucose (g/L)",
                row_index=0,
            )
            action = CorrectionService(
                correction_db,
                workspace_id=LEGACY_QUARANTINE_ID,
            ).mark_invalid(
                [target.id],
                ctx=_ctx(),
                reason="Correction wins the source lock",
            )
            action_id = str(action.id)

            def run_worker() -> tuple[UUID, str]:
                with Session(engine) as worker_db:
                    result = IngestionWorker(
                        worker_db,
                        pipeline_cls=LockObservedPipeline,
                        lease_seconds=300,
                    ).run_once()
                    assert isinstance(result, IngestionJob)
                    return result.id, result.status

            with ThreadPoolExecutor(max_workers=1) as executor:
                worker = executor.submit(run_worker)
                assert lock_requested.wait(timeout=20)
                assert lock_acquired.wait(timeout=0.25) is False
                correction_db.commit()
                assert worker.result(timeout=30) == (replacement_job_id, "completed")

        with Session(engine) as verification_db:
            replayed = _measurement_for_source_cell(
                verification_db,
                source_id=payload["data_source_id"],
                column_name="Glucose (g/L)",
                row_index=0,
            )
            job = verification_db.get(IngestionJob, replacement_job_id)
            assert replayed.quality == "bad"
            assert job.step_details["curation_replay"] == {
                "replayed_action_ids": [action_id],
                "orphaned_action_ids": [],
            }
    finally:
        engine.dispose()


@pytest.mark.integration
def test_correction_waiting_behind_reprocess_is_refused_as_stale(
    guarded_database,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    with SessionLocal() as db:
        target = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        stale_measurement_id = target.id
    replacement_job_id = _enqueue_reprocess(payload["data_source_id"])
    replay_complete = Event()
    release_commit = Event()
    correction_started = Event()
    correction_finished = Event()

    class CommitHeldPipeline(IngestionPipeline):
        def _replay_curation_actions(self, job, data_source, actions, ctx):
            super()._replay_curation_actions(job, data_source, actions, ctx)
            replay_complete.set()
            if not release_commit.wait(timeout=20):
                raise RuntimeError("timed out waiting to release the reprocess commit")

    engine = create_engine(guarded_database.database_url)
    try:
        def run_worker() -> tuple[UUID, str]:
            with Session(engine) as worker_db:
                result = IngestionWorker(
                    worker_db,
                    pipeline_cls=CommitHeldPipeline,
                    lease_seconds=300,
                ).run_once()
                assert isinstance(result, IngestionJob)
                return result.id, result.status

        def apply_stale_correction() -> None:
            with Session(engine) as correction_db:
                correction_started.set()
                try:
                    CorrectionService(
                        correction_db,
                        workspace_id=LEGACY_QUARANTINE_ID,
                    ).mark_invalid(
                        [stale_measurement_id],
                        ctx=_ctx(),
                        reason="Stale correction must be refused",
                    )
                    correction_db.commit()
                finally:
                    correction_finished.set()

        with ThreadPoolExecutor(max_workers=2) as executor:
            worker = executor.submit(run_worker)
            assert replay_complete.wait(timeout=20)
            correction = executor.submit(apply_stale_correction)
            assert correction_started.wait(timeout=5)
            assert correction_finished.wait(timeout=0.25) is False
            release_commit.set()
            assert worker.result(timeout=30) == (replacement_job_id, "completed")
            with pytest.raises(CurationNotFoundError, match=str(stale_measurement_id)):
                correction.result(timeout=30)

        with Session(engine) as verification_db:
            current = _measurement_for_source_cell(
                verification_db,
                source_id=payload["data_source_id"],
                column_name="Glucose (g/L)",
                row_index=0,
            )
            assert current.id != stale_measurement_id
            assert current.quality == "good"
    finally:
        release_commit.set()
        engine.dispose()


@pytest.mark.integration
def test_reverse_remap_marks_original_reversed_before_reprocess(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    with SessionLocal() as db:
        remap = CorrectionService(
            db,
            workspace_id=LEGACY_QUARANTINE_ID,
        ).remap_data_source_column(
            payload["data_source_id"],
            "pH",
            ctx=_ctx(),
            reason="The column is a temperature probe",
            measurement_type_code="temperature",
        )
        remap_id = remap.id
        db.commit()

    with SessionLocal() as db:
        reversal = CorrectionService(
            db,
            workspace_id=LEGACY_QUARANTINE_ID,
        ).reverse_action(
            remap_id,
            ctx=_ctx(),
            reason="Restore the original pH mapping",
        )
        reverse_job_id = UUID(reversal.after_state["reprocess_job"]["id"])
        assert reversal.after_state["reprocess_job"]["curation_replay"] == {
            "replayed_action_ids": [],
            "orphaned_action_ids": [],
        }
        db.commit()

    with SessionLocal() as db:
        original = db.get(CurationAction, remap_id)
        restored = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="pH",
            row_index=0,
        )
        replay_events = (
            db.query(AuditLog)
            .filter(
                AuditLog.target_id == str(remap_id),
                AuditLog.after_json["event"].astext == "curation_replayed",
            )
            .all()
        )
        job = db.get(IngestionJob, reverse_job_id)
        assert original.status == "reversed"
        assert db.get(MeasurementType, restored.measurement_type_id).code == "ph"
        assert job.step_details["curation_replay"] == {
            "replayed_action_ids": [],
            "orphaned_action_ids": [],
        }
        assert replay_events == []
