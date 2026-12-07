"""Assay repeat intake through the upload and manual command APIs."""

import pytest

from app.kernel.wire import REPLAYED_HEADER
from tests.unit_resolution_support import create_run, ingest, keyed, prepare_ingest_env

pytestmark = pytest.mark.integration


def _create_sample(client, headers, run_id, code, time):
    response = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": code, "sample_time_hours": time},
        headers=keyed(headers),
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


@pytest.mark.parametrize(
    ("columns", "first", "second", "expected"),
    [
        ("aliquot,injection", "A,I1", "A,I2", [("A", "I1", None), ("A", "I2", None)]),
        ("repeat", "1", "2", [(None, None, 1), (None, None, 2)]),
    ],
)
def test_assay_upload_stores_repeats_in_one_sample_and_acquisition(
    requires_postgres, client, monkeypatch, tmp_path, columns, first, second, expected
):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    run_id = create_run("assay repeat upload")
    content = (
        f"sample_code,sample_time_hours,analyte,value,unit,method,{columns}\n"
        f"S10,10,glucose,5.0,g/L,HPLC,{first}\nS10,10,glucose,5.4,g/L,HPLC,{second}\n"
    )
    job = ingest(client, api_key, "repeat.csv", content, run_id, file_kind="assay")
    assert job["status"] == "completed", job
    response = client.get(f"/api/runs/{run_id}/assay-results", headers={"X-Api-Key": api_key})
    assert response.status_code == 200, response.text
    rows = sorted(response.json()["assay_results"], key=lambda row: row["value_numeric"])
    assert [r["value_numeric"] for r in rows] == [5.0, 5.4]
    assert [(r["aliquot"], r["injection"], r["repeat_ordinal"]) for r in rows] == expected
    assert rows[0]["sample_id"] == rows[1]["sample_id"]
    assert rows[0]["acquisition_id"] == rows[1]["acquisition_id"] is not None
    assert rows[0]["observation_origin"] != rows[1]["observation_origin"]


def test_assay_upload_refuses_a_byte_identical_row(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    run_id = create_run("duplicate assay row")
    row = "S10,10,glucose,5.0,g/L,A,I1,1\n"
    content = (
        "sample_code,sample_time_hours,analyte,value,unit,aliquot,injection,repeat\n" + row * 2
    )
    job = ingest(client, api_key, "duplicate.csv", content, run_id, file_kind="assay")
    assert (job["status"], job["error_code"]) == ("dead_letter", "assay_duplicate_result")
    assert job["safe_error_message"] == (
        "Rows 2 and 3 repeat glucose for sample S10. "
        "Shared repeat fields are aliquot 'A', injection 'I1', repeat 1."
    )
    response = client.get(f"/api/runs/{run_id}/assay-results", headers={"X-Api-Key": api_key})
    assert response.json()["assay_results"] == []


def test_assay_upload_names_the_invalid_repeat_cell(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    run_id = create_run("invalid assay repeat")
    content = "sample_code,sample_time_hours,analyte,value,unit,repeat\nS10,10,glucose,5,g/L,1.5\n"

    job = ingest(client, api_key, "invalid-repeat.csv", content, run_id, file_kind="assay")

    assert (job["status"], job["error_code"]) == ("dead_letter", "assay_csv_invalid")
    assert (
        job["safe_error_message"] == "Row 2: repeat '1.5' must be an integer from 1 to 2147483647."
    )


def test_assay_upload_admits_blank_repeat_labels(requires_postgres, client, monkeypatch, tmp_path):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    run_id = create_run("blank assay repeat fields")
    content = (
        "sample_code,sample_time_hours,analyte,value,unit,aliquot,injection,repeat\n"
        "S10,10,glucose,5.0,g/L,,,\n"
    )

    job = ingest(client, api_key, "blank-labels.csv", content, run_id, file_kind="assay")

    assert job["status"] == "completed", job
    response = client.get(f"/api/runs/{run_id}/assay-results", headers={"X-Api-Key": api_key})
    assert response.status_code == 200, response.text
    (row,) = response.json()["assay_results"]
    assert (row["value_numeric"], row["aliquot"], row["injection"], row["repeat_ordinal"]) == (
        5.0,
        None,
        None,
        None,
    )


def test_manual_assays_and_explicit_repeats_share_the_run_metric_method_set(
    requires_postgres, client, monkeypatch, tmp_path
):
    headers = {"X-Api-Key": prepare_ingest_env(monkeypatch, tmp_path)}
    run_id = create_run("manual repeat set")
    sample_id = _create_sample(client, headers, run_id, "S10", 10)
    next_sample_id = _create_sample(client, headers, run_id, "S11", 11)
    body = {"measurement_type_code": "glucose", "unit_symbol": "g/L", "method": "HPLC"}
    path = f"/api/samples/{sample_id}/assay-results"
    first = client.post(path, json={**body, "value_numeric": 5.0}, headers=keyed(headers))
    assert first.status_code == 201, first.text
    key = keyed(headers)
    repeat = {**body, "method": " hplc ", "value_numeric": 5.4, "add_repeat": True}
    added = client.post(path, json=repeat, headers=key)
    assert added.status_code == 201, added.text
    replay = client.post(path, json=repeat, headers=key)
    assert replay.headers[REPLAYED_HEADER] == "true"
    later = client.post(
        f"/api/samples/{next_sample_id}/assay-results",
        json={**body, "value_numeric": 4.8},
        headers=keyed(headers),
    )
    assert later.status_code == 201, later.text

    rows = client.get(f"/api/runs/{run_id}/assay-results", headers=headers).json()["assay_results"]
    assert sorted((r["value_numeric"], r["repeat_ordinal"]) for r in rows) == [
        (4.8, 1),
        (5.0, 1),
        (5.4, 2),
    ]
    assert len({r["observation_origin"]["entry_id"] for r in rows}) == 3
    acquisition = client.get(f"/api/runs/{run_id}/acquisitions", headers=headers)
    assert acquisition.status_code == 200, acquisition.text
    (record,) = acquisition.json()["acquisitions"]
    assert {r["acquisition_id"] for r in rows} == {record["id"]}
    assert record["native_origin"]["assay_set"]["method"] == "hplc"
