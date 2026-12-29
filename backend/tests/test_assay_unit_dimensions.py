"""Assay unit dimensions and canonical values through the real write paths (#637)."""

import pytest
from sqlalchemy import select, text

from app.db.database import SessionLocal
from app.models.domain import AssayResult, IngestionJob, MeasurementChannel, Sample
from app.services.acquisitions import source_cell_origin
from app.services.ingestion_pipeline import AssayRowResolutionError, CodedIngestionInputError
from app.services.scientific_catalog import CatalogueEpochChanged, unit_evidence_fingerprints
from app.services.scientific_eligibility import assay_ineligibility_reason
from app.workers.ingestion import IngestionWorker
from tests.scientific_read_fixtures import insert_legacy_assay_projection
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    ingest,
    keyed,
    prepare_ingest_env,
    session_user,
    upload,
)
from tests.value_fidelity_oracle import decode_assay_groups


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


@pytest.mark.integration
def test_assay_csv_stores_the_canonical_value_exactly(ingest_env, client):
    run_id = create_run("assay-canonical-run")
    ingest(
        client,
        ingest_env,
        "assay-canonical.csv",
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,1000,mg/L\n",
        run_id,
        file_kind="assay",
    )

    results = client.get(
        f"/api/runs/{run_id}/assay-results",
        headers={"Authorization": ingest_env},
    ).json()["assay_results"]
    assert len(results) == 1
    assert results[0]["value_numeric"] == 1000.0
    assert results[0]["unit_symbol"] == "mg/L"
    assert results[0]["canonical_value_numeric"] == 1.0
    assert results[0]["canonical_unit_symbol"] == "g/L"

    with SessionLocal() as db:
        stored = db.query(AssayResult).filter(AssayResult.run_id == run_id).one()
        assert stored.canonical_value_numeric == 1.0
        reason = assay_ineligibility_reason(
            AssayResult, unit_fingerprints=unit_evidence_fingerprints(db)
        )
        assert db.scalar(select(reason).where(AssayResult.id == stored.id)) is None


