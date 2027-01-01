"""Exercise source changes through the import and review APIs."""

import pytest

from tests.unit_resolution_support import ingest, ingest_session, prepare_ingest_env

CSV = "Timestamp,pH\n2026-07-01T07:00:00Z,6.8\n2026-07-01T08:00:00Z,6.9\n"


@pytest.fixture
def scientist(requires_postgres, monkeypatch, tmp_path):
    prepare_ingest_env(monkeypatch, tmp_path)
    return {"Authorization": ingest_session("scientist")}


def _review(client, headers, path, action="remove", **fields):
    body = {"action": action, **fields}
    response = client.post(path + "/preview", json=body, headers=headers)
    assert response.status_code == 200, response.text
    return {
        **body,
        "review": response.json()["review"],
        "change_reason": "correction",
    }, response.json()["impact"]


def _confirm(client, headers, path, body):
    response = client.post(path, headers=headers, json=body)
    assert response.status_code == 200, response.text
    return response


def _import(client, headers, run_id, csv=CSV, kind="timeseries", name="daily.csv"):
    job = ingest(client, headers["Authorization"], name, csv, run_id, file_kind=kind)
    assert job["status"] == "completed", job
    return f"/api/data-sources/{job['data_source_id']}/change"
