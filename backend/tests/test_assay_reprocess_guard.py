"""Assay source reprocessing and stable cross-source sample identity."""

from __future__ import annotations

import io
from datetime import datetime, timezone

import pytest

from app.models.domain import DataSource, IngestionJob, Run
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, ingest_session, keyed

ASSAY_CSV = (
    "sample_code,sample_time_hours,analyte,value,unit\n"
    "S-1,8,glucose,4.2,g/L\n"
    "S-2,24,glucose,3.1,g/L\n"
)


def _session_headers() -> dict[str, str]:
    return {"Authorization": ingest_session()}


def _ingest_assay_upload(client, headers, monkeypatch, tmp_path, run_name: str, csv=ASSAY_CSV):
    """Upload and ingest one assay file, returning its run and data source ids."""
    from app.db.database import SessionLocal

    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    tmp_path.mkdir(exist_ok=True)
    with SessionLocal() as db:
        run = Run(
            workspace_id=INGEST_WORKSPACE_ID,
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
        files={"file": ("assay.csv", io.BytesIO(csv.encode()), "text/csv")},
        headers=keyed(headers),
    )
    assert response.status_code == 202, response.text
    accepted = response.json()
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    return run_id, accepted["data_source_id"], accepted["job_id"]


@pytest.mark.integration
@pytest.mark.parametrize("forced", [False, True])
@pytest.mark.parametrize("legacy", [False, True])
def test_assay_reprocess_replaces_results_and_preserves_sample_ids(
    requires_postgres, client, monkeypatch, tmp_path, forced, legacy
):
    from app.db.database import SessionLocal
    from app.models.domain import AssayResult, MeasurementType, Sample, SampleImport, Unit

    headers = _session_headers()
    assay_csv = ASSAY_CSV.replace("3.1,g/L", "-0.5,g/L")
    run_id, source_id, first_job = _ingest_assay_upload(
        client, headers, monkeypatch, tmp_path, "assay-reprocess-run", csv=assay_csv
    )
    with SessionLocal() as db:
        samples = {sample.id for sample in db.query(Sample).filter(Sample.run_id == run_id)}
        revision = db.get_one(Run, run_id).data_revision
        metric = db.query(MeasurementType).filter(MeasurementType.code == "glucose").one()
        metric.default_unit_id = db.query(Unit).filter(Unit.symbol == "g/L").one().id
        if legacy:
            db.query(AssayResult).filter(AssayResult.data_source_id == source_id).update(
                {"ingestion_job_id": None}, synchronize_session=False
            )
        db.commit()
    if forced:
        response = client.post(
            "/api/upload",
            headers=keyed(headers),
            data={
                "timezone": "UTC",
                "run_id": run_id,
                "file_kind": "assay",
                "force_reprocess": "true",
            },
            files={"file": ("assay.csv", io.BytesIO(assay_csv.encode()), "text/csv")},
        )
    else:
        response = client.post(
            f"/api/ingestions/{source_id}/reprocess",
            json={"change_reason": "recalibration"},
            headers=keyed(headers),
        )
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        IngestionWorker(db, heartbeat_session_factory=None).run_once()
    with SessionLocal() as db:
        assert db.get_one(IngestionJob, first_job).status == "superseded"
        current_job = (
            db.query(IngestionJob)
            .filter(IngestionJob.data_source_id == source_id, IngestionJob.status == "completed")
            .one()
        )
        assert current_job.step_details["assay_ingest"]["samples_created"] == 0
        assert db.get_one(Run, run_id).data_revision == revision + 1
        assert {sample.id for sample in db.query(Sample).filter(Sample.run_id == run_id)} == samples
        results = db.query(AssayResult).filter(AssayResult.run_id == run_id).all()
        assert len(results) == 2
        assert {result.sample_id for result in results} == samples
        assert all(result.canonical_value_numeric == result.value_numeric for result in results)
        (negative,) = [result for result in results if result.value_numeric == -0.5]
        assert negative.quality == "suspect" and negative.validation_flags is not None
        (flag,) = negative.validation_flags
        assert (flag["rule"], flag["severity"]) == ("impossible", "warn")
        assert db.query(SampleImport).filter(SampleImport.data_source_id == source_id).count() == 2


