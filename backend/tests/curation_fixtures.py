"""Upload one curated source, correct its cells, and reprocess it."""

import hashlib
import io
from pathlib import Path
from uuid import UUID

from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.db.seeds.runner import seed_metrics
from app.models.domain import CurationAction, DataSource, IngestionJob
from app.services import upload_storage
from app.services.audit_context import AuditContext
from app.services.correction_service import CorrectionService
from app.services.curation.points import CurationPoint, read_points
from app.services.curation.remap_handler import RemapTarget
from app.services.curation_target_identity import SourceCell
from app.services.ingestion_pipeline import IngestionPipeline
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


def _run_queued(job_id: UUID) -> CurationAction:
    """Run the queued remap job once and return the curation action it recorded."""
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    with SessionLocal() as db:
        job = db.get_one(IngestionJob, job_id)
        assert job.status == "completed", job.error_detail
        assert job.step_details is not None, f"Job {job_id} completed without step details"
        return db.get_one(CurationAction, UUID(job.step_details["worker"]["curation_action_id"]))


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
