"""Assay source reprocessing and stable cross-source sample identity."""

from __future__ import annotations

import hashlib
import io
from datetime import datetime, timezone

import pytest

from app.api.endpoints import upload as upload_endpoint
from app.models.domain import DataSource, IngestionJob, Run
from app.workers.ingestion import IngestionWorker

ASSAY_CSV = (
    "sample_code,sample_time_hours,analyte,value,unit\n"
    "S-1,8,glucose,4.2,g/L\n"
    "S-2,24,glucose,3.1,g/L\n"
)


def _api_key(monkeypatch, api_key: str) -> dict[str, str]:
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(api_key.encode()).hexdigest())
    return {"X-Api-Key": api_key}


def _ingest_assay_upload(client, headers, monkeypatch, tmp_path, run_name: str):
    """Upload and ingest one assay file, returning its run and data source ids."""
    from app.db.database import SessionLocal
    from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID

    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)
    with SessionLocal() as db:
        run = Run(
            workspace_id=LEGACY_QUARANTINE_ID,
            name=run_name,
            status="completed",
            timezone="UTC",
        )
        db.add(run)
        db.commit()
        run_id = str(run.id)

    response = client.post(
        "/api/upload",
        data={"timezone": "UTC", "run_id": run_id, "file_kind": "assay"},
        files={"file": ("assay.csv", io.BytesIO(ASSAY_CSV.encode()), "text/csv")},
        headers=headers,
    )
    assert response.status_code == 202, response.text
    accepted = response.json()
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    return run_id, accepted["data_source_id"], accepted["job_id"]


@pytest.mark.integration
@pytest.mark.parametrize("forced", [False, True])
def test_assay_reprocess_replaces_results_and_preserves_sample_ids(
    requires_postgres, client, monkeypatch, tmp_path, forced
):
    from app.db.database import SessionLocal
    from app.models.domain import AssayResult, MeasurementType, Sample, SampleImport, Unit

    headers = _api_key(monkeypatch, "test-assay-reprocess-key")
    run_id, source_id, first_job = _ingest_assay_upload(
        client, headers, monkeypatch, tmp_path, "assay-reprocess-run"
    )
    with SessionLocal() as db:
        samples = {sample.id for sample in db.query(Sample).filter(Sample.run_id == run_id)}
        revision = db.get(Run, run_id).data_revision
        metric = db.query(MeasurementType).filter(MeasurementType.code == "glucose").one()
        metric.default_unit_id = db.query(Unit).filter(Unit.symbol == "g/L").one().id
        db.commit()
    if forced:
        response = client.post(
            "/api/upload", headers=headers,
            data={"timezone": "UTC", "run_id": run_id, "file_kind": "assay",
                  "force_reprocess": "true"},
            files={"file": ("assay.csv", io.BytesIO(ASSAY_CSV.encode()), "text/csv")},
        )
    else:
        response = client.post(f"/api/ingestions/{source_id}/reprocess", headers=headers)
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        IngestionWorker(db, heartbeat_session_factory=None).run_once()
    with SessionLocal() as db:
        assert db.get(IngestionJob, first_job).status == "superseded"
        assert db.get(Run, run_id).data_revision == revision + 1
        assert {sample.id for sample in db.query(Sample).filter(Sample.run_id == run_id)} == samples
        results = db.query(AssayResult).filter(AssayResult.run_id == run_id).all()
        assert len(results) == 2
        assert {result.sample_id for result in results} == samples
        assert all(result.canonical_value_numeric == result.value_numeric for result in results)
        assert db.query(SampleImport).filter(SampleImport.data_source_id == source_id).count() == 2


@pytest.mark.integration
@pytest.mark.parametrize("conflict", [False, True])
def test_second_source_reuses_physical_sample_or_reports_metadata_conflict(
    requires_postgres, client, monkeypatch, tmp_path, conflict
):
    from app.db.database import SessionLocal
    from app.models.domain import AssayResult, Sample
    from app.services.ingestion_pipeline import AssayRowResolutionError

    headers = _api_key(monkeypatch, "test-assay-sample-key")
    run_id, source_id, _ = _ingest_assay_upload(
        client, headers, monkeypatch, tmp_path, "assay-sample-run"
    )
    with SessionLocal() as db:
        original = db.query(Sample).filter(Sample.run_id == run_id, Sample.sample_code == "S-1").one().id
    csv = "sample_code,sample_time_hours,analyte,value,unit\n" + (
        f"S-1,{9 if conflict else 8},do,2,%\n"
    )
    response = client.post(
        "/api/upload", headers=headers,
        data={"timezone": "UTC", "run_id": run_id, "file_kind": "assay"},
        files={"file": ("second.csv", io.BytesIO(csv.encode()), "text/csv")},
    )
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None)
        if conflict:
            with pytest.raises(AssayRowResolutionError) as error:
                worker.run_once()
            assert error.value.code == "assay_sample_metadata_conflict"
            assert source_id in str(error.value)
        else:
            worker.run_once()
    with SessionLocal() as db:
        assert db.query(Sample).filter(Sample.run_id == run_id).count() == 2
        assert db.query(AssayResult).filter(AssayResult.sample_id == original).count() == (1 if conflict else 2)
        job = db.get(IngestionJob, response.json()["job_id"])
        assert job.status == ("dead_letter" if conflict else "completed")
        if conflict:
            assert "Row 2" in job.error_message
            assert source_id in job.error_message
            assert response.json()["data_source_id"] in job.error_message
    if not conflict:
        response = client.post(f"/api/ingestions/{source_id}/reprocess", headers=headers)
        assert response.status_code == 202
        with SessionLocal() as db:
            IngestionWorker(db, heartbeat_session_factory=None).run_once()
        with SessionLocal() as db:
            assert db.query(AssayResult).filter(AssayResult.sample_id == original).count() == 2


