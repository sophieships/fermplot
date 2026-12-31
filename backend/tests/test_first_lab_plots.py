"""First plots made with installation seeds or an existing, unconfigured catalogue."""

import csv
import io
import zipfile

import pytest
from sqlalchemy import delete

from app.db.database import SessionLocal
from app.db.seeds.metrics import get_metrics
from app.db.seeds.runner import seed_metrics
from app.models.domain import MeasurementType
from tests.unit_resolution_support import create_run, ingest, ingest_session

pytestmark = pytest.mark.integration


def _data(client, headers, run_id):
    response = client.get(
        f"/api/runs/{run_id}/data?series_representation=acquisition-v2", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _last(client, headers, run_id):
    response = client.get(
        "/api/runs/summary",
        params={"ids": run_id, "columns": "metric:glucose:last"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()["runs"][0]["metrics"][0]["value"]


@pytest.mark.parametrize("probe_headers", ["pH (pH),DO (%),OD600 (AU)", "pH,DO (%),OD600"])
def test_starter_catalogue_plots_and_calculates_on_first_upload(
    requires_postgres, monkeypatch, tmp_path, client, probe_headers
):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    with SessionLocal() as db:
        db.execute(
            delete(MeasurementType).where(
                MeasurementType.code.in_([r["code"] for r in get_metrics()])
            )
        )
        seed_metrics(db, starter=True)
    headers = {"Authorization": ingest_session()}
    run_id = create_run("First culture")
    file = (
        f"Time (h),temperature (°C),{probe_headers},glucose (mg/L)\n"
        "0,25,7,50,0.1,1000\n1,26,7.1,51,0.2,900\n"
    )
    job = ingest(client, headers["Authorization"], "first.csv", file, run_id)
    assert job["status"] == "completed", job
    data = _data(client, headers, run_id)
    assert {v["variable_name"]: v["values"] for v in data["variables"]} == {
        "temperature": [25, 26],
        "ph": [7, 7.1],
        "do": [50, 51],
        "od_600": [0.1, 0.2],
        "glucose": [1, 0.9],
    }
    assert _last(client, headers, run_id) == 0.9
    assert client.get("/api/catalogue-status", headers=headers).json()["pilot_plan"] == "current"


def test_reported_readings_keep_their_units_and_stay_out_of_summary(
    requires_postgres, monkeypatch, tmp_path, client
):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    headers = {"Authorization": ingest_session()}
    run_id = create_run("Unit pending")
    ingest(
        client,
        headers["Authorization"],
        "monitor.csv",
        "Time (h),Glucose (mg/L),Temperature\n0,810,25\n1,745,26\n",
        run_id,
    )
    ingest(
        client,
        headers["Authorization"],
        "assays.csv",
        "sample_code,sample_time_hours,analyte,value,unit\nS,1,glucose,13,mg/L\n",
        run_id,
        file_kind="assay",
    )
    data = _data(client, headers, run_id)
    assert data["variables"] == data["assay_results"] == []
    assert {
        v["variable_display_name"]: (v["values"], v["unit"]) for v in data["reported_variables"]
    } == {"Glucose (mg/L)": ([810, 745], "mg/L"), "Temperature": ([25, 26], None)}
    (assay,) = data["reported_assays"]
    assert assay["reported_values"] == [13]
    assert assay["descriptor"]["unit_symbol"] == "mg/L"
    assert assay["canonical_values"] == [None]
    assert _last(client, headers, run_id) is None
    archive = client.get(f"/api/runs/{run_id}/export?include=timeseries", headers=headers)
    with zipfile.ZipFile(io.BytesIO(archive.content)) as bundle:
        rows = list(csv.DictReader(io.StringIO(bundle.read("timeseries.csv").decode())))
    assert all(row["ineligibility_reason"] for row in rows)
    assert sorted(float(row["value"]) for row in rows) == [25, 26, 745, 810]
