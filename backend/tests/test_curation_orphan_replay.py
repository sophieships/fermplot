"""Curation history after a reprocess that orphans, then restores, an action's targets."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from app.api.endpoints import upload as upload_endpoint
from app.db.database import SessionLocal
from tests.test_curation_reprocess import (
    SOURCE_CSV,
    _enqueue_reprocess,
    _mark_first_glucose_invalid,
    _measurement_for_source_cell,
    _run_reprocess,
    _upload_and_ingest,
)
from tests.unit_resolution_support import authorize_ingest_api_key, keyed

WITHOUT_GLUCOSE_CSV = "Time (h),OD 600,pH\n0,0.10,7.0\n2,0.25,6.8\n"


def _first_glucose_quality(source_id: str) -> str:
    with SessionLocal() as db:
        return _measurement_for_source_cell(
            db,
            source_id=source_id,
            column_name="Glucose (g/L)",
            row_index=0,
        ).quality


def _reprocess_with(source_id: str, content: str) -> None:
    upload_endpoint.resolve_upload_path(f"{source_id}/curation-reprocess.csv").write_text(content)
    job_id = _enqueue_reprocess(source_id)
    completed = _run_reprocess()
    assert (completed.id, completed.status) == (job_id, "completed")


def _api_headers(monkeypatch) -> dict[str, str]:
    api_key = f"curation-history-{uuid4()}"
    authorize_ingest_api_key(monkeypatch, api_key)
    return {"X-Api-Key": api_key}


def _history_entry(client, monkeypatch, run_id: str, action_id: str) -> dict:
    response = client.get(
        f"/api/runs/{run_id}/curation-actions",
        headers=_api_headers(monkeypatch),
    )
    assert response.status_code == 200, response.text
    return next(entry for entry in response.json()["actions"] if entry["id"] == action_id)


@pytest.mark.integration
def test_orphaned_action_stays_applied_shows_orphaned_and_replays_when_its_row_returns(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    source_id = payload["data_source_id"]
    with SessionLocal() as db:
        action = _mark_first_glucose_invalid(db, source_id)
        action_id = str(action.id)
        marked_quality = action.after_state["measurements"][0]["quality"]
        db.commit()

    entry = _history_entry(client, monkeypatch, payload["run_id"], action_id)
    assert (entry["status"], entry["replay_outcome"]) == ("applied", None)

    _reprocess_with(source_id, WITHOUT_GLUCOSE_CSV)
    entry = _history_entry(client, monkeypatch, payload["run_id"], action_id)
    assert (entry["status"], entry["replay_outcome"]) == ("applied", "orphaned")

    _reprocess_with(source_id, SOURCE_CSV)
    entry = _history_entry(client, monkeypatch, payload["run_id"], action_id)
    assert (entry["status"], entry["replay_outcome"]) == ("applied", "replayed")
    assert _first_glucose_quality(source_id) == marked_quality


@pytest.mark.integration
def test_reversed_orphan_stays_retired_when_its_row_returns(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    source_id = payload["data_source_id"]
    original_quality = _first_glucose_quality(source_id)
    with SessionLocal() as db:
        action_id = str(_mark_first_glucose_invalid(db, source_id).id)
        db.commit()
    _reprocess_with(source_id, WITHOUT_GLUCOSE_CSV)

    response = client.post(
        f"/api/curation/actions/{action_id}/reverse",
        json={"reason": "The glucose column was dropped"},
        headers=keyed(_api_headers(monkeypatch)),
    )
    assert response.status_code == 200, response.text
    assert (response.json()["affected_count"], response.json()["run_data_revisions"]) == (0, [])

    _reprocess_with(source_id, SOURCE_CSV)
    entry = _history_entry(client, monkeypatch, payload["run_id"], action_id)
    assert (entry["status"], entry["reversed_by_action_id"]) == ("reversed", response.json()["id"])
    assert _first_glucose_quality(source_id) == original_quality