@pytest.mark.integration
def test_operator_sweep_skips_assay_sources(requires_postgres):
    """The sweep selects on empty ``measurements_normalized``, where assay results never live."""
    from app.db.database import SessionLocal
    from app.db.reprocess_uploads import find_empty_data_sources
    from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID

    with SessionLocal() as db:
        run = Run(
            workspace_id=LEGACY_QUARANTINE_ID,
            name="sweep-kind-run",
            status="completed",
            timezone="UTC",
        )
        db.add(run)
        db.flush()
        sources = {}
        for kind in ("assay", "timeseries"):
            source = DataSource(
                workspace_id=LEGACY_QUARANTINE_ID,
                run_id=run.id,
                source_type="csv_upload",
                source_kind=kind,
                source_name=f"{kind}.csv",
                ingested_at=datetime.now(timezone.utc),
            )
            db.add(source)
            db.flush()
            db.add(
                IngestionJob(
                    data_source_id=source.id,
                    status="completed",
                    current_step="curate",
                    completed_at=datetime.now(timezone.utc),
                )
            )
            sources[kind] = str(source.id)
        db.commit()

        selected = {
            str(source.id) for source in find_empty_data_sources(db, LEGACY_QUARANTINE_ID)
        }

    assert sources["timeseries"] in selected
    assert sources["assay"] not in selected


@pytest.mark.integration
def test_source_kind_and_sample_import_lineage_are_database_enforced(
    requires_postgres, client, monkeypatch, tmp_path
):
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError
    from app.db.database import SessionLocal
    from app.models.domain import SampleImport

    headers = _api_key(monkeypatch, "assay-lineage-key")
    _, source_id, _ = _ingest_assay_upload(client, headers, monkeypatch, tmp_path, "lineage")
    _, other_source, other_job = _ingest_assay_upload(client, headers, monkeypatch, tmp_path, "other")
    with SessionLocal() as db:
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(text("UPDATE data_sources SET source_kind='timeseries' WHERE id=:id"), {"id": source_id})
        imported = db.query(SampleImport).filter(SampleImport.data_source_id == source_id).first()
        with pytest.raises(IntegrityError), db.begin_nested():
            db.add(SampleImport(sample_id=imported.sample_id, data_source_id=other_source, ingestion_job_id=other_job))
            db.flush()


@pytest.mark.integration
def test_reprocessing_preserves_manual_results(
    requires_postgres, client, monkeypatch, tmp_path
):
    from app.db.database import SessionLocal
    from app.models.domain import AssayResult, Sample

    headers = _api_key(monkeypatch, "assay-manual-key")
    run_id, source_id, _ = _ingest_assay_upload(client, headers, monkeypatch, tmp_path, "manual")
    with SessionLocal() as db:
        sample = db.query(Sample).filter(Sample.run_id == run_id).first()
        result = db.query(AssayResult).filter(AssayResult.sample_id == sample.id).one()
        manual = AssayResult(sample_id=sample.id, run_id=sample.run_id,
                            measurement_type_id=result.measurement_type_id,
                            measurement_type_version=result.measurement_type_version,
                            unit_id=result.unit_id, value_numeric=99)
        db.add(manual)
        db.commit()
        manual_id, sample_id = manual.id, sample.id
    response = client.post(f"/api/ingestions/{source_id}/reprocess", headers=headers)
    assert response.status_code == 202
    with SessionLocal() as db:
        IngestionWorker(db, heartbeat_session_factory=None).run_once()
    with SessionLocal() as db:
        assert db.get(AssayResult, manual_id).value_numeric == 99
        assert db.get(AssayResult, manual_id).sample_id == sample_id
        assert db.get(Sample, sample_id) is not None
