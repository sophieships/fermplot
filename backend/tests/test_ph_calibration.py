"""Inline pH calibration declarations, history and advisory evidence."""

import csv
import io
import json
import zipfile

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import AuditLog
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    ingest,
    keyed,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def run_probe(requires_postgres, monkeypatch, tmp_path, client):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units({"ph": "pH"})
    run_id = create_run("pH buffer evidence")
    job = ingest(client, api_key, "probe.csv", "Time (h),pH (pH)\n0,11.2\n1,9.8\n2,10.01\n", run_id)
    assert job["status"] == "completed", job
    return f"/api/runs/{run_id}", {"X-Api-Key": api_key}, run_id


def _series(client, url, headers):
    response = client.get(
        f"{url}/data",
        params={"series_representation": "acquisition-v1", "quality": "good"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["quality_exclusions"] == []
    assert len(payload["variables"]) == 1, payload
    (series,) = payload["variables"]
    return series


def _export(client, url, headers):
    response = client.get(f"{url}/export", params={"include": "timeseries"}, headers=headers)
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        return list(csv.DictReader(io.StringIO(archive.read("timeseries.csv").decode())))


@pytest.mark.core
def test_run_calibration_marks_only_outside_ph_readings(client, run_probe):
    url, headers, _ = run_probe
    calibration = f"{url}/ph-calibration"
    assert client.get(calibration, headers=headers).json() == {"buffers": None}
    assert "reading_notes" not in _series(client, url, headers)
    assert all(not row["reading_notes"] for row in _export(client, url, headers))

    declaration = {"buffers": ["10.01", "4.01", "7.00"]}
    response = client.put(calibration, json=declaration, headers=keyed(headers))
    assert response.status_code == 200, response.text
    read = client.get(calibration, headers=headers)
    assert read.status_code == 200, read.text
    assert read.json()["buffers"] == ["4.01", "7.00", "10.01"]

    series = _series(client, url, headers)
    note = {"code": "outside_calibrated_span", "lower_ph": "4.01", "upper_ph": "10.01"}
    assert series["values"] == [11.2, 9.8, 10.01]
    assert series["qualities"] == ["good", "good", "good"]
    assert series["reading_notes"] == {"0": [note]}

    outside, inside, boundary = _export(client, url, headers)
    assert (outside["value"], outside["quality"], outside["ineligibility_reason"]) == (
        "11.2",
        "good",
        "",
    )
    assert json.loads(outside["reading_notes"]) == [note]
    assert (inside["value"], boundary["value"]) == ("9.8", "10.01")
    assert inside["reading_notes"] == boundary["reading_notes"] == ""


def test_calibration_replacement_updates_series_and_records_audit_history(client, run_probe):
    url, headers, run_id = run_probe
    calibration = f"{url}/ph-calibration"
    request_headers = keyed(headers)
    initial = {"buffers": ["4.01", "10.01"]}
    replacement = {"buffers": ["4.01", "12.00"]}
    first = client.put(calibration, json=initial, headers=request_headers)
    replay = client.put(calibration, json=initial, headers=request_headers)
    change = client.put(calibration, json=replacement, headers=keyed(headers))
    assert first.status_code == replay.status_code == change.status_code == 200
    assert replay.headers["Command-Replayed"] == "true"
    assert (
        int(change.json()["result"]["data_revision"])
        == int(first.json()["result"]["data_revision"]) + 1
    )
    assert "reading_notes" not in _series(client, url, headers)

    with SessionLocal() as db:
        entries = db.scalars(
            select(AuditLog).where(AuditLog.target_type == "run", AuditLog.target_id == run_id)
        ).all()
    changes = [row for row in entries if "ph_calibration_buffers" in (row.after_json or {})]
    assert len(changes) == 2
    assert any(
        (row.before_json or {}).get("ph_calibration_buffers") == initial["buffers"]
        and (row.after_json or {}).get("ph_calibration_buffers") == replacement["buffers"]
        and str(row.receipt_id) == change.json()["receipt_id"]
        for row in changes
    )


@pytest.mark.parametrize("buffers", [["7.00"], ["7.0", "7.00"], ["NaN", "7.00"]])
def test_calibration_requires_finite_buffers_that_bracket_a_span(client, run_probe, buffers):
    url, headers, _ = run_probe
    calibration = f"{url}/ph-calibration"
    response = client.put(calibration, json={"buffers": buffers}, headers=keyed(headers))
    assert response.status_code == 422, response.text
    assert client.get(calibration, headers=headers).json() == {"buffers": None}