@pytest.mark.integration
def test_assay_csv_with_a_wrong_dimension_unit_writes_nothing(ingest_env, client):
    run_id = create_run("assay-incompatible-run")
    response = upload(
        client,
        ingest_env,
        "assay-incompatible.csv",
        (
            "sample_code,sample_time_hours,analyte,value,unit\n"
            "S-1,8,glucose,4.2,g/L\n"
            "S-2,24,glucose,150,RPM\n"
        ),
        run_id,
        file_kind="assay",
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    with SessionLocal() as db:
        with pytest.raises(AssayRowResolutionError, match="not convertible"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    detail = client.get(
        f"/api/ingestions/{job_id}",
        headers={"Authorization": ingest_env},
    ).json()
    assert detail["status"] == "dead_letter"
    assert detail["error_code"] == "assay_unit_incompatible"
    with SessionLocal() as db:
        assert db.query(Sample).filter(Sample.run_id == run_id).count() == 0
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 0
        job = db.query(IngestionJob).filter(IngestionJob.id == job_id).one()
        assert job.error_detail["analyte"] == "glucose"
        assert job.error_detail["unit"] == "RPM"
        assert job.error_detail["canonical_unit"] == "g/L"
        assert job.error_detail["row"] == 3


@pytest.mark.integration
def test_assay_csv_with_a_value_too_large_for_the_canonical_unit_writes_nothing(ingest_env, client):
    adopt_default_units({"glucose": "mg/L"})
    run_id = create_run("assay-overflow-run")
    response = upload(
        client,
        ingest_env,
        "assay-overflow.csv",
        (
            "sample_code,sample_time_hours,analyte,value,unit\n"
            "S-1,8,glucose,4.2,g/L\n"
            "S-2,24,glucose,1e308,g/L\n"
        ),
        run_id,
        file_kind="assay",
    )
    job_id = response.json()["job_id"]
    with SessionLocal() as db:
        with pytest.raises(CodedIngestionInputError, match="g/L is too large to convert to mg/L"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    detail = client.get(f"/api/ingestions/{job_id}", headers={"Authorization": ingest_env}).json()
    assert (detail["status"], detail["job_attempt"], detail["error_code"]) == (
        "dead_letter",
        1,
        "non_finite_value",
    )
    assert detail["safe_error_message"] == (
        "Row 3, column 'value': '1e+308' g/L is too large to convert to mg/L."
    )
    with SessionLocal() as db:
        assert db.query(Sample).filter(Sample.run_id == run_id).count() == 0
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 0


@pytest.mark.integration
def test_manual_assay_result_refuses_a_wrong_dimension_unit(ingest_env, client):
    run_id = create_run("manual-assay-run")
    headers = {"Authorization": ingest_env}
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 8},
        headers=keyed(headers),
    )
    assert sample.status_code == 201, sample.text
    sample_id = sample.json()["result"]["id"]

    refused = client.post(
        f"/api/samples/{sample_id}/assay-results",
        json={
            "measurement_type_code": "glucose",
            "unit_symbol": "RPM",
            "value_numeric": 150,
        },
        headers=keyed(headers),
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "assay_unit_incompatible"
    assert refused.json()["detail"]["canonical_unit"] == "g/L"

    accepted = client.post(
        f"/api/samples/{sample_id}/assay-results",
        json={
            "measurement_type_code": "glucose",
            "unit_symbol": "mg/L",
            "value_numeric": 1000,
        },
        headers=keyed(headers),
    )
    assert accepted.status_code == 201, accepted.text
    (stored,) = client.get(f"/api/samples/{sample_id}/assay-results", headers=headers).json()[
        "assay_results"
    ]
    assert stored["canonical_value_numeric"] == 1.0
    assert stored["canonical_unit_symbol"] == "g/L"
    with SessionLocal() as db:
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 1


@pytest.mark.integration
@pytest.mark.parametrize("change", ["text", "bad_quality", "catalogue", "identity", "legacy"])
def test_assay_unit_meaning_is_pinned_separately_from_values(ingest_env, client, change):
    run_id = create_run(f"assay-evidence-{change}")
    headers = {"Authorization": ingest_env}
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 8},
        headers=keyed(headers),
    )
    assert sample.status_code == 201, sample.text
    payload = {"measurement_type_code": "glucose", "unit_symbol": "mg/L"}
    payload.update(
        {"value_text": "Below detection"} if change == "text" else {"value_numeric": 1000}
    )
    if change == "bad_quality":
        payload["quality"] = "bad"
    response = client.post(
        f"/api/samples/{sample.json()['result']['id']}/assay-results",
        json=payload,
        headers=keyed(headers),
    )
    assert response.status_code == 201, response.text
    with SessionLocal() as db:
        result = db.query(AssayResult).filter(AssayResult.run_id == run_id).one()
        fingerprint = unit_evidence_fingerprints(db)
        if change == "catalogue":
            fingerprint = {}
        elif change == "identity":
            result.measurement_type_version += 1
        elif change == "legacy":
            result.result_metadata = {}
        db.flush()
        reason = db.scalar(
            select(assay_ineligibility_reason(AssayResult, unit_fingerprints=fingerprint)).where(
                AssayResult.id == result.id
            )
        )
        assert reason == (None if change in {"text", "bad_quality"} else "unit_evidence_unreviewed")
        if change == "text":
            assert result.canonical_value_numeric is None


@pytest.mark.parametrize("key", ["scientific_unit_evidence", "scientific_unit_review"])
def test_assay_client_cannot_supply_scientific_unit_evidence(key):
    from pydantic import ValidationError

    from app.schemas.samples import AssayResultCreateRequest

    with pytest.raises(ValidationError, match="server-owned"):
        AssayResultCreateRequest(
            measurement_type_code="glucose",
            unit_symbol="g/L",
            value_numeric=1,
            metadata={key: {"decision": "safe"}},
        )


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["timeseries", "assay"])
def test_catalogue_change_during_unit_evidence_rolls_back_the_generation(
    ingest_env,
    client,
    monkeypatch,
    kind,
):
    from app.services import ingestion_pipeline, sample_writes

    run_id = create_run(f"catalogue-race-{kind}")
    content = (
        "Time (h),Glucose (mg/L)\n0,1000\n"
        if kind == "timeseries"
        else "sample_code,sample_time_hours,analyte,value,unit\nS-1,0,glucose,1000,mg/L\n"
    )
    uploaded = upload(client, ingest_env, f"{kind}.csv", content, run_id, file_kind=kind)
    assert uploaded.status_code == 202, uploaded.text
    module = ingestion_pipeline if kind == "timeseries" else sample_writes
    name = (
        "record_normalization_unit_evidence"
        if kind == "timeseries"
        else "record_assay_unit_evidence"
    )
    original = getattr(module, name)

    def concurrent_catalogue_write(*args, **kwargs):
        original(*args, **kwargs)
        with SessionLocal() as writer:
            writer.execute(text("UPDATE unit_aliases SET alias=alias WHERE false"))
            writer.commit()

    monkeypatch.setattr(module, name, concurrent_catalogue_write)
    with SessionLocal() as db:
        with pytest.raises(CatalogueEpochChanged):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()
    detail = client.get(
        f"/api/ingestions/{uploaded.json()['job_id']}",
        headers={"Authorization": ingest_env},
    ).json()
    assert detail["error_code"] == "scientific_catalogue_changed"
    with SessionLocal() as db:
        assert db.query(MeasurementChannel).filter(MeasurementChannel.run_id == run_id).count() == 0
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 0


