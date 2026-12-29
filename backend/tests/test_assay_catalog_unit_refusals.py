"""Gas unit catalog refusals through the manual and imported assay write paths."""

from fractions import Fraction

import pytest

from app.db.database import SessionLocal
from app.models.domain import AssayResult, IngestionJob, Sample, Unit
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    keyed,
    prepare_ingest_env,
    upload,
)


@pytest.fixture
def gas_reference_api_key(requires_postgres, monkeypatch, tmp_path):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    with SessionLocal() as db:
        unit = db.query(Unit).filter_by(symbol="SL/min 20°C 1 atm").one()
        unit.set_conversion_factor(Fraction(5, 2))
        db.commit()
    return auth


@pytest.mark.integration
@pytest.mark.parametrize(
    ("canonical", "source_row", "expected_units"),
    [
        ("SL/min 20°C 1 atm", "S-2,24,airflow_lpm,1,mol/h\n", ("mol/h", "SL/min 20°C 1 atm")),
        ("mol/h", "S-2,24,airflow_lpm,1,SL/min 20°C 1 atm\n", ("SL/min 20°C 1 atm", "mol/h")),
    ],
    ids=["rejected-canonical", "rejected-source"],
)
def test_assay_csv_refuses_a_rejected_gas_unit(
    gas_reference_api_key, client, canonical, source_row, expected_units
):
    adopt_default_units({"airflow_lpm": canonical})
    run_id = create_run("assay-invalid-gas-reference")
    response = upload(
        client,
        gas_reference_api_key,
        "assay-invalid-gas-reference.csv",
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,glucose,4.2,g/L\n" + source_row,
        run_id,
        file_kind="assay",
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    with SessionLocal() as db:
        with pytest.raises(ValueError, match="unit"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    with SessionLocal() as db:
        job = db.query(IngestionJob).filter(IngestionJob.id == job_id).one()
        assert job.status == "dead_letter"
        assert job.error_detail is not None
        assert job.error_detail["code"] == "assay_unit_incompatible"
        assert job.error_detail["row"] == 3
        assert job.error_detail["analyte"] == "airflow_lpm"
        assert (job.error_detail["unit"], job.error_detail["canonical_unit"]) == expected_units
        assert db.query(Sample).filter(Sample.run_id == run_id).count() == 0
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 0
    detail = client.get(
        f"/api/ingestions/{job_id}", headers={"Authorization": gas_reference_api_key}
    ).json()
    assert detail["safe_error_message"] == (
        "Row 3 cannot be imported for airflow_lpm because the unit catalog rejects "
        "SL/min 20°C 1 atm. Correct the unit catalog before uploading the file again."
    )


@pytest.mark.integration
def test_manual_assay_refuses_a_rejected_canonical_unit(gas_reference_api_key, api_client):
    adopt_default_units({"airflow_lpm": "SL/min 20°C 1 atm"})
    client = api_client(lifespan=False, raise_server_exceptions=False)
    run_id = create_run("manual-assay-invalid-canonical-unit")
    headers = {"Authorization": gas_reference_api_key}
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 8},
        headers=keyed(headers),
    )
    assert sample.status_code == 201, sample.text
    sample_id = sample.json()["result"]["id"]

    refused = client.post(
        f"/api/samples/{sample_id}/assay-results",
        json={"measurement_type_code": "airflow_lpm", "unit_symbol": "mol/h", "value_numeric": 1},
        headers=keyed(headers),
    )

    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "unknown_unit"
    assert detail["unit"] == "SL/min 20°C 1 atm"
    assert detail["accepted_units"] == []
    with SessionLocal() as db:
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 0


@pytest.mark.integration
def test_manual_assay_refuses_a_rejected_reported_unit(gas_reference_api_key, api_client):
    adopt_default_units({"airflow_lpm": "mol/h"})
    client = api_client(lifespan=False, raise_server_exceptions=False)
    run_id = create_run("manual-assay-invalid-reported-unit")
    headers = {"Authorization": gas_reference_api_key}
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 8},
        headers=keyed(headers),
    )
    with SessionLocal() as db:
        rejected = db.query(Unit).filter_by(symbol="SL/min 20°C 1 atm").one()

    for selector in ({"unit_id": str(rejected.id)}, {"unit_symbol": rejected.symbol}):
        refused = client.post(
            f"/api/samples/{sample.json()['result']['id']}/assay-results",
            json={"measurement_type_code": "airflow_lpm", "value_numeric": 1, **selector},
            headers=keyed(headers),
        )

        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == "unknown_unit"
        accepted = refused.json()["detail"]["accepted_units"]
        assert "mol/h" in accepted and rejected.symbol not in accepted
    with SessionLocal() as db:
        assert db.query(AssayResult).filter(AssayResult.run_id == run_id).count() == 0
