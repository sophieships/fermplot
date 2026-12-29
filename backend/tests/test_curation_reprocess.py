"""PostgreSQL coverage for correction replay across ingestion generations."""

from __future__ import annotations

import hashlib
import io
import struct
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from typing import ClassVar
from uuid import UUID

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    AcquisitionSourceSegment,
    AuditLog,
    CurationAction,
    DataSource,
    IngestionJob,
    Job,
    MeasurementChannel,
    MeasurementPointOverride,
    MeasurementType,
    MetricMapping,
    Run,
    UploadedFile,
)
from app.services import curation_replay, upload_storage
from app.services.audit_context import AuditContext
from app.services.correction_service import CorrectionService
from app.services.curation.points import CurationPoint, read_points
from app.services.curation.remap_handler import RemapTarget
from app.services.curation_errors import (
    CurationNotFoundError,
    CurationValidationError,
)
from app.services.curation_replay import load_replay_actions, replay_curation_actions
from app.services.curation_target_identity import SourceCell, cell_target_identities
from app.services.ingestion_pipeline import CodedIngestionInputError, IngestionPipeline
from app.services.initiating_authority import host_operator
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, ingest_session, keyed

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
    auth = ingest_session()
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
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
        headers=keyed({"Authorization": auth}),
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


def _point(source_id: str | UUID, column_name: str, row_index: int) -> dict:
    """Return the address the curation API takes for one source cell."""
    return {"data_source_id": str(source_id), "column_name": column_name, "row_index": row_index}


def _measurement_for_source_cell(
    db: Session,
    *,
    source_id: str | UUID,
    column_name: str,
    row_index: int,
) -> CurationPoint:
    cell = SourceCell(UUID(str(source_id)), column_name, row_index)
    return read_points(db, INGEST_WORKSPACE_ID, [cell])[cell]


def _mark_first_glucose_invalid(db: Session, source_id: str | UUID) -> CurationAction:
    target = _measurement_for_source_cell(
        db,
        source_id=source_id,
        column_name="Glucose (g/L)",
        row_index=0,
    )
    return CorrectionService(
        db,
        workspace_id=INGEST_WORKSPACE_ID,
    ).mark_invalid(
        [target.cell],
        ctx=_ctx(),
        reason="Confirmed glucose probe fault",
    )


def _generation_rows(db: Session, job_id: UUID) -> list[tuple[str, str]]:
    """Return the channels one generation owns, not merely their count."""
    return sorted(
        (str(channel.id), channel.column_name)
        for channel in db.query(MeasurementChannel).filter(
            MeasurementChannel.ingestion_job_id == job_id
        )
    )


def _mapping_rows(db: Session, source_id: UUID) -> list[tuple[str, str | None, bool]]:
    """Return the source's metric mappings as comparable tuples."""
    return sorted(
        (
            mapping.column_name,
            str(mapping.measurement_type_id) if mapping.measurement_type_id else None,
            mapping.is_confirmed,
        )
        for mapping in db.query(MetricMapping).filter(MetricMapping.data_source_id == source_id)
    )