@pytest.mark.integration
def test_scientific_overlays_and_export_count_each_assay_origin_once(ingest_env, client):
    import csv
    import io
    import json
    import zipfile
    from uuid import uuid4

    from app.models.domain import MeasurementType, Unit

    run_id = create_run("distinct-assay-observations")
    headers = {"Authorization": ingest_env}
    ingestion = ingest(
        client, ingest_env, "glucose-probe.csv", "Time (h),Glucose (g/L)\n0,1\n1,2\n", run_id
    )
    assert ingestion["status"] == "completed", ingestion
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 0},
        headers=keyed(headers),
    )
    assert sample.status_code == 201, sample.text
    sample_id = sample.json()["result"]["id"]
    for value in (
        {"value_numeric": 1.0, "method": "HPLC"},
        {"value_numeric": 100.0, "quality": "bad", "method": "enzymatic"},
        {"value_text": "below detection", "method": "YSI"},
    ):
        written = client.post(
            f"/api/samples/{sample_id}/assay-results",
            json={"measurement_type_code": "glucose", "unit_symbol": "g/L", **value},
            headers=keyed(headers),
        )
        assert written.status_code == 201, written.text
    with SessionLocal() as db:
        channel = db.scalars(
            select(MeasurementChannel)
            .where(MeasurementChannel.run_id == run_id)
            .order_by(MeasurementChannel.first_time_hours)
        ).first()
        metric = db.scalar(select(MeasurementType).where(MeasurementType.code == "glucose"))
        unit = db.scalar(select(Unit).where(Unit.symbol == "g/L"))
        assert channel is not None
        insert_legacy_assay_projection(
            db,
            AssayResult(
                id=uuid4(),
                sample_id=sample_id,
                run_id=run_id,
                measurement_type_id=metric.id,
                measurement_type_version=1,
                unit_id=unit.id,
                value_numeric=1,
                quality="good",
                acquisition_id=channel.acquisition_id,
                acquisition_source_segment_id=channel.acquisition_source_segment_id,
                observation_origin=source_cell_origin(
                    channel.data_source_id, channel.row_index[0], channel.column_name
                ),
                data_source_id=channel.data_source_id,
            ),
        )
        db.add(
            AssayResult(
                id=uuid4(),
                sample_id=sample_id,
                run_id=run_id,
                measurement_type_id=metric.id,
                unit_id=unit.id,
                value_numeric=9,
                quality="good",
            )
        )
        db.commit()
    response = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v2"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    science = response.json()
    assert len(science["variables"]) == 1
    assert science["variables"][0]["values"] == [1, 2]
    assert science["assay_result_total"] == len(decode_assay_groups(science["assay_results"])) == 2
    assert science["assay_projection_count"] == 1
    assert science["assay_quality_exclusions"][0]["count"] == 1
    assert science["eligibility_exclusions"] == []
    assert [
        (row["acquisition_id"], row["ineligibility_reason"], row["count"])
        for row in science["assay_eligibility_exclusions"]
    ] == [(None, "acquisition_unresolved", 1)]
    assert {
        row["descriptor"]["unit_symbol"] for row in decode_assay_groups(science["assay_results"])
    } == {"g/L"}
    assert (
        len({row["acquisition_id"] for row in decode_assay_groups(science["assay_results"])}) == 2
    )
    exported = client.get(f"/api/runs/{run_id}/export?include=timeseries,assays", headers=headers)
    assert exported.status_code == 200, exported.text
    archive = zipfile.ZipFile(io.BytesIO(exported.content))
    assays = list(csv.DictReader(io.StringIO(archive.read("assays.csv").decode())))
    assert len(assays) == 4
    assert sum(bool(row["ineligibility_reason"]) for row in assays) == 1
    assert json.loads(archive.read("manifest.json"))["assay_projection_count"] == 1


