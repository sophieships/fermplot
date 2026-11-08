"""Reads built from timezone-naive record stamps answer them as UTC instants."""

from datetime import datetime, timedelta

import pytest

from tests.test_sample_commands import _sample
from tests.unit_resolution_support import create_run, keyed, prepare_ingest_env

pytestmark = pytest.mark.integration


def _utc(row: dict) -> bool:
    return all(
        datetime.fromisoformat(row[field]).utcoffset() == timedelta(0)
        for field in ("created_at", "updated_at")
    )


def test_sample_assay_and_phase_reads_carry_a_utc_offset(
    client, requires_postgres, monkeypatch, tmp_path
):
    headers = {"X-Api-Key": prepare_ingest_env(monkeypatch, tmp_path)}
    run_id = create_run("naive stamps")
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

    rows = [
        client.get(f"/api/samples/{sample_id}", headers=headers).json(),
        *client.get(f"/api/runs/{run_id}/samples", headers=headers).json()["samples"],
        *client.get(f"/api/samples/{sample_id}/assay-results", headers=headers).json()[
            "assay_results"
        ],
        *client.get(f"/api/runs/{run_id}/phases", headers=headers).json()["phases"],
    ]

    assert len(rows) == 4
    assert all(_utc(row) for row in rows), rows