def _enqueue_reprocess(source_id: str | UUID) -> UUID:
    with SessionLocal() as db:
        job = enqueue_reprocess_job(
            db,
            host_operator("tester", INGEST_WORKSPACE_ID),
            data_source_id=str(source_id),
            actor="curation-reprocess-test",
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


def _stored_path(source_id: str | UUID, filename: str = "curation-reprocess.csv") -> Path:
    return upload_storage.resolve_upload_path(f"{source_id}/{filename}")


def _replace_stored_source(
    source_id: str | UUID, content: str, filename: str = "curation-reprocess.csv"
) -> None:
    """Store ``content`` as the source's file and record its checksum, as a new upload would."""
    _stored_path(source_id, filename).write_text(content)
    with SessionLocal() as db:
        source = db.get_one(DataSource, UUID(str(source_id)))
        source.checksum = hashlib.sha256(content.encode()).hexdigest()
        db.commit()


def _run_failing_reprocess() -> None:
    """Run the queued reprocess and require it to abort as a coded input failure."""
    with SessionLocal() as db:
        with pytest.raises(CodedIngestionInputError):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()


def _run_queued(job_id: UUID) -> CurationAction:
    """Run the queued remap job once and return the curation action it recorded."""
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    with SessionLocal() as db:
        job = db.get_one(IngestionJob, job_id)
        assert job.status == "completed", job.error_detail
        return db.get(CurationAction, UUID(job.step_details["worker"]["curation_action_id"]))


def _remap_column(source_id: str | UUID, reason: str) -> CurationAction:
    """Queue the remap of the source's pH column to temperature and run it."""
    with SessionLocal() as db:
        service = CorrectionService(db, workspace_id=INGEST_WORKSPACE_ID)
        job = service.queue_remap(
            service.load_column_mapping(source_id, "pH"),
            ctx=_ctx(),
            reason=reason,
            target=RemapTarget(measurement_type_code="temperature"),
            queued_by=host_operator("curator", INGEST_WORKSPACE_ID),
        )
        db.commit()
        job_id = job.id
    return _run_queued(job_id)


@pytest.mark.integration
def test_reprocess_replays_then_reverses_current_rows(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)

    def raw_readings(db, job_id):
        targets = {"Glucose (g/L)": 0, "OD 600": 1}
        channels = db.scalars(
            select(MeasurementChannel)
            .where(
                MeasurementChannel.ingestion_job_id == job_id,
                MeasurementChannel.column_name.in_(list(targets)),
            )
            .order_by(MeasurementChannel.column_name)
        ).all()
        readings = []
        for ch in channels:
            pos = list(ch.row_index).index(targets[ch.column_name])
            readings.append((ch.column_name, struct.pack("!d", ch.value[pos])))
        return readings

    original_job = UUID(payload["job_id"])
    expected_raw = [
        ("Glucose (g/L)", bytes.fromhex("402a000000000000")),
        ("OD 600", bytes.fromhex("3fd0000000000000")),
    ]
    with SessionLocal() as db:
        assert raw_readings(db, original_job) == expected_raw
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
            [invalid_target.cell],
            ctx=_ctx(),
            reason="Confirmed glucose probe fault",
        )
        invalid_action_id = str(invalid_action.id)
        db.commit()
        edit_action = service.edit_value(
            edit_target.cell,
            ctx=_ctx(),
            reason="Corrected OD transcription",
            value_numeric=0.5,
            measurement_type_id=edit_target.measurement_type_id,
            unit=edit_target.unit,
        )
        action_ids = [invalid_action_id, str(edit_action.id)]
        db.commit()
        assert raw_readings(db, original_job) == expected_raw
        remap_action = _remap_column(
            payload["data_source_id"], "The third column is a temperature probe"
        )
        replacement_job_id = UUID(remap_action.after_state["reprocess_job"]["id"])
        assert remap_action.after_state["reprocess_job"]["curation_replay"] == {
            "replayed_action_ids": action_ids,
            "orphaned_action_ids": [],
        }
        db.commit()

    with SessionLocal() as db:
        assert raw_readings(db, replacement_job_id) == expected_raw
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
        job = db.get_one(IngestionJob, replacement_job_id)
        replay_events = (
            db.query(AuditLog)
            .filter(
                AuditLog.after_json["event"].astext == "curation_replayed",
                AuditLog.target_id.in_(action_ids),
            )
            .all()
        )
        assert replayed_invalid.quality == "bad"
        assert replayed_edit.value == 0.5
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
        restored_invalid = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        restored_edit = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="OD 600",
            row_index=1,
        )

        assert invalid_reversal.target_identity == cell_target_identities([replayed_invalid.cell])
        assert edit_reversal.target_identity == cell_target_identities([replayed_edit.cell])
        assert restored_invalid.quality == "good"
        assert restored_edit.value == 0.25
        assert db.get_one(MeasurementType, remapped_third_column.measurement_type_id).code == (
            "temperature"
        )
        assert job.step_details["curation_replay"] == {
            "replayed_action_ids": action_ids,
            "orphaned_action_ids": [],
        }
        assert {event.target_id for event in replay_events} == set(action_ids)


