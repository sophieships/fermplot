"""Sample, assay result and process phase record stamps answer the instant they were written at."""

from contextlib import contextmanager
from datetime import datetime, timedelta

import pytest
from sqlalchemy import event, text

from app.db.database import engine
from tests.test_sample_commands import _sample
from tests.unit_resolution_support import create_run, keyed, prepare_ingest_env

pytestmark = pytest.mark.integration

KOLKATA = timedelta(hours=5, minutes=30)


@contextmanager
def _session_zone(zone: str):
    def start_in_zone(_dialect, _record, _args, parameters):
        parameters["options"] = f"-c timezone={zone}"

    engine.dispose()
    event.listen(engine, "do_connect", start_in_zone)
    try:
        yield
    finally:
        event.remove(engine, "do_connect", start_in_zone)
        engine.dispose()


def _database_clock() -> datetime:
    with engine.connect() as connection:
        return connection.execute(text("SELECT clock_timestamp()")).scalar_one()


def _write_records(client, headers, run_id: str) -> str:
    sample_id = _sample(client, headers, run_id)
    assay = client.post(
        f"/api/samples/{sample_id}/assay-results",
        json={"measurement_type_code": "glucose", "unit_symbol": "g/L", "value_numeric": 1},
        headers=keyed(headers),
    )
    assert assay.status_code == 201, assay.text
    phase = client.post(
        f"/api/runs/{run_id}/phases",
        json={"phase_type": "production", "start_time_hours": 1},
        headers=keyed(headers),
    )
    assert phase.status_code == 201, phase.text
    return sample_id


def _stamps(client, headers, run_id: str, sample_id: str) -> dict:
    reads = {
        "sample": [client.get(f"/api/samples/{sample_id}", headers=headers).json()],
        "run samples": client.get(f"/api/runs/{run_id}/samples", headers=headers).json()["samples"],
        "assay results": client.get(
            f"/api/samples/{sample_id}/assay-results", headers=headers
        ).json()["assay_results"],
        "phases": client.get(f"/api/runs/{run_id}/phases", headers=headers).json()["phases"],
    }
    return {
        (read, row["id"], field): datetime.fromisoformat(row[field])
        for read, rows in reads.items()
        for row in rows
        for field in ("created_at", "updated_at")
    }


def test_an_assay_result_answers_the_utc_instant_it_was_created_at(
    client, requires_postgres, monkeypatch, tmp_path
):
    headers = {"X-Api-Key": prepare_ingest_env(monkeypatch, tmp_path)}
    run_id = create_run("assay stamp")
    sample_id = _sample(client, headers, run_id)
    before = _database_clock()
    created = client.post(
        f"/api/samples/{sample_id}/assay-results",
        json={"measurement_type_code": "glucose", "unit_symbol": "g/L", "value_numeric": 1},
        headers=keyed(headers),
    )
    after = _database_clock()
    assert created.status_code == 201, created.text

    with _session_zone("UTC"):
        [result] = client.get(f"/api/samples/{sample_id}/assay-results", headers=headers).json()[
            "assay_results"
        ]

    created_at = datetime.fromisoformat(result["created_at"])
    assert created_at.utcoffset() == timedelta(0), result["created_at"]
    assert before <= created_at <= after


def test_records_written_and_read_in_a_non_utc_session_zone_keep_their_instant(
    client, requires_postgres, monkeypatch, tmp_path
):
    headers = {"X-Api-Key": prepare_ingest_env(monkeypatch, tmp_path)}
    run_id = create_run("zoned stamps")
    with _session_zone("Asia/Kolkata"):
        before = _database_clock()
        sample_id = _write_records(client, headers, run_id)
        after = _database_clock()
        in_kolkata = _stamps(client, headers, run_id, sample_id)
    with _session_zone("UTC"):
        in_utc = _stamps(client, headers, run_id, sample_id)

    assert len(in_kolkata) == 8
    assert in_kolkata == in_utc
    assert {stamp.utcoffset() for stamp in in_kolkata.values()} == {KOLKATA}
    assert {stamp.utcoffset() for stamp in in_utc.values()} == {timedelta(0)}
    assert all(before <= stamp <= after for stamp in in_utc.values()), in_utc