@pytest.mark.integration
def test_run_data_names_a_missing_canonical_unit_for_withheld_assays(ingest_env, client):
    """OD600 has no canonical unit in the seeded catalogue, so its assays are withheld (#1264)."""
    import csv
    import io
    import zipfile

    run_id = create_run("assay-without-canonical-unit")
    headers = {"Authorization": ingest_env}
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 12},
        headers=keyed(headers),
    )
    assert sample.status_code == 201, sample.text
    for code, symbol, value, method in (
        ("od_600", "1", 1.4, "plate reader"),
        ("od_600", "1", 2.9, "cuvette"),
        ("glucose", "mg/L", 0.5, None),
    ):
        written = client.post(
            f"/api/samples/{sample.json()['result']['id']}/assay-results",
            json={
                "measurement_type_code": code,
                "unit_symbol": symbol,
                "value_numeric": value,
                "method": method,
            },
            headers=keyed(headers),
        )
        assert written.status_code == 201, written.text

    response = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v2", "metrics": ["glucose", "od_600"]},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert [row["metric_code"] for row in decode_assay_groups(data["assay_results"])] == ["glucose"]
    # Each manual entry is its own acquisition, so the two results group separately.
    exclusions = data["assay_eligibility_exclusions"]
    assert [
        (row["variable_name"], row["ineligibility_reason"], row["count"]) for row in exclusions
    ] == [("od_600", "canonical_unit_missing", 1), ("od_600", "canonical_unit_missing", 1)]

    exported = client.get(f"/api/runs/{run_id}/export?include=assays", headers=headers)
    assert exported.status_code == 200, exported.text
    archive = zipfile.ZipFile(io.BytesIO(exported.content))
    rows = csv.DictReader(io.StringIO(archive.read("assays.csv").decode()))
    assert sorted((row["metric_code"], row["ineligibility_reason"]) for row in rows) == [
        ("glucose", ""),
        ("od_600", "canonical_unit_missing"),
        ("od_600", "canonical_unit_missing"),
    ]


@pytest.mark.integration
def test_run_data_withholds_an_assay_under_its_own_unit_after_the_metric_default_changes(
    ingest_env, client
):
    from app.models.domain import (
        MeasurementType,
        Role,
        Unit,
        UserRole,
    )

    run_id = create_run("assay-unit-after-default-change")
    headers = {"Authorization": ingest_env}
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 4},
        headers=keyed(headers),
    )
    assert sample.status_code == 201, sample.text
    written = client.post(
        f"/api/samples/{sample.json()['result']['id']}/assay-results",
        json={"measurement_type_code": "glucose", "unit_symbol": "g/L", "value_numeric": 2.5},
        headers=keyed(headers),
    )
    assert written.status_code == 201, written.text

    with SessionLocal() as db:
        milligrams_per_liter = db.scalar(select(Unit.id).where(Unit.symbol == "mg/L"))
        db.add(
            UserRole(
                user_id=session_user(ingest_env),
                role_id=db.scalar(select(Role.id).where(Role.name == "admin")),
            )
        )
        db.commit()
    try:
        changed = client.put(
            "/api/metrics/glucose",
            json={"default_unit_id": str(milligrams_per_liter)},
            headers=headers,
        )
        assert changed.status_code == 200, changed.text

        response = client.get(
            f"/api/runs/{run_id}/data",
            params={"series_representation": "acquisition-v2"},
            headers=headers,
        )
    finally:
        with SessionLocal() as db:
            glucose = db.scalar(select(MeasurementType).where(MeasurementType.code == "glucose"))
            glucose.default_unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "g/L"))
            db.commit()
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["assay_results"] == []
    assert [
        (row["variable_name"], row["unit"], row["ineligibility_reason"], row["count"])
        for row in data["assay_eligibility_exclusions"]
    ] == [("glucose", "g/L", "unit_evidence_unreviewed", 1)]