@pytest.mark.integration
def test_reprocess_refuses_a_stored_file_that_is_not_the_uploaded_file(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    source_id = UUID(payload["data_source_id"])
    initial_job_id = UUID(payload["job_id"])
    run_id = UUID(payload["run_id"])
    with SessionLocal() as db:
        rows_before = _generation_rows(db, initial_job_id)
        revision_before = db.get_one(Run, run_id).data_revision
        assert len(rows_before) == 3

    changed = SOURCE_CSV.replace("13.0", "31.0")
    _stored_path(source_id).write_text(changed)
    replacement_job_id = _enqueue_reprocess(source_id)
    _run_failing_reprocess()

    with SessionLocal() as db:
        replacement = db.get_one(IngestionJob, replacement_job_id)
        assert replacement.status == "dead_letter"
        assert replacement.failure_kind == "permanent"
        assert replacement.error_detail["step"] == "parse"
        assert replacement.error_detail["code"] == "source_checksum_mismatch"
        assert replacement.error_detail["data_source_id"] == str(source_id)
        assert (
            replacement.error_detail["expected_checksum"]
            == hashlib.sha256(SOURCE_CSV.encode()).hexdigest()
        )
        assert (
            replacement.error_detail["actual_checksum"]
            == hashlib.sha256(changed.encode()).hexdigest()
        )
        assert _generation_rows(db, replacement_job_id) == []
        assert db.get_one(IngestionJob, initial_job_id).status == "completed"
        assert _generation_rows(db, initial_job_id) == rows_before
        assert db.get_one(Run, run_id).data_revision == revision_before


@pytest.mark.integration
def test_reprocess_reads_a_stored_file_that_is_the_uploaded_file(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    source_id = UUID(payload["data_source_id"])
    with SessionLocal() as db:
        assert db.get_one(IngestionJob, UUID(payload["job_id"])).status == "completed"

    replacement_job_id = _enqueue_reprocess(source_id)
    completed = _run_reprocess()

    assert completed.id == replacement_job_id
    assert completed.status == "completed"
    with SessionLocal() as db:
        assert len(_generation_rows(db, replacement_job_id)) == 3


@pytest.mark.integration
def test_removed_target_column_completes_with_orphan_warning_and_audit(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    with SessionLocal() as db:
        action = _mark_first_glucose_invalid(db, payload["data_source_id"])
        action_id = str(action.id)
        db.commit()

    _replace_stored_source(
        payload["data_source_id"], "Time (h),OD 600,pH\n0,0.10,7.0\n2,0.25,6.8\n"
    )
    replacement_job_id = _enqueue_reprocess(payload["data_source_id"])
    completed = _run_reprocess()
    assert completed.id == replacement_job_id
    assert completed.status == "completed"

    with SessionLocal() as db:
        job = db.get_one(IngestionJob, replacement_job_id)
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
        action = CorrectionService(
            db,
            workspace_id=INGEST_WORKSPACE_ID,
        ).mark_invalid(
            [target.cell],
            ctx=_ctx(),
            reason="Confirmed glucose probe fault",
        )
        action_id = str(action.id)
        db.commit()
        rows_before = _generation_rows(db, initial_job_id)
        mappings_before = _mapping_rows(db, source_id)
        acquisition_segments_before = (
            db.query(AcquisitionSourceSegment.id)
            .filter(
                AcquisitionSourceSegment.data_source_id == source_id,
            )
            .order_by(AcquisitionSourceSegment.id)
            .all()
        )
        uploaded_before = db.get_one(UploadedFile, file_id)
        upload_status_before = uploaded_before.status
        upload_metadata_before = dict(uploaded_before.upload_metadata or {})
        run_before = db.get_one(Run, run_id)
        run_status_before = run_before.status
        revision_before = run_before.data_revision
        assert len(rows_before) == 3

    _replace_stored_source(payload["data_source_id"], replacement_csv)
    replacement_job_id = _enqueue_reprocess(source_id)
    _run_failing_reprocess()

    with SessionLocal() as db:
        replacement = db.get_one(IngestionJob, replacement_job_id)
        assert (
            db.query(AcquisitionSourceSegment.id)
            .filter(
                AcquisitionSourceSegment.data_source_id == source_id,
            )
            .order_by(AcquisitionSourceSegment.id)
            .all()
            == acquisition_segments_before
        )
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
        assert _generation_rows(db, replacement_job_id) == []

        # The prior generation, its mapping lineage and its artifacts are untouched.
        assert db.get_one(IngestionJob, initial_job_id).status == "completed"
        assert _generation_rows(db, initial_job_id) == rows_before
        assert _mapping_rows(db, source_id) == mappings_before
        uploaded_after = db.get_one(UploadedFile, file_id)
        assert uploaded_after.status == upload_status_before
        assert dict(uploaded_after.upload_metadata or {}) == upload_metadata_before
        run_after = db.get_one(Run, run_id)
        assert run_after.status == run_status_before
        assert run_after.data_revision == revision_before

        surviving = _measurement_for_source_cell(
            db,
            source_id=source_id,
            column_name="Glucose (g/L)",
            row_index=0,
        )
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
        assert reversal.target_identity == cell_target_identities([surviving.cell])
        assert (
            _measurement_for_source_cell(
                db,
                source_id=source_id,
                column_name="Glucose (g/L)",
                row_index=0,
            ).quality
            == "good"
        )

    # The source is still fully operable: a surviving column can still be remapped,
    # which the lost mapping lineage would have refused.
    _replace_stored_source(payload["data_source_id"], SOURCE_CSV)
    remap_action = _remap_column(source_id, "The fourth column is a temperature probe")
    remap_job_id = UUID(remap_action.after_state["reprocess_job"]["id"])

    with SessionLocal() as db:
        assert db.get_one(IngestionJob, remap_job_id).status == "completed"
        remapped = _measurement_for_source_cell(
            db,
            source_id=source_id,
            column_name="pH",
            row_index=0,
        )
        assert db.get_one(MeasurementType, remapped.measurement_type_id).code == "temperature"


@pytest.mark.integration
def test_replay_keeps_each_distinct_audit_event_once_per_attempt(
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
            target.cell,
            ctx=_ctx(),
            reason="Corrected OD transcription",
            value_numeric=0.5,
            measurement_type_id=target.measurement_type_id,
            unit=target.unit,
        )
        action_id = str(action.id)
        db.commit()

    class RepeatedReplayPipeline(IngestionPipeline):
        states: ClassVar[list[list[tuple[str, int, str | None, float | None]]]] = []

        def _replay_curation_actions(self, job, data_source, actions, ctx):
            with monkeypatch.context() as missing_generation:
                missing_generation.setattr(curation_replay, "_generation_columns", lambda *_: {})
                super()._replay_curation_actions(job, data_source, actions, ctx)
            for _ in range(2):
                super()._replay_curation_actions(job, data_source, actions, ctx)
                self._db.flush()
                rows = (
                    self._db.query(MeasurementPointOverride)
                    .filter(MeasurementPointOverride.data_source_id == data_source.id)
                    .order_by(
                        MeasurementPointOverride.column_name,
                        MeasurementPointOverride.row_index,
                    )
                    .all()
                )
                self.states.append(
                    [(row.column_name, row.row_index, row.quality, row.value) for row in rows]
                )

    _enqueue_reprocess(payload["data_source_id"])
    completed = _run_reprocess(pipeline_cls=RepeatedReplayPipeline)
    assert completed.status == "completed"

    with SessionLocal() as db:
        replay_events = (
            db.query(AuditLog)
            .filter(
                AuditLog.after_json["ingestion_job_id"].astext == str(completed.id),
                AuditLog.target_id == action_id,
            )
            .all()
        )
        assert RepeatedReplayPipeline.states == [[("OD 600", 1, None, 0.5)]] * 2
        assert sorted(entry.after_json["event"] for entry in replay_events) == [
            "curation_orphaned",
            "curation_replayed",
        ]


@pytest.mark.integration
@pytest.mark.parametrize("strict", ["true", "false"], ids=["strict", "non-strict"])
def test_a_replay_whose_audit_fails_raises_the_database_error(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
    request,
    strict,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    with SessionLocal() as db:
        _mark_first_glucose_invalid(db, payload["data_source_id"])
        db.commit()
    request.getfixturevalue("rejecting_audit")
    if strict == "false":
        monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUDIT_STRICT", strict)

    with SessionLocal() as db:
        source = db.get_one(DataSource, UUID(payload["data_source_id"]))
        job = db.query(IngestionJob).filter(IngestionJob.data_source_id == source.id).one()
        with pytest.raises(DBAPIError, match="forced audit failure"):
            replay_curation_actions(
                db,
                job=job,
                data_source=source,
                actions=load_replay_actions(db, data_source=source),
                ctx=_ctx(),
            )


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
        action = CorrectionService(
            db,
            workspace_id=INGEST_WORKSPACE_ID,
        ).mark_invalid(
            [target_a.cell, target_b.cell],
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
        assert replayed_a.quality == "bad"
        assert untouched_a.quality == "good"
        assert (
            _measurement_for_source_cell(
                db,
                source_id=source_b["data_source_id"],
                column_name="Glucose (g/L)",
                row_index=1,
            ).quality
            == "bad"
        )

        reversal = CorrectionService(
            db,
            workspace_id=INGEST_WORKSPACE_ID,
        ).reverse_action(
            action_id,
            ctx=_ctx(),
            reason="Both diagnoses were revised",
        )
        db.commit()

        assert reversal.target_identity == cell_target_identities([replayed_a.cell, target_b.cell])
        assert [
            _measurement_for_source_cell(
                db,
                source_id=source["data_source_id"],
                column_name="Glucose (g/L)",
                row_index=row_index,
            ).quality
            for source, row_index in ((source_a, 0), (source_b, 1))
        ] == ["good", "good"]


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
        action = CorrectionService(
            db,
            workspace_id=INGEST_WORKSPACE_ID,
        ).mark_invalid(
            [missing_target.cell],
            ctx=_ctx(),
            reason="Source A probe failed",
        )
        action_id = action.id
        db.query(MeasurementChannel).filter(
            MeasurementChannel.data_source_id == missing_target.cell.data_source_id,
            MeasurementChannel.column_name == "Glucose (g/L)",
        ).delete()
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
        assert (
            _measurement_for_source_cell(
                db,
                source_id=source_b["data_source_id"],
                column_name="Glucose (g/L)",
                row_index=0,
            ).quality
            == "good"
        )


@pytest.mark.integration
def test_reprocess_keeps_the_applied_mark_after_reversing_an_earlier_mark(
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
            [target.cell],
            ctx=_ctx(),
            reason="Initial probe diagnosis",
        )
        invalid_id = invalid.id
        invalid_identity = invalid.target_identity
        db.commit()
        suspect = service.mark_suspect(
            [target.cell],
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
        job = db.get_one(IngestionJob, replacement_job_id)
        assert replayed.quality == "suspect"
        assert job.step_details["curation_replay"] == {
            "replayed_action_ids": replayed_action_ids,
            "orphaned_action_ids": [],
        }


@pytest.mark.integration
def test_reversing_a_mark_after_a_later_edit_keeps_the_edit_through_a_reprocess(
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
        invalid = service.mark_invalid([target.cell], ctx=_ctx(), reason="Probe fault")
        db.commit()
        service.edit_value(
            target.cell,
            ctx=_ctx(),
            reason="Corrected transcription",
            value_numeric=14.5,
            measurement_type_id=target.measurement_type_id,
            unit=target.unit,
        )
        db.commit()
        service.reverse_action(invalid.id, ctx=_ctx(), reason="No probe fault")
        db.commit()
        before = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        assert (before.quality, before.value) == ("good", 14.5)

    _enqueue_reprocess(payload["data_source_id"])
    _run_reprocess()

    with SessionLocal() as db:
        replayed = _measurement_for_source_cell(
            db,
            source_id=payload["data_source_id"],
            column_name="Glucose (g/L)",
            row_index=0,
        )
        assert (replayed.quality, replayed.value) == ("good", 14.5)


@pytest.mark.integration
def test_correction_committed_before_replay_lock_is_replayed(
    guarded_database,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    replacement_job_id = _enqueue_reprocess(payload["data_source_id"])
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
                [target.cell],
                ctx=_ctx(),
                reason="Correction wins the source lock",
            )
            action_id = str(action.id)

            def run_worker() -> tuple[UUID, str]:
                with Session(engine) as worker_db:
                    result = IngestionWorker(
                        worker_db,
                        pipeline_cls=LockObservedPipeline,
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
            job = verification_db.get_one(IngestionJob, replacement_job_id)
            assert replayed.quality == "bad"
            assert job.step_details["curation_replay"] == {
                "replayed_action_ids": [action_id],
                "orphaned_action_ids": [],
            }
    finally:
        engine.dispose()


@pytest.mark.integration
def test_correction_waiting_behind_reprocess_applies_to_the_new_generation(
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
        waiting_cell = target.cell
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
                ).run_once()
                assert isinstance(result, IngestionJob)
                return result.id, result.status

        def apply_waiting_correction() -> None:
            with Session(engine) as correction_db:
                correction_started.set()
                try:
                    CorrectionService(
                        correction_db,
                        workspace_id=INGEST_WORKSPACE_ID,
                    ).mark_invalid(
                        [waiting_cell],
                        ctx=_ctx(),
                        reason="Correction waits for the reprocess",
                    )
                    correction_db.commit()
                finally:
                    correction_finished.set()

        with ThreadPoolExecutor(max_workers=2) as executor:
            worker = executor.submit(run_worker)
            assert replay_complete.wait(timeout=20)
            correction = executor.submit(apply_waiting_correction)
            assert correction_started.wait(timeout=5)
            assert correction_finished.wait(timeout=0.25) is False
            release_commit.set()
            assert worker.result(timeout=30) == (replacement_job_id, "completed")
            correction.result(timeout=30)

        with Session(engine) as verification_db:
            current = _measurement_for_source_cell(
                verification_db,
                source_id=payload["data_source_id"],
                column_name="Glucose (g/L)",
                row_index=0,
            )
            assert current.quality == "bad"
            assert (
                verification_db.query(MeasurementPointOverride)
                .filter(MeasurementPointOverride.data_source_id == waiting_cell.data_source_id)
                .count()
                == 1
            )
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
    remap_id = _remap_column(payload["data_source_id"], "The column is a temperature probe").id

    with SessionLocal() as db:
        queued = CorrectionService(
            db,
            workspace_id=INGEST_WORKSPACE_ID,
        ).reverse_action(
            remap_id,
            ctx=_ctx(),
            reason="Restore the original pH mapping",
            queued_by=host_operator("curator", INGEST_WORKSPACE_ID),
        )
        db.commit()
        queued_id = queued.id
    reversal = _run_queued(queued_id)
    reverse_job_id = UUID(reversal.after_state["reprocess_job"]["id"])
    assert reversal.after_state["reprocess_job"]["curation_replay"] == {
        "replayed_action_ids": [],
        "orphaned_action_ids": [],
    }

    with SessionLocal() as db:
        original = db.get_one(CurationAction, remap_id)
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
        job = db.get_one(IngestionJob, reverse_job_id)
        assert original.status == "reversed"
        assert db.get_one(MeasurementType, restored.measurement_type_id).code == "ph"
        assert job.step_details["curation_replay"] == {
            "replayed_action_ids": [],
            "orphaned_action_ids": [],
        }
        assert replay_events == []


@pytest.mark.integration
@pytest.mark.parametrize(
    "content",
    [
        "Time (h),OD 600\n",
        "Time (h),OD 600\n0,n/a\n",
    ],
)
def test_initial_ingestion_without_parsed_rows_is_terminal(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path,
    content,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path, content=content)
    with SessionLocal() as db:
        job = db.get_one(IngestionJob, UUID(payload["job_id"]))
        run = db.get_one(Run, UUID(payload["run_id"]))
        uploaded = db.get_one(UploadedFile, UUID(payload["file_id"]))
        assert job.status == "dead_letter"
        assert db.get_one(Job, job.id).state == "failed"
        assert job.error_detail["code"] == "no_rows_parsed"
        assert job.error_detail["rows_parsed"] == 0
        assert {"total_rows", "original_columns"} <= job.error_detail.keys()
        assert run.status == "draft"
        assert uploaded.status == "failed"
        assert uploaded.upload_metadata["ingestion_error_code"] == "no_rows_parsed"
        assert db.query(MeasurementChannel).filter(MeasurementChannel.run_id == run.id).count() == 0


@pytest.mark.core
@pytest.mark.integration
def test_an_upload_with_no_known_column_names_each_unmatched_column(
    requires_postgres, client, monkeypatch, tmp_path
):
    content = "Time (h),Zzyzx Flux (zz),Qwxyl\n0,1.0,5\n2,2.0,6\n"

    payload = _upload_and_ingest(client, monkeypatch, tmp_path, content=content)

    with SessionLocal() as db:
        job = db.get_one(IngestionJob, UUID(payload["job_id"]))
        uploaded = db.get_one(UploadedFile, UUID(payload["file_id"]))
        assert job.error_detail and uploaded.upload_metadata
        assert (job.status, job.error_detail["code"]) == (
            "dead_letter",
            "no_columns_matched_metric_catalog",
        )
        assert job.error_message == (
            "No CSV columns matched the metric catalog; 0 of 4 rows normalized."
            " Unmatched columns: Qwxyl, Zzyzx Flux (zz)"
        )
        assert uploaded.status == "failed"
        assert uploaded.upload_metadata["ingestion_error"] == job.error_message
        assert uploaded.upload_metadata["ingestion_error_code"] == job.error_detail["code"]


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
        action = _mark_first_glucose_invalid(db, payload["data_source_id"])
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
        action = _mark_first_glucose_invalid(db, payload["data_source_id"])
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
        action = _mark_first_glucose_invalid(db, payload["data_source_id"])
        identity = dict(action.target_identity[0])
        identity["primary"] = dict(identity["primary"], row_index="row 7")
        action.target_identity = [identity]
        action_id = str(action.id)
        db.commit()

    replacement_job_id = _enqueue_reprocess(payload["data_source_id"])
    completed = _run_reprocess()
    assert completed.id == replacement_job_id
    assert completed.status == "completed"

    with SessionLocal() as db:
        job = db.get_one(IngestionJob, replacement_job_id)
        assert job.step_details["curation_replay"]["orphaned_action_ids"] == [action_id]
        orphan = (
            db.query(AuditLog)
            .filter(
                AuditLog.after_json["event"].astext == "curation_orphaned",
                AuditLog.target_id == action_id,
            )
            .one()
        )
        assert orphan.after_json["orphan_reason"] == "identity_rejected"
        assert "'row 7'" in orphan.after_json["rejected_identity"]
