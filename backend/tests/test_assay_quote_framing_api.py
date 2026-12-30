"""Quoted cells in an uploaded assay CSV, read through the upload and run APIs."""

import pytest

from tests.unit_resolution_support import create_run, ingest, prepare_ingest_env

pytestmark = pytest.mark.integration

HEADER = "sample_code,sample_time_hours,analyte,value,unit,deviation_note\n"


def _results(client, auth, run_id):
    response = client.get(f"/api/runs/{run_id}/assay-results", headers={"Authorization": auth})
    assert response.status_code == 200, response.text
    return response.json()["assay_results"]


def test_assay_upload_refuses_a_note_whose_quote_never_closes(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    run_id = create_run("unterminated assay note")
    content = HEADER + (
        "S-1,0,glucose,20.0,g/L,on time\n"
        'S-2,8,glucose,12.5,g/L,"late draw\n'
        "S-3,16,glucose,6.1,g/L,on time\n"
    )

    job = ingest(client, auth, "unterminated.csv", content, run_id, file_kind="assay")

    assert (job["status"], job["error_code"]) == ("dead_letter", "assay_csv_invalid")
    assert job["safe_error_message"] == (
        "The record starting on row 3 has a quoted cell that never closes. "
        "Close or remove the quote and upload the file again."
    )
    assert _results(client, auth, run_id) == []


def test_assay_upload_refuses_a_note_whose_quote_closes_on_the_next_sample(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    run_id = create_run("absorbed assay sample")
    first = 'S-2,8,glucose,12.5,g/L,"late draw'
    second = 'S-3,16,glucose,6.1,g/L,"on time"\n'

    refused = ingest(
        client, auth, "absorbed.csv", f"{HEADER}{first}\n{second}", run_id, file_kind="assay"
    )

    assert (refused["status"], refused["error_code"]) == ("dead_letter", "assay_csv_invalid")
    assert refused["safe_error_message"] == (
        "The record starting on row 2 continues onto a later row and has a missing or "
        "misplaced quote. Correct the quotes and upload the file again."
    )
    assert _results(client, auth, run_id) == []

    corrected = ingest(
        client, auth, "corrected.csv", f'{HEADER}{first}"\n{second}', run_id, file_kind="assay"
    )

    assert corrected["status"] == "completed", corrected
    rows = _results(client, auth, run_id)
    assert {row["value_numeric"]: row["metadata"]["deviation_note"] for row in rows} == {
        12.5: "late draw",
        6.1: "on time",
    }


def test_assay_upload_keeps_multiline_and_escaped_quote_notes(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    run_id = create_run("quoted assay notes")
    content = HEADER + (
        'S-1,0,glucose,20.0,g/L,"late draw\nsecond syringe"\n'
        'S-2,8,glucose,12.5,g/L,"seen as ""cloudy"""\n'
        "S-3,16,glucose,6.1,g/L,on time\n"
    )

    job = ingest(client, auth, "quoted.csv", content, run_id, file_kind="assay")

    assert job["status"] == "completed", job
    rows = _results(client, auth, run_id)
    assert {row["value_numeric"]: row["metadata"]["deviation_note"] for row in rows} == {
        20.0: "late draw\nsecond syringe",
        12.5: 'seen as "cloudy"',
        6.1: "on time",
    }
