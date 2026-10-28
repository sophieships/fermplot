"""PostgreSQL coverage for correction replay across ingestion generations."""

from __future__ import annotations

import hashlib
import inspect
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api.endpoints import upload as upload_endpoint
from app.api.endpoints.curation import remap_data_source_column_metric
from app.api.endpoints.audit import verify_audit_logs
from app.db.database import SessionLocal
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    AcquisitionSourceSegment,
    AuditLog,
    CurationAction,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Run,
    UploadedFile,
)
from app.services.curation_replay import resolve_current_measurement_targets
from app.services.curation_target_identity import measurement_target_identities
from app.schemas.auth import Principal
from app.schemas.curation import DataSourceColumnMetricRemapRequest
from app.services.audit_context import AuditContext
from app.services.correction_service import CorrectionService
from app.services.curation_errors import (
    CurationConflictError, CurationNotFoundError, CurationValidationError,
    RemapMetricError, SynchronousRemapError,
)
from app.services.ingestion_pipeline import CodedIngestionInputError, IngestionPipeline
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, keyed, register_ingest_principal


SOURCE_CSV = "Time (h),Glucose (g/L),OD 600,pH\n0,13.0,0.10,7.0\n2,15.0,0.25,6.8\n"


def _ctx() -> AuditContext:
    return AuditContext(actor_name="curation-reprocess-test", source="test")


def _upload_and_ingest(
    client,
    monkeypatch,
    tmp_path: Path,
    *,
    filename: str = "curation-reprocess.csv",
    content: str = SOURCE_CSV,
) -> dict:
    api_key = f"curation-reprocess-{uuid4()}"
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(api_key.encode()).hexdigest())
    register_ingest_principal(api_key)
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
                io.BytesIO(content.encode()),
                "text/csv",
            )
        },
        headers=keyed({"X-Api-Key": api_key}),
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


def _generation_rows(db: Session, job_id: UUID) -> dict[str, list]:
    """Return the row identities one generation owns, not merely their counts."""
    return {
        "raw": sorted(
            str(row.id)
            for row in db.query(MeasurementRaw).filter(MeasurementRaw.job_id == job_id)
        ),
        "normalized": sorted(
            (str(row.id), str(row.metric_mapping_id))
            for row in db.query(MeasurementNormalized).filter(
                MeasurementNormalized.job_id == job_id
            )
        ),
        "curated": sorted(
            str(row.id)
            for row in db.query(Measurement).filter(Measurement.ingestion_job_id == job_id)
        ),
    }


def _mapping_rows(db: Session, source_id: UUID) -> list[tuple[str, str | None, bool]]:
    """Return the source's metric mappings as comparable tuples."""
    return sorted(
        (
            mapping.column_name,
            str(mapping.measurement_type_id) if mapping.measurement_type_id else None,
            mapping.is_confirmed,
        )
        for mapping in db.query(MetricMapping).filter(
            MetricMapping.data_source_id == source_id
        )
    )