@pytest.mark.integration
@pytest.mark.parametrize("conflict", [False, True])
def test_second_source_reuses_physical_sample_or_reports_metadata_conflict(
    requires_postgres, client, monkeypatch, tmp_path, conflict
):
    from app.db.database import SessionLocal
    from app.models.domain import AssayResult, Sample
    from app.services.ingestion_pipeline import AssayRowResolutionError

    headers = _session_headers()
    run_id, source_id, _ = _ingest_assay_upload(
        client, headers, monkeypatch, tmp_path, "assay-sample-run"
    )
    with SessionLocal() as db:
        original = (
            db.query(Sample).filter(Sample.run_id == run_id, Sample.sample_code == "S-1").one().id
        )
    csv = "sample_code,sample_time_hours,sample_name,analyte,value,unit\n" + (
        f"S-1,{9 if conflict else 8},Reconciled,do,2,%\n"
    )
    response = client.post(
        "/api/upload",
        headers=keyed(headers),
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
        assert db.get_one(Sample, original).sample_name == (None if conflict else "Reconciled")
        assert db.query(AssayResult).filter(AssayResult.sample_id == original).count() == (
            1 if conflict else 2
        )
        job = db.get_one(IngestionJob, response.json()["job_id"])
        assert job.status == ("dead_letter" if conflict else "completed")
        if conflict:
            assert job.error_detail["code"] == "assay_sample_metadata_conflict"
            assert job.current_step == "assay_ingest"
            assert "Row 2" in job.error_message
            assert source_id in job.error_message
            assert response.json()["data_source_id"] in job.error_message
    if not conflict:
        response = client.post(
            f"/api/ingestions/{source_id}/reprocess",
            json={"change_reason": "recalibration"},
            headers=keyed(headers),
        )
        assert response.status_code == 202
        with SessionLocal() as db:
            IngestionWorker(db, heartbeat_session_factory=None).run_once()
        with SessionLocal() as db:
            assert db.query(AssayResult).filter(AssayResult.sample_id == original).count() == 2


@pytest.mark.integration
def test_operator_sweep_skips_assay_sources(requires_postgres):
    """The sweep selects on having no channel rows, which assay results never have."""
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

        selected = {str(source.id) for source in find_empty_data_sources(db, LEGACY_QUARANTINE_ID)}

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

    headers = _session_headers()
    _, source_id, _ = _ingest_assay_upload(client, headers, monkeypatch, tmp_path, "lineage")
    _, other_source, other_job = _ingest_assay_upload(
        client, headers, monkeypatch, tmp_path, "other"
    )
    with SessionLocal() as db:
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(
                text("UPDATE data_sources SET source_kind='timeseries' WHERE id=:id"),
                {"id": source_id},
            )
        imported = db.query(SampleImport).filter(SampleImport.data_source_id == source_id).first()
        db.add(
            SampleImport(
                sample_id=imported.sample_id,
                data_source_id=other_source,
                ingestion_job_id=other_job,
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()


@pytest.mark.integration
def test_reprocessing_preserves_manual_results(requires_postgres, client, monkeypatch, tmp_path):
    from app.db.database import SessionLocal
    from app.models.domain import AssayResult, Sample

    headers = _session_headers()
    run_id, source_id, _ = _ingest_assay_upload(client, headers, monkeypatch, tmp_path, "manual")
    with SessionLocal() as db:
        sample = db.query(Sample).filter(Sample.run_id == run_id).first()
        result = db.query(AssayResult).filter(AssayResult.sample_id == sample.id).one()
        manual = AssayResult(
            sample_id=sample.id,
            run_id=sample.run_id,
            measurement_type_id=result.measurement_type_id,
            measurement_type_version=result.measurement_type_version,
            unit_id=result.unit_id,
            value_numeric=99,
        )
        db.add(manual)
        db.commit()
        manual_id, sample_id = manual.id, sample.id
    response = client.post(
        f"/api/ingestions/{source_id}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed(headers),
    )
    assert response.status_code == 202
    with SessionLocal() as db:
        IngestionWorker(db, heartbeat_session_factory=None).run_once()
    with SessionLocal() as db:
        assert db.get_one(AssayResult, manual_id).value_numeric == 99
        assert db.get_one(AssayResult, manual_id).sample_id == sample_id
        assert db.get(Sample, sample_id) is not None


@pytest.mark.integration
@pytest.mark.parametrize("same_instant", [True, False])
def test_rebase_preserves_sample_coordinates_on_reprocess(
    requires_postgres, client, monkeypatch, tmp_path, same_instant
):
    from app.db.database import SessionLocal
    from app.models.domain import AssayResult, Sample
    from app.services.ingestion_pipeline import AssayRowResolutionError

    headers = _session_headers()
    header = "sample_code,sample_time_hours,sample_timestamp,analyte,value,unit\n"
    original_csv = header + "S-1,8,2025-01-01T08:00:00Z,glucose,4.2,g/L\n"
    run_id, source_id, _ = _ingest_assay_upload(
        client, headers, monkeypatch, tmp_path, "rebase", csv=original_csv
    )
    response = client.patch(
        f"/api/runs/{run_id}",
        headers={**headers, "Idempotency-Key": f"rebase-{run_id}"},
        json={"origin_ts_utc": "2024-12-31T23:00:00Z", "change_reason": "correction"},
    )
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        sample = db.query(Sample).filter(Sample.run_id == run_id).one()
        sample_id, timestamp = sample.id, sample.sample_ts_utc
        assert sample.sample_time_hours == 9
        revision = db.get_one(Run, run_id).data_revision
    if same_instant:
        response = client.post(
            f"/api/ingestions/{source_id}/reprocess",
            json={"change_reason": "recalibration"},
            headers=keyed(headers),
        )
    else:
        csv = header + "S-1,9,2025-01-01T09:00:00Z,glucose,4.2,g/L\n"
        response = client.post(
            "/api/upload",
            headers=keyed(headers),
            data={"timezone": "UTC", "run_id": run_id, "file_kind": "assay"},
            files={"file": ("different-instant.csv", io.BytesIO(csv.encode()), "text/csv")},
        )
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None)
        if same_instant:
            worker.run_once()
        else:
            with pytest.raises(AssayRowResolutionError) as error:
                worker.run_once()
            assert error.value.context["field"] == "sample_ts_utc"
    with SessionLocal() as db:
        sample = db.get_one(Sample, sample_id)
        assert sample.sample_time_hours == 9
        assert sample.sample_ts_utc == timestamp
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 1
        assert db.get_one(Run, run_id).data_revision == revision + int(same_instant)


@pytest.mark.integration
def test_timeseries_reprocess_preserves_legacy_synthetic_assays(
    requires_postgres, client, monkeypatch, tmp_path
):
    from app.db.database import SessionLocal
    from app.models.domain import AssayResult, MeasurementType, Sample

    headers = _session_headers()
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    response = client.post(
        "/api/upload",
        headers=keyed(headers),
        data={"timezone": "UTC"},
        files={
            "file": (
                "historical.csv",
                io.BytesIO(b"Time (h),Glucose (g/L)\n0,13.0\n2,15.0\n"),
                "text/csv",
            )
        },
    )
    assert response.status_code == 202, response.text
    source_id = response.json()["data_source_id"]
    with SessionLocal() as db:
        IngestionWorker(db, heartbeat_session_factory=None).run_once()
        source = db.get_one(DataSource, source_id)
        assert source.source_kind == "timeseries"
        run_id = source.run_id
        sample = Sample(run_id=run_id, sample_code="legacy-synthetic", sample_time_hours=2)
        db.add(sample)
        db.flush()
        metric = db.query(MeasurementType).filter(MeasurementType.code == "glucose").one()
        result = AssayResult(
            sample_id=sample.id,
            run_id=run_id,
            data_source_id=source.id,
            measurement_type_id=metric.id,
            measurement_type_version=metric.current_version,
            value_numeric=15,
            result_metadata={"synthetic": True, "column_name": "Glucose (g/L)"},
        )
        db.add(result)
        db.commit()
        result_id, sample_id = result.id, sample.id
        revision = db.get_one(Run, run_id).data_revision
        assert db.get_one(Run, run_id).workspace_id == INGEST_WORKSPACE_ID
    response = client.post(
        f"/api/ingestions/{source_id}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed(headers),
    )
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        IngestionWorker(db, heartbeat_session_factory=None).run_once()
    with SessionLocal() as db:
        assert (
            db.query(IngestionJob)
            .filter(IngestionJob.data_source_id == source_id, IngestionJob.status == "completed")
            .count()
            == 1
        )
        retained = db.get(AssayResult, result_id)
        assert retained is not None
        assert retained.sample_id == sample_id
        assert retained.value_numeric == 15
        assert retained.ingestion_job_id is None
        assert db.get_one(Run, run_id).data_revision == revision + 1
