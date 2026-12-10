"""A metric with no default unit through the real time-series and assay upload paths (#1338)."""

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import MeasurementChannel, Unit
from tests.factories.catalogue_metrics import create_metric
from tests.unit_resolution_support import create_run, ingest, prepare_ingest_env

pytestmark = pytest.mark.integration


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


def test_series_and_assays_stay_in_the_reported_unit(ingest_env, client):
    create_metric("lysozyme_conc", alternative_names=["Lysozyme"])
    with SessionLocal() as db:
        milligrams = db.query(Unit).filter(Unit.symbol == "mg/L").one()
        assert db.get_one(Unit, milligrams.base_unit_id).symbol == "g/L"
    run_id = create_run("no-default-unit-run")
    headers = {"Authorization": ingest_env}
    series = ingest(client, ingest_env, "series.csv", "Time (h),Lysozyme (mg/L)\n0,250\n", run_id)
    assays = ingest(
        client,
        ingest_env,
        "assays.csv",
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,8,lysozyme_conc,250,mg/L\n",
        run_id,
        file_kind="assay",
    )
    assert (series["status"], assays["status"]) == ("completed", "completed")

    data = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v2", "metrics": ["lysozyme_conc"]},
        headers=headers,
    )
    assert data.status_code == 200, data.text
    assert [
        (row["variable_name"], row["unit"], row["count"])
        for row in data.json()["eligibility_exclusions"]
    ] == [("lysozyme_conc", "mg/L", 1)]
    with SessionLocal() as db:
        (channel,) = db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
        ).all()
        assert (channel.unit_id, channel.source_unit_id) == (milligrams.id, milligrams.id)
        assert (channel.value, channel.source_value) == ([250.0], None)

    (result,) = client.get(f"/api/runs/{run_id}/assay-results", headers=headers).json()[
        "assay_results"
    ]
    assert (
        result["unit_symbol"],
        result["value_numeric"],
        result["canonical_status"],
        result["canonical_value_numeric"],
    ) == ("mg/L", 250.0, "canonical_unit_missing", None)
    assert data.json()["assay_results"] == []
    assert [
        (row["variable_name"], row["ineligibility_reason"], row["count"])
        for row in data.json()["assay_eligibility_exclusions"]
    ] == [("lysozyme_conc", "canonical_unit_missing", 1)]