def _enqueue_reprocess(source_id: str | UUID) -> UUID:
    with SessionLocal() as db:
        job = enqueue_reprocess_job(
            db,
            data_source_id=str(source_id),
            actor="curation-reprocess-test",
            workspace_id=INGEST_WORKSPACE_ID,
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
        # A queue attempt returns its in-memory state; read the stored row back.
        db.expire_all()
        stored = db.get(IngestionJob, result.id)
        assert stored is not None
        db.expunge(stored)
        return stored


def _run_failing_reprocess() -> None:
    """Run the queued reprocess and require it to abort as a coded input failure."""
    with SessionLocal() as db:
        with pytest.raises(CodedIngestionInputError):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()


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
        service = CorrectionService(db, workspace_id=INGEST_WORKSPACE_ID)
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
        invalid_action_id = str(invalid_action.id)
        invalid_target_id = invalid_target.id
        origins_before = [
            (row.acquisition_id, row.acquisition_source_segment_id, row.observation_origin)
            for row in (invalid_target, edit_target)
        ]
        db.commit()
        edit_action = service.edit_value(
            edit_target.id,
            ctx=_ctx(),
            reason="Corrected OD transcription",
            value_numeric=0.5,
        )
        action_ids = [invalid_action_id, str(edit_action.id)]
        old_measurement_ids = {invalid_target_id, edit_target.id}
        db.commit()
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
        assert [
            (row.acquisition_id, row.acquisition_source_segment_id, row.observation_origin)
            for row in (replayed_invalid, replayed_edit)
        ] == origins_before
        invalid_reversal = CorrectionService(
            db,
            workspace_id=INGEST_WORKSPACE_ID,
        ).reverse_action(
            action_ids[0],
            ctx=_ctx(),
            reason="Probe diagnosis was revised",
        )
        edit_reversal = CorrectionService(
            db,
            workspace_id=INGEST_WORKSPACE_ID,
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
def test_secondary_correction_identity_never_selects_the_first_independent_probe(
    requires_postgres, client, monkeypatch, tmp_path
):
    payload = _upload_and_ingest(
        client, monkeypatch, tmp_path,
        content="Time (h),OD 600,OD600\n0,1,100\n2,3,200\n",
    )
    with SessionLocal() as db:
        target = _measurement_for_source_cell(
            db, source_id=payload["data_source_id"], column_name="OD 600", row_index=0,
        )
        identity, = measurement_target_identities(db, [target])
        secondary = {"kind": "measurement", "secondary": identity["secondary"]}
        legacy = {
            "kind": "measurement",
            "secondary": {
                key: value for key, value in identity["secondary"].items()
                if key != "acquisition_id"
            },
        }
        assert resolve_current_measurement_targets(
            db, identities=[legacy], workspace_id=INGEST_WORKSPACE_ID,
        ) == []
        for selected in (identity, secondary):
            assert resolve_current_measurement_targets(
                db, identities=[selected], workspace_id=INGEST_WORKSPACE_ID,
            ) == [target]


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
            workspace_id=INGEST_WORKSPACE_ID,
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
@pytest.mark.parametrize(
    ("shape", "replacement_csv", "expected_code"),
    [
        (
            "no metric columns match",
            "Time (h),Zzyzx Flux (zz)\n0,1.0\n2,2.0\n",
            "no_columns_matched_metric_catalog",
        ),
        (
            "header only",
            "Time (h),Glucose (g/L),OD 600,pH\n",
            "no_rows_parsed",
        ),
        (
            "all values non-numeric",
            "Time (h),Glucose (g/L),OD 600,pH\n0,n/a,n/a,n/a\n2,n/a,n/a,n/a\n",
            "no_rows_parsed",
        ),
    ],
)
def test_empty_reprocess_rolls_back_and_leaves_the_prior_generation_intact(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
    shape: str,
    replacement_csv: str,
    expected_code: str,
):
    """A replacement that curates nothing aborts before it can touch the prior data (#706)."""
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    source_id = UUID(payload["data_source_id"])
    initial_job_id = UUID(payload["job_id"])
    run_id = UUID(payload["run_id"])
    file_id = UUID(payload["file_id"])

    with SessionLocal() as db:
        target = _measurement_for_source_cell(
            db,
            source_id=source_id,
            column_name="Glucose (g/L)",
            row_index=0,
        )
        target_id = target.id
        action = CorrectionService(
            db,
            workspace_id=INGEST_WORKSPACE_ID,
        ).mark_invalid(
            [target.id],
            ctx=_ctx(),
            reason="Confirmed glucose probe fault",
        )
        action_id = str(action.id)
        db.commit()
        rows_before = _generation_rows(db, initial_job_id)
        mappings_before = _mapping_rows(db, source_id)
        acquisition_segments_before = db.query(AcquisitionSourceSegment.id).filter(
            AcquisitionSourceSegment.data_source_id == source_id,
        ).order_by(AcquisitionSourceSegment.id).all()
        uploaded_before = db.get(UploadedFile, file_id)
        upload_status_before = uploaded_before.status
        upload_metadata_before = dict(uploaded_before.upload_metadata or {})
        run_before = db.get(Run, run_id)
        run_status_before = run_before.status
        revision_before = run_before.data_revision
        assert len(rows_before["curated"]) == 6
        assert all(mapping_id != "None" for _, mapping_id in rows_before["normalized"])

    stored_path = upload_endpoint.resolve_upload_path(
        f"{payload['data_source_id']}/curation-reprocess.csv"
    )
    stored_path.write_text(replacement_csv)
    replacement_job_id = _enqueue_reprocess(source_id)
    _run_failing_reprocess()

    with SessionLocal() as db:
        replacement = db.get(IngestionJob, replacement_job_id)
        assert db.query(AcquisitionSourceSegment.id).filter(
            AcquisitionSourceSegment.data_source_id == source_id,
        ).order_by(AcquisitionSourceSegment.id).all() == acquisition_segments_before
        assert replacement.status == "dead_letter"
        assert replacement.failure_kind == "permanent"
        assert replacement.error_detail["code"] == expected_code
        assert replacement.error_detail["message"] == replacement.error_message
        if expected_code == "no_columns_matched_metric_catalog":
            assert replacement.error_detail["step"] == "normalize"
            assert replacement.error_detail["rows_parsed"] == 2
            assert replacement.error_detail["unresolved_columns"] == ["Zzyzx Flux (zz)"]
        else:
            assert replacement.error_detail["step"] == "parse"
            assert replacement.error_detail["rows_parsed"] == 0
            assert replacement.error_detail["original_columns"][0] == "Time (h)"

        # The whole attempt rolled back: nothing of it reached the database.
        assert _generation_rows(db, replacement_job_id) == {
            "raw": [],
            "normalized": [],
            "curated": [],
        }
        assert (
            db.query(MeasurementRaw)
            .filter(MeasurementRaw.job_id == replacement_job_id)
            .count()
        ) == 0

        # The prior generation, its mapping lineage and its artifacts are untouched.
        assert db.get(IngestionJob, initial_job_id).status == "completed"
        assert _generation_rows(db, initial_job_id) == rows_before
        assert _mapping_rows(db, source_id) == mappings_before
        uploaded_after = db.get(UploadedFile, file_id)
        assert uploaded_after.status == upload_status_before
        assert dict(uploaded_after.upload_metadata or {}) == upload_metadata_before
        run_after = db.get(Run, run_id)
        assert run_after.status == run_status_before
        assert run_after.data_revision == revision_before

        surviving = _measurement_for_source_cell(
            db,
            source_id=source_id,
            column_name="Glucose (g/L)",
            row_index=0,
        )
        assert surviving.id == target_id
        assert surviving.quality == "bad"
        reversal = CorrectionService(
            db,
            workspace_id=INGEST_WORKSPACE_ID,
        ).reverse_action(
            action_id,
            ctx=_ctx(),
            reason="Probe diagnosis was revised",
        )
        db.commit()
        assert reversal.affected_measurement_ids == [str(target_id)]
        db.refresh(surviving)
        assert surviving.quality == "good"

    # The source is still fully operable: a surviving column can still be remapped,
    # which the lost mapping lineage would have refused.
    stored_path.write_text(SOURCE_CSV)
    with SessionLocal() as db:
        remap_action = CorrectionService(
            db,
            workspace_id=INGEST_WORKSPACE_ID,
        ).remap_data_source_column(
            source_id,
            "pH",
            ctx=_ctx(),
            reason="The fourth column is a temperature probe",
            measurement_type_code="temperature",
        )
        db.commit()
        remap_job_id = UUID(remap_action.after_state["reprocess_job"]["id"])

    with SessionLocal() as db:
        assert db.get(IngestionJob, remap_job_id).status == "completed"
        remapped = _measurement_for_source_cell(
            db,
            source_id=source_id,
            column_name="pH",
            row_index=0,
        )
        assert db.get(MeasurementType, remapped.measurement_type_id).code == "temperature"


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
            workspace_id=INGEST_WORKSPACE_ID,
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
            workspace_id=INGEST_WORKSPACE_ID,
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
            workspace_id=INGEST_WORKSPACE_ID,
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
            workspace_id=INGEST_WORKSPACE_ID,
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
                workspace_id=INGEST_WORKSPACE_ID,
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
        service = CorrectionService(db, workspace_id=INGEST_WORKSPACE_ID)
        invalid = service.mark_invalid(
            [target.id],
            ctx=_ctx(),
            reason="Initial probe diagnosis",
        )
        invalid_id = invalid.id
        invalid_identity = invalid.target_identity
        db.commit()
        suspect = service.mark_suspect(
            [target.id],
            ctx=_ctx(),
            reason="Later review remains cautious",
        )
        suspect_id = suspect.id
        db.commit()
        reversal = service.reverse_action(
            invalid_id,
            ctx=_ctx(),
            reason="Initial diagnosis was incorrect",
        )
        reversal_id = reversal.id
        replayed_action_ids = [str(suspect_id), str(reversal_id)]
        assert target.quality == "good"
        assert reversal.target_identity == invalid_identity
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
                workspace_id=INGEST_WORKSPACE_ID,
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
                        workspace_id=INGEST_WORKSPACE_ID,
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
            with pytest.raises(CurationNotFoundError, match="Measurement selection not found"):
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
            workspace_id=INGEST_WORKSPACE_ID,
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
            workspace_id=INGEST_WORKSPACE_ID,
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


@pytest.mark.integration
@pytest.mark.parametrize("failure_point", ["runtime", "handler_sql", "worker_sql"])
def test_failed_synchronous_remap_cannot_mutate_after_response(
    requires_postgres, client, monkeypatch, tmp_path, principal_factory, failure_point,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    source_id, run_id = UUID(payload["data_source_id"]), UUID(payload["run_id"])
    actor = principal_factory("admin", workspace_id=INGEST_WORKSPACE_ID, display_name="remap")
    request = DataSourceColumnMetricRemapRequest(
        column_name="pH", measurement_type_code="temperature", reason="Probe identity",
    )
    request_key = uuid4()
    with SessionLocal() as db:
        original_revision = db.get(Run, run_id).data_revision
        original_ids = set(row.id for row in db.query(Measurement).filter(Measurement.run_id == run_id))
        mapping = db.query(MetricMapping).filter(
            MetricMapping.data_source_id == source_id, MetricMapping.column_name == "pH",
        ).one()
        original_metric_id = mapping.measurement_type_id
        original_confirmed = mapping.is_confirmed
        mapping_id = mapping.id

    def fail_handler(pipeline, **kwargs):
        if failure_point == "runtime":
            raise RuntimeError("temporary storage fault")
        pipeline._db.execute(text("SELECT 1 / 0"))

    def fail_worker(worker, job, worker_payload, ctx):
        worker._db.get(MetricMapping, mapping_id).is_confirmed = not original_confirmed
        worker._db.flush()
        worker._db.execute(text("SELECT 1 / 0"))

    with monkeypatch.context() as fault:
        if failure_point == "worker_sql":
            fault.setattr(IngestionWorker, "_run_remap_metric", fail_worker)
        else:
            fault.setattr(IngestionPipeline, "reprocess", fail_handler)
        with SessionLocal() as db, pytest.raises((RemapMetricError, SynchronousRemapError)):
            inspect.unwrap(remap_data_source_column_metric)(
                request=SimpleNamespace(), data_source_id=source_id, payload=request,
                actor=actor, db=db, idempotency_key=request_key,
            )

    with SessionLocal() as db:
        jobs = db.query(IngestionJob).filter(IngestionJob.data_source_id == source_id).all()
        failed = [job for job in jobs if job.terminal_failure]
        assert len(failed) == 1
        job_id = failed[0].id
        assert failed[0].status == "dead_letter"
        assert failed[0].error_detail["code"] == "remap_metric_reprocess_failed"
        assert failed[0].lease_owner is None
        with pytest.raises(CurationConflictError):
            IngestionWorker(db).operator_retry(job_id)

    with SessionLocal() as db, pytest.raises((RemapMetricError, SynchronousRemapError)):
        inspect.unwrap(remap_data_source_column_metric)(
            request=SimpleNamespace(), data_source_id=source_id, payload=request,
            actor=actor, db=db, idempotency_key=request_key,
        )

    with SessionLocal() as db:
        polls = iter([False, False, True])
        IngestionWorker(db, heartbeat_session_factory=None).run_until_stopped(
            lambda: next(polls), poll_seconds=0.01,
        )
    with SessionLocal() as db:
        assert db.query(IngestionJob).filter(IngestionJob.data_source_id == source_id).count() == 2
        assert db.get(IngestionJob, job_id).status == "dead_letter"
        assert db.get(Run, run_id).data_revision == original_revision
        mapping = db.get(MetricMapping, mapping_id)
        assert mapping.measurement_type_id == original_metric_id
        assert mapping.is_confirmed is original_confirmed
        assert set(row.id for row in db.query(Measurement).filter(Measurement.run_id == run_id)) == original_ids
        assert db.query(AuditLog).filter(AuditLog.target_id == str(job_id)).count() > 0


@pytest.mark.integration
@pytest.mark.parametrize("operation", ["apply", "reverse"])
def test_failed_remap_reprocess_keeps_internal_exception_text_private(
    requires_postgres, client, monkeypatch, tmp_path, operation,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    api_key = f"remap-leak-{uuid4()}"
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(api_key.encode()).hexdigest())
    register_ingest_principal(api_key)
    headers = {"X-Api-Key": api_key}
    source_id, run_id = payload["data_source_id"], payload["run_id"]
    leaked_path = f"/srv/fermplot/uploads/{source_id}/curation-reprocess.csv"
    remap_path = f"/api/curation/data-sources/{source_id}/columns/remap-metric"
    remap_body = {
        "column_name": "pH", "measurement_type_code": "temperature", "reason": "Probe identity",
    }
    if operation == "reverse":
        applied = client.post(remap_path, json=remap_body, headers=keyed(headers))
        assert applied.status_code == 200, applied.text
        path, body = (
            f"/api/curation/actions/{applied.json()['id']}/reverse",
            {"reason": "Restore the pH mapping"},
        )
    else:
        path, body = remap_path, remap_body

    def fail_reprocess(pipeline, *args, **kwargs):
        raise FileNotFoundError(leaked_path)

    with monkeypatch.context() as fault:
        fault.setattr(IngestionPipeline, "reprocess", fail_reprocess)
        response = client.post(path, json=body, headers=keyed(headers))

    assert response.status_code == 500
    assert response.json()["detail"]["status"] == "failed"
    listed = client.get(f"/api/runs/{run_id}/curation-actions", headers=headers)
    assert listed.status_code == 200, listed.text
    failed = [item for item in listed.json()["actions"] if item["status"] == "failed"]
    assert len(failed) == 1
    with SessionLocal() as db:
        stored = db.get(CurationAction, UUID(failed[0]["id"]))
        job = db.get(IngestionJob, UUID(stored.after_state["reprocess_job"]["id"]))
        assert stored.after_state["error"]["type"] == "FileNotFoundError"
        for exposed in (response.text, listed.text, str(stored.after_state), job.error_message):
            assert leaked_path not in exposed


@pytest.mark.integration
def test_concurrent_remap_requests_replay_one_action_and_revision(
    requires_postgres, client, monkeypatch, tmp_path, principal_factory,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    source_id, run_id = UUID(payload["data_source_id"]), UUID(payload["run_id"])
    actor = principal_factory("admin", workspace_id=INGEST_WORKSPACE_ID, display_name="remap")
    request = DataSourceColumnMetricRemapRequest(
        column_name="pH", measurement_type_code="temperature", reason="Probe identity",
    )
    request_key = uuid4()
    started = Barrier(2)

    def remap():
        with SessionLocal() as db:
            started.wait(timeout=10)
            return inspect.unwrap(remap_data_source_column_metric)(
                request=SimpleNamespace(), data_source_id=source_id, payload=request,
                actor=actor, db=db, idempotency_key=request_key,
            ).model_dump(mode="json")

    with ThreadPoolExecutor(max_workers=2) as executor:
        first, second = [future.result(timeout=20) for future in [executor.submit(remap), executor.submit(remap)]]
    assert first == second
    with SessionLocal() as db:
        revision = db.get(Run, run_id).data_revision
        assert str(revision) == first["run_data_revisions"][0]["data_revision"]
        assert db.query(IngestionJob).filter(IngestionJob.data_source_id == source_id).count() == 2
        assert db.query(CurationAction).filter(CurationAction.action_type == "remap_metric").count() == 1
        repeated = inspect.unwrap(remap_data_source_column_metric)(
            request=SimpleNamespace(), data_source_id=source_id, payload=request,
            actor=actor, db=db, idempotency_key=request_key,
        )
        assert repeated.model_dump(mode="json") == first
        assert db.get(Run, run_id).data_revision == revision
    with SessionLocal() as db, pytest.raises(CurationConflictError, match="another request"):
        inspect.unwrap(remap_data_source_column_metric)(
            request=SimpleNamespace(), data_source_id=source_id,
            payload=request.model_copy(update={"reason": "Different intent"}),
            actor=actor, db=db, idempotency_key=request_key,
        )


@pytest.mark.integration
@pytest.mark.parametrize("content", [
    "Time (h),OD 600\n",
    "Time (h),OD 600\n0,unknown\n",
    "Time (h),OD 600\nnot-a-time,0.1\n",
])
def test_initial_ingestion_without_parsed_rows_is_terminal(
    requires_postgres, client, monkeypatch, tmp_path, content,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path, content=content)
    with SessionLocal() as db:
        job = db.get(IngestionJob, UUID(payload["job_id"]))
        run = db.get(Run, UUID(payload["run_id"]))
        uploaded = db.get(UploadedFile, UUID(payload["file_id"]))
        assert job.status == "dead_letter"
        assert job.terminal_failure is True
        assert job.error_detail["code"] == "no_rows_parsed"
        assert job.error_detail["rows_parsed"] == 0
        assert {"total_rows", "skipped_non_numeric", "skipped_time_parsing"} <= job.error_detail.keys()
        assert run.status == "draft"
        assert uploaded.status == "failed"
        assert uploaded.upload_metadata["ingestion_error_code"] == "no_rows_parsed"
        assert db.query(Measurement).filter(Measurement.run_id == run.id).count() == 0


@pytest.mark.integration
def test_reversal_names_the_identity_value_it_rejects(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(
        client,
        monkeypatch,
        tmp_path,
        filename="rejected-primary-identity.csv",
    )
    with SessionLocal() as db:
        target = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        action = CorrectionService(
            db,
            workspace_id=INGEST_WORKSPACE_ID,
        ).mark_invalid(
            [target.id],
            ctx=_ctx(),
            reason="Confirmed glucose probe fault",
        )
        identity = dict(action.target_identity[0])
        identity["primary"] = dict(identity["primary"], data_source_id="source-7")
        action.target_identity = [identity]
        action_id = action.id
        db.commit()

    with SessionLocal() as db:
        with pytest.raises(CurationValidationError, match="'source-7'"):
            CorrectionService(
                db,
                workspace_id=INGEST_WORKSPACE_ID,
            ).reverse_action(
                action_id,
                ctx=_ctx(),
                reason="Reversing a correction with a corrupt identity",
            )


@pytest.mark.integration
def test_reversal_names_a_malformed_source_id_without_a_source_cell(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(
        client,
        monkeypatch,
        tmp_path,
        filename="rejected-bare-source-identity.csv",
    )
    with SessionLocal() as db:
        target = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        action = CorrectionService(
            db,
            workspace_id=INGEST_WORKSPACE_ID,
        ).mark_invalid(
            [target.id],
            ctx=_ctx(),
            reason="Confirmed glucose probe fault",
        )
        identity = dict(action.target_identity[0])
        identity["primary"] = {"data_source_id": "source-7"}
        action.target_identity = [identity]
        action_id = action.id
        db.commit()

    with SessionLocal() as db:
        with pytest.raises(CurationValidationError, match="'source-7'"):
            CorrectionService(
                db,
                workspace_id=INGEST_WORKSPACE_ID,
            ).reverse_action(
                action_id,
                ctx=_ctx(),
                reason="Reversing a correction with a corrupt source id",
            )


@pytest.mark.integration
def test_reversal_names_the_timestamp_it_rejects(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(
        client,
        monkeypatch,
        tmp_path,
        filename="rejected-secondary-identity.csv",
    )
    with SessionLocal() as db:
        target = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        action = CorrectionService(
            db,
            workspace_id=INGEST_WORKSPACE_ID,
        ).mark_invalid(
            [target.id],
            ctx=_ctx(),
            reason="Confirmed glucose probe fault",
        )
        identity = dict(action.target_identity[0])
        identity.pop("primary", None)
        identity["secondary"] = dict(identity["secondary"], ts_utc="hour 0")
        action.target_identity = [identity]
        action_id = action.id
        db.commit()

    with SessionLocal() as db:
        with pytest.raises(CurationValidationError, match="'hour 0'"):
            CorrectionService(
                db,
                workspace_id=INGEST_WORKSPACE_ID,
            ).reverse_action(
                action_id,
                ctx=_ctx(),
                reason="Reversing a correction with a corrupt identity",
            )


@pytest.mark.integration
def test_replay_orphans_a_rejected_identity_and_records_the_value(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(
        client,
        monkeypatch,
        tmp_path,
        filename="replay-rejected-identity.csv",
    )
    with SessionLocal() as db:
        target = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        action = CorrectionService(
            db,
            workspace_id=INGEST_WORKSPACE_ID,
        ).mark_invalid(
            [target.id],
            ctx=_ctx(),
            reason="Confirmed glucose probe fault",
        )
        identity = dict(action.target_identity[0])
        identity["primary"] = dict(identity["primary"], row_index=999)
        identity["secondary"] = dict(identity["secondary"], ts_utc="hour 0")
        action.target_identity = [identity]
        action_id = str(action.id)
        db.commit()

    replacement_job_id = _enqueue_reprocess(payload["data_source_id"])
    completed = _run_reprocess()
    assert completed.id == replacement_job_id
    assert completed.status == "completed"

    with SessionLocal() as db:
        job = db.get(IngestionJob, replacement_job_id)
        assert job.step_details["curation_replay"]["orphaned_action_ids"] == [action_id]
        orphan = (
            db.query(AuditLog)
            .filter(
                AuditLog.after_json["event"].astext == "curation_orphaned",
                AuditLog.target_id == action_id,
            )
            .one()
        )
        assert "'hour 0'" in orphan.after_json["rejected_identity"]
