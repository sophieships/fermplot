"""Sample storage facts through the sample commands and assay ingestion."""

import pytest

from tests.unit_resolution_support import create_run, ingest, keyed, prepare_ingest_env

pytestmark = pytest.mark.integration


@pytest.fixture
def headers(requires_postgres, monkeypatch, tmp_path):
    return {"Authorization": prepare_ingest_env(monkeypatch, tmp_path)}


def _sample(client, headers, run_id, code, storage):
    response = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": code, "sample_time_hours": 2, "storage_condition": storage},
        headers=keyed(headers),
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def test_storage_labels_and_temperatures_are_sample_facts_with_correction_history(client, headers):
    run_id = create_run("Sample storage")
    label = {"label": "room temperature"}
    preset = {"temperature_c": 4.0, "origin": "lab_preset"}
    measured = {"temperature_c": 4.2, "origin": "measured"}
    samples = {
        _sample(client, headers, run_id, code, storage): storage
        for code, storage in (("S-label", label), ("S-preset", preset), ("S-measured", measured))
    }
    listed = client.get(f"/api/runs/{run_id}/samples", headers=headers)
    assert listed.status_code == 200, listed.text
    assert {
        sample["id"]: sample["storage_condition"] for sample in listed.json()["samples"]
    } == samples
    label_id = next(sample_id for sample_id, storage in samples.items() if storage == label)
    sample_url = f"/api/samples/{label_id}"
    assert client.get(sample_url, headers=headers).json()["storage_condition"] == label

    corrections = f"{sample_url}/corrections"
    change = client.post(
        corrections,
        json={"reason": "Recovered thermometer log", "storage_condition": measured},
        headers=keyed(headers),
    )
    assert change.status_code == 200, change.text
    assert client.get(sample_url, headers=headers).json()["storage_condition"] == measured
    cleared = client.post(
        corrections,
        json={"reason": "Log belongs to another sample", "storage_condition": None},
        headers=keyed(headers),
    )
    assert cleared.status_code == 200, cleared.text
    assert "storage_condition" not in client.get(sample_url, headers=headers).json()
    first, second = client.get(corrections, headers=headers).json()["corrections"]
    assert first["reason"] == "Recovered thermometer log"
    assert (first["before"], first["after"]) == (
        {"storage_condition": label},
        {"storage_condition": measured},
    )
    assert (second["before"], second["after"]) == (
        {"storage_condition": measured},
        {"storage_condition": None},
    )


def test_a_sample_cannot_declare_both_a_label_and_a_temperature(client, headers):
    run_id = create_run("Ambiguous storage")
    url = f"/api/runs/{run_id}/samples"
    response = client.post(
        url,
        json={
            "sample_code": "S-1",
            "sample_time_hours": 2,
            "storage_condition": {
                "label": "room temperature",
                "temperature_c": 22,
                "origin": "measured",
            },
        },
        headers=keyed(headers),
    )
    assert response.status_code == 422, response.text
    assert client.get(url, headers=headers).json()["samples"] == []


def test_assay_csv_records_storage_as_a_label_or_a_temperature(client, headers):
    run_id = create_run("Assay CSV storage")
    detail = ingest(
        client,
        headers["Authorization"],
        "storage.csv",
        "sample_code,sample_time_hours,analyte,value,unit,sample_storage,sample_storage_origin\n"
        "S-label,2,glucose,3,g/L,room temperature,\n"
        "S-cold,3,glucose,4,g/L,4.2,measured\n",
        run_id,
        file_kind="assay",
    )
    assert detail["status"] == "completed", detail
    read = client.get(f"/api/runs/{run_id}/samples", headers=headers)
    assert {row["sample_code"]: row["storage_condition"] for row in read.json()["samples"]} == {
        "S-label": {"label": "room temperature"},
        "S-cold": {"temperature_c": 4.2, "origin": "measured"},
    }
