"""First plots made with installation seeds or an existing, unconfigured catalogue."""

import csv
import gzip
import io
import json
import zipfile

import pytest
from openpyxl import load_workbook
from sqlalchemy import delete

from app.db.database import SessionLocal
from app.db.seeds.metrics import get_metrics
from app.db.seeds.runner import seed_metrics
from app.models.domain import MeasurementType
from app.portable.fermplot.workspace_bundle import verify_workspace_bundle
from tests.layout_profile_fixtures import HOURS, profile, value
from tests.source_change_fixtures import _confirm, _import, _review
from tests.source_change_fixtures import scientist as scientist
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    ingest,
    ingest_session,
    keyed,
    mapping_for,
    run_ingestion_worker,
)
from tests.upload_fixtures import _ingest, _previewed, _promoted, _staged
from tests.upload_fixtures import previewing as previewing

pytestmark = pytest.mark.integration


def _data(client, headers, run_id):
    response = client.get(
        f"/api/runs/{run_id}/data?series_representation=acquisition-v2", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _summary(client, headers, run_id, column):
    response = client.get(
        "/api/runs/summary",
        params={"ids": run_id, "columns": column},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()["runs"][0]["metrics"][0]


def _last(client, headers, run_id):
    return _summary(client, headers, run_id, "metric:glucose:last")["value"]


def _change(client, headers, path, action):
    body, _ = _review(client, headers, path, action)
    _confirm(client, keyed(headers), path, body)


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

    job = ingest(
        client,
        headers["Authorization"],
        "extra.csv",
        "Time (h),Fluorimeter 2 (RFU),Agitation\n0,47,300\n1,52,310\n",
        run_id,
    )
    assert job["status"] == "completed", job
    assert {
        series["display_only_reason"]
        for series in _data(client, headers, run_id)["reported_variables"]
    } == {"mapping_unconfirmed", "reported_unit_missing"}
    inputs = client.get(f"/api/runs/{run_id}/quantities/inputs", headers=headers)
    assert inputs.status_code == 200, inputs.text
    assert {series["metric_id"] for series in inputs.json()["series"]} == {
        series["descriptor"]["metric_id"] for series in data["variables"]
    }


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


def test_a_source_column_keeps_its_review_reason_and_its_omitted_cell(previewing, client):
    columns = ["Time (h)", "Temp (°C)", "Fluorimeter 2 (RFU)"]
    content = (",".join(columns) + "\n0,31,47\n1,32,blocked\n2,33,51\n").encode()
    layout = profile(columns, [HOURS, value(), value()])
    staged = _staged(client, previewing, "mixed.csv", content)
    preview = _previewed(client, previewing, staged, layout, "UTC")
    (probe,) = [s for s in preview["series"] if s["channel"] == columns[2]]
    assert probe["withheld"] == "mapping_unconfirmed"
    (omission,) = preview["accounting"]["omissions"]
    assert (omission["code"], omission["count"]) == ("value_not_numeric", 1)
    assert omission["items"][0]["text"] == "blocked"

    run = create_run("Partly readable detector")
    _promoted(client, previewing, staged, layout, "UTC", run)
    _ingest()
    params = {"series_representation": "acquisition-v2"}
    data = _data(client, previewing, run)
    (reported,) = data["reported_variables"]
    assert (reported["times"], reported["values"], reported["unit"]) == ([0, 2], [47, 51], "RFU")
    assert reported["display_only_reason"] == "mapping_unconfirmed"
    assert ("import_gap", 1) in [(w["code"], w["count"]) for w in data["warnings"]]
    comparison = client.post(
        "/api/runs/compare", headers=previewing, json={**params, "run_ids": [run]}
    )
    assert comparison.status_code == 200, comparison.text
    assert [s["variable_name"] for s in comparison.json()["series"]] == ["temperature"]
    sources = client.get(f"/api/runs/{run}/data-sources", headers=previewing).json()
    assert sources["data_sources"][0]["omissions"] == [omission]
    bundle = client.get(f"/api/runs/{run}/export?include=timeseries", headers=previewing)
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        cells = list(csv.DictReader(archive.read("timeseries.csv").decode().splitlines()))
    assert manifest["import_omissions"][0]["omissions"] == [omission]
    assert [
        (float(r["time_hours"]), r["value"] and float(r["value"]), r["ineligibility_reason"])
        for r in cells
        if r["unit"] == "RFU"
    ] == [
        (0, 47, "mapping_unconfirmed"),
        (1, "", "mapping_unconfirmed"),
        (2, 51, "mapping_unconfirmed"),
    ]


@pytest.mark.reference
def test_only_active_sources_with_unplaced_readings_withhold_a_maximum(previewing, client):
    run = create_run("Missing pH time")
    _import(client, previewing, run, "Time (h),pH (pH)\n0,6.8\n1,6.9\n2,7.1\n")
    columns = ["Time (h)", "Temp (°C)", "pH"]
    content = (",".join(columns) + "\n0,32,\n1,31,\n2,33,\n,,6.9\n").encode()
    staged = _staged(client, previewing, "missing.csv", content)
    layout = profile(columns, [HOURS, value(), value()])
    job_id = _promoted(client, previewing, staged, layout, "UTC", run)
    _ingest()
    job = client.get(f"/api/ingestions/{job_id}", headers=previewing).json()
    path = f"/api/data-sources/{job['data_source_id']}/change"

    def maximum():
        metric = _summary(client, previewing, run, "metric:ph:max")
        return metric["value"], metric["unavailable_reason"]

    assert maximum() == (None, "import_gap")
    _change(client, previewing, path, "remove")
    assert maximum() == (7.1, None)
    _change(client, previewing, path, "restore")
    assert maximum() == (None, "import_gap")


def _apply_glucose_layout(client, headers, mapping):
    response = client.patch(
        f"/api/metric-mappings/{mapping.id}",
        headers=keyed(headers),
        json={"measurement_type_code": "glucose", "unit_symbol": "mg/L", "confirm": True},
    )
    assert response.status_code == 200, response.text
    response = client.post(
        f"/api/ingestions/{mapping.data_source_id}/reprocess",
        headers=keyed(headers),
        json={"change_reason": "recalibration", "apply_mapping_to_layout": str(mapping.id)},
    )
    assert response.status_code == 202, response.text


def test_private_column_across_matching_layouts(requires_postgres, monkeypatch, tmp_path, client):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    adopt_default_units({"glucose": "g/L"})
    auth = ingest_session()
    headers = {"Authorization": auth}
    runs = [create_run(f"Reader {index}") for index in range(4)]
    column = "Detector 37 (mg/L)"

    def upload(index, name=column):
        return ingest(
            client, auth, f"reader{index}.csv", f"Time (h),{name}\n0,470\n1,510\n", runs[index]
        )

    first = upload(0)
    assert first["status"] == "completed", first
    upload(1)
    data = _data(client, headers, runs[0])
    (display,) = data["reported_variables"]
    assert display["values"] == [470, 510]
    assert display["unit"] == "mg/L" and display["variable_display_name"] == column
    assert display["descriptor"]["metric_id"] is None
    assert not data["variables"]
    archive = client.get(f"/api/runs/{runs[0]}/export?include=timeseries", headers=headers)
    with zipfile.ZipFile(io.BytesIO(archive.content)) as bundle:
        rows = list(csv.DictReader(io.StringIO(bundle.read("timeseries.csv").decode())))
    assert [float(row["value"]) for row in rows] == [470, 510]
    assert all(row["ineligibility_reason"] == "mapping_unconfirmed" for row in rows)
    _apply_glucose_layout(client, headers, mapping_for(runs[0], column))
    for _ in range(2):
        job = run_ingestion_worker()
        assert job and job.status == "completed"
    previous = client.get(
        f"/api/runs/{runs[0]}/superseded-snapshots/{first['id']}", headers=headers
    )
    assert previous.status_code == 200, previous.text
    snapshot = json.loads(gzip.decompress(previous.content))
    assert snapshot["column_name"] == column
    assert snapshot["measurement_type_id"] is None
    upload(2)
    upload(3, "Detector 37 (g/L)")
    for run in runs[:3]:
        assert _last(client, headers, run) == pytest.approx(0.51)
    assert _last(client, headers, runs[3]) is None


def test_withdrawn_sources_neither_receive_nor_supply_layout_choices(scientist, client):
    column = "Detector 37 (mg/L)"
    content = f"Time (h),{column}\n0,470\n1,510\n"
    owner, sibling, later = [create_run(name) for name in ("Owner", "Sibling", "Later")]
    owner_path = _import(client, scientist, owner, content)
    sibling_path = _import(client, scientist, sibling, content)
    _change(client, scientist, sibling_path, "remove")
    _apply_glucose_layout(client, scientist, mapping_for(owner, column))
    _ingest()
    assert _last(client, scientist, owner) == pytest.approx(0.51)
    _change(client, scientist, sibling_path, "restore")
    assert mapping_for(sibling, column).measurement_type_id is None

    _change(client, scientist, owner_path, "remove")
    _import(client, scientist, later, content)
    mapping = mapping_for(later, column)
    assert mapping.measurement_type_id is None
    assert "glucose" not in (mapping.candidates_json or [])


def test_unrecognised_reading_survives_ingestion(requires_postgres, monkeypatch, tmp_path, client):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    auth = ingest_session()
    run = create_run("Unassigned")
    job = ingest(client, auth, "reader.csv", "time (h),fluorimeter 2 (RFU)\n0,47\n", run)
    assert job["status"] == "completed", job
    (reading,) = _data(client, {"Authorization": auth}, run)["reported_variables"]
    assert reading["variable_display_name"] == "fluorimeter 2 (RFU)"
    assert reading["unit"] == "RFU" and reading["values"] == [47]
    workbook = client.post("/api/runs/export.xlsx", json=[run], headers={"Authorization": auth})
    assert workbook.status_code == 200, workbook.text
    book = load_workbook(io.BytesIO(workbook.content))
    row = list(book["Online tidy"].values)[1]
    assert (row[1], row[2], row[6], row[9]) == (
        "fluorimeter 2 (RFU)",
        "RFU",
        47,
        "mapping_unconfirmed",
    )


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (
            "well,OD,Reader 2 (RFU)\nA1,0.1,47\nB1,0.2,62\n",
            [
                ("A1", "OD", 0.1, None),
                ("A1", "Reader 2", 47, "RFU"),
                ("B1", "OD", 0.2, None),
                ("B1", "Reader 2", 62, "RFU"),
            ],
        ),
        ("sample_code,analyte,value,unit\nS-1,glucose,4.2,g/L\n", [("S-1", "glucose", 4.2, "g/L")]),
    ],
)
def test_endpoint_values_stay_on_the_source_sample(
    requires_postgres, monkeypatch, tmp_path, client, content, expected
):
    from tests.unit_resolution_support import reprocess_ingestion

    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    auth = ingest_session()
    headers = {"Authorization": auth}
    run = create_run("Endpoint samples")
    job = ingest(client, auth, "plate.csv", content, run, file_kind="assay")
    assert job["status"] == "completed", job

    def check():
        data = _data(client, headers, run)
        assert data["unified_time"] == data["variables"] == data["assay_results"] == []
        assert data["origin_ts_utc"] is None
        assert all(s["sample_time_hours"] is s["sample_ts_utc"] is None for s in data["samples"])
        assert [
            (r["sample_code"], r["name"], r["value"], r["unit"]) for r in data["endpoints"]
        ] == expected

    check()
    reprocess_ingestion(client, auth, job["data_source_id"])
    check()
    archive = client.get(f"/api/runs/{run}/export?include=assays", headers=headers)
    with zipfile.ZipFile(io.BytesIO(archive.content)) as bundle:
        endpoints = bundle.read("endpoints.csv")
        rows = list(csv.DictReader(io.StringIO(endpoints.decode())))
    assert [row["sample_code"] for row in rows] == [entry[0] for entry in expected]
    assert all(row["ineligibility_reason"] == "sample_time_missing" for row in rows)
    workspace = client.get("/api/workspace-export", headers=headers)
    assert workspace.status_code == 200, workspace.text
    path = tmp_path / "workspace.zip"
    path.write_bytes(workspace.content)
    report = verify_workspace_bundle(path)
    assert report.ok, report.errors
    with zipfile.ZipFile(path) as bundle:
        assert bundle.read(f"runs/{run}/endpoints.csv") == endpoints
    workbook = client.post("/api/runs/export.xlsx", json=[run], headers=headers)
    assert workbook.status_code == 200, workbook.text
    book = load_workbook(io.BytesIO(workbook.content))
    cells = list(book["Offline tidy"].values)[1:]
    assert sorted((row[8], row[1], row[6], row[2]) for row in cells) == sorted(expected)
    assert all(row[4] is row[11] is None and row[9] == "sample_time_missing" for row in cells)
