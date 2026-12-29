"""Orphaned curation actions: their history, their reversal and later reprocesses."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from app.db.database import SessionLocal
from app.models.domain import AuditLog, CurationAction, IngestionJob
from app.services.correction_service import CorrectionService
from app.workers.ingestion import IngestionWorker
from tests.test_curation_reprocess import (
    SOURCE_CSV,
    _ctx,
    _enqueue_reprocess,
    _mark_first_glucose_invalid,
    _measurement_for_source_cell,
    _remap_column,
    _replace_stored_source,
    _run_reprocess,
    _upload_and_ingest,
)
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    ingest_session,
    keyed,
)

WITHOUT_GLUCOSE_CSV = "Time (h),OD 600,pH\n0,0.10,7.0\n2,0.25,6.8\n"
WITHOUT_PH_CSV = "Time (h),Glucose (g/L),OD 600\n0,13.0,0.10\n2,15.0,0.25\n"
FIRST_ROW_ONLY_CSV = "Time (h),Glucose (g/L),OD 600,pH\n0,13.0,0.10,7.0\n"


def _glucose_quality(source_id: str, row_index: int = 0) -> str:
    with SessionLocal() as db:
        return _measurement_for_source_cell(
            db,
            source_id=source_id,
            column_name="Glucose (g/L)",
            row_index=row_index,
        ).quality


def _reprocess_with(
    source_id: str,
    content: str,
    filename: str = "curation-reprocess.csv",
) -> None:
    _replace_stored_source(source_id, content, filename)
    job_id = _enqueue_reprocess(source_id)
    completed = _run_reprocess()
    assert (completed.id, completed.status) == (job_id, "completed")


def _api_headers(monkeypatch) -> dict[str, str]:
    auth = ingest_session()
    return {"Authorization": auth}


def _history_entry(client, monkeypatch, run_id: str, action_id: str) -> dict:
    response = client.get(
        f"/api/runs/{run_id}/curation-actions",
        headers=_api_headers(monkeypatch),
    )
    assert response.status_code == 200, response.text
    return next(entry for entry in response.json()["actions"] if entry["id"] == action_id)


def _outcome(source_id: str, outcome: str, orphan_reason: str | None = None) -> dict:
    return {"data_source_id": source_id, "outcome": outcome, "orphan_reason": orphan_reason}


def _orphan_event(action_id: str) -> dict:
    """Return what the latest orphan event of the action recorded."""
    with SessionLocal() as db:
        return (
            db.query(AuditLog)
            .filter(
                AuditLog.after_json["event"].astext == "curation_orphaned",
                AuditLog.target_id == action_id,
            )
            .order_by(AuditLog.id.desc())
            .first()
            .after_json
        )


def _keyed_by_row_id(state: dict) -> dict:
    """Return a ledger state as actions stored it when a snapshot named a row id, not a cell."""
    return {
        "measurements": [
            {
                "id": str(uuid4()),
                "quality": snapshot["quality"],
                "value_numeric": snapshot["value_numeric"],
                "value_text": None,
                "value_json": None,
                "measurement_metadata": None,
                "measurement_type_id": snapshot["measurement_type_id"],
                "measurement_type_version": snapshot["measurement_type_version"],
            }
            for snapshot in state["measurements"]
        ]
    }


def _mark_invalid_keyed_by_row_id(source_id: str) -> str:
    with SessionLocal() as db:
        action = _mark_first_glucose_invalid(db, source_id)
        action.before_state = _keyed_by_row_id(action.before_state)
        action.after_state = _keyed_by_row_id(action.after_state)
        db.commit()
        return str(action.id)


@pytest.mark.integration
def test_replay_orphans_an_action_whose_after_state_names_no_cell_and_says_so(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    source_id = payload["data_source_id"]
    action_id = _mark_invalid_keyed_by_row_id(source_id)
    assert _glucose_quality(source_id) == "bad"

    _reprocess_with(source_id, SOURCE_CSV)

    entry = _history_entry(client, monkeypatch, payload["run_id"], action_id)
    assert (entry["status"], entry["replay_outcomes"]) == (
        "applied",
        [_outcome(source_id, "orphaned", "after_state_names_no_cell")],
    )
    event = _orphan_event(action_id)
    assert (event["orphan_reason"], event["rejected_identity"]) == (
        "after_state_names_no_cell",
        None,
    )
    assert _glucose_quality(source_id) == "good"

    response = _reverse(client, monkeypatch, action_id)
    assert response.status_code == 200, response.text
    assert response.json()["affected_count"] == 0
    assert _glucose_quality(source_id) == "good"
    with SessionLocal() as db:
        assert db.get_one(CurationAction, action_id).status == "reversed"


@pytest.mark.integration
def test_reversal_restores_the_point_of_an_action_whose_states_name_no_cell(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    source_id = payload["data_source_id"]
    action_id = _mark_invalid_keyed_by_row_id(source_id)

    response = _reverse(client, monkeypatch, action_id)

    assert response.status_code == 200, response.text
    assert response.json()["affected_count"] == 1
    assert _glucose_quality(source_id) == "good"
    with SessionLocal() as db:
        assert db.get_one(CurationAction, action_id).status == "reversed"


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
    assert (entry["status"], entry["replay_outcomes"]) == ("applied", [])

    _reprocess_with(source_id, WITHOUT_GLUCOSE_CSV)
    entry = _history_entry(client, monkeypatch, payload["run_id"], action_id)
    assert (entry["status"], entry["replay_outcomes"]) == (
        "applied",
        [_outcome(source_id, "orphaned", "target_missing")],
    )
    assert _orphan_event(action_id)["orphan_reason"] == "target_missing"

    _reprocess_with(source_id, SOURCE_CSV)
    entry = _history_entry(client, monkeypatch, payload["run_id"], action_id)
    assert (entry["status"], entry["replay_outcomes"]) == (
        "applied",
        [_outcome(source_id, "replayed")],
    )
    assert _glucose_quality(source_id) == marked_quality


@pytest.mark.integration
def test_reversed_orphan_stays_retired_when_its_row_returns(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    source_id = payload["data_source_id"]
    original_quality = _glucose_quality(source_id)
    with SessionLocal() as db:
        action_id = str(_mark_first_glucose_invalid(db, source_id).id)
        db.commit()
    _reprocess_with(source_id, WITHOUT_GLUCOSE_CSV)

    response = client.post(
        f"/api/curation/actions/{action_id}/reverse",
        json={"reason": "The glucose column was dropped", "change_reason": "data_curation"},
        headers=keyed(_api_headers(monkeypatch)),
    )
    assert response.status_code == 200, response.text
    assert (response.json()["affected_count"], response.json()["run_data_revisions"]) == (0, [])

    _reprocess_with(source_id, SOURCE_CSV)
    entry = _history_entry(client, monkeypatch, payload["run_id"], action_id)
    assert (entry["status"], entry["reversed_by_action_id"]) == ("reversed", response.json()["id"])
    assert _glucose_quality(source_id) == original_quality


def _reverse(client, monkeypatch, action_id: str):
    return client.post(
        f"/api/curation/actions/{action_id}/reverse",
        json={
            "reason": "The orphaned correction no longer applies",
            "change_reason": "data_curation",
        },
        headers=keyed(_api_headers(monkeypatch)),
    )


@pytest.mark.integration
def test_reversing_an_orphaned_remap_retires_it(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    source_id = payload["data_source_id"]
    remap_id = str(_remap_column(source_id, "The column is a temperature probe").id)
    _reprocess_with(source_id, SOURCE_CSV)
    entry = _history_entry(client, monkeypatch, payload["run_id"], remap_id)
    assert entry["replay_outcomes"] == [_outcome(source_id, "replayed")]
    _reprocess_with(source_id, WITHOUT_PH_CSV)
    entry = _history_entry(client, monkeypatch, payload["run_id"], remap_id)
    assert (entry["status"], entry["replay_outcomes"]) == (
        "applied",
        [_outcome(source_id, "orphaned", "target_missing")],
    )

    response = _reverse(client, monkeypatch, remap_id)
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    with SessionLocal() as db:
        job = db.get_one(IngestionJob, response.json()["result"]["id"])
        assert job.status == "completed", job.error_detail

    entry = _history_entry(client, monkeypatch, payload["run_id"], remap_id)
    assert entry["status"] == "reversed"
    assert entry["reversed_by_action_id"] is not None


@pytest.mark.integration
def test_reversing_a_multi_source_orphan_restores_the_other_source(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    source_a = _upload_and_ingest(client, monkeypatch, tmp_path, filename="source-a.csv")
    source_b = _upload_and_ingest(client, monkeypatch, tmp_path, filename="source-b.csv")
    original_quality = _glucose_quality(source_b["data_source_id"], row_index=1)
    with SessionLocal() as db:
        targets = [
            _measurement_for_source_cell(
                db,
                source_id=source["data_source_id"],
                column_name="Glucose (g/L)",
                row_index=row_index,
            ).cell
            for source, row_index in ((source_a, 0), (source_b, 1))
        ]
        action_id = str(
            CorrectionService(db, workspace_id=INGEST_WORKSPACE_ID)
            .mark_invalid(targets, ctx=_ctx(), reason="Two source probes failed")
            .id
        )
        db.commit()
    _reprocess_with(source_a["data_source_id"], WITHOUT_GLUCOSE_CSV, filename="source-a.csv")
    assert _glucose_quality(source_b["data_source_id"], row_index=1) != original_quality

    response = _reverse(client, monkeypatch, action_id)
    assert response.status_code == 200, response.text
    assert response.json()["affected_count"] == 1
    assert _glucose_quality(source_b["data_source_id"], row_index=1) == original_quality
    with SessionLocal() as db:
        assert db.get_one(CurationAction, action_id).status == "reversed"


@pytest.mark.integration
def test_each_source_shows_its_outcome_and_a_reversal_restores_only_where_it_replayed(
    requires_postgres,
    client,
    monkeypatch,
    tmp_path: Path,
):
    source_a = _upload_and_ingest(client, monkeypatch, tmp_path, filename="source-a.csv")
    source_b = _upload_and_ingest(client, monkeypatch, tmp_path, filename="source-b.csv")
    a_id, b_id = source_a["data_source_id"], source_b["data_source_id"]
    with SessionLocal() as db:
        cells = [
            _measurement_for_source_cell(
                db, source_id=source_id, column_name="Glucose (g/L)", row_index=row_index
            ).cell
            for source_id, row_index in ((a_id, 0), (b_id, 0), (b_id, 1))
        ]
        action_id = str(
            CorrectionService(db, workspace_id=INGEST_WORKSPACE_ID)
            .mark_invalid(cells, ctx=_ctx(), reason="Three probe readings failed")
            .id
        )
        db.commit()
    _reprocess_with(a_id, SOURCE_CSV, filename="source-a.csv")
    _reprocess_with(b_id, FIRST_ROW_ONLY_CSV, filename="source-b.csv")
    with SessionLocal() as db:
        CorrectionService(db, workspace_id=INGEST_WORKSPACE_ID).mark_suspect(
            cells[1:2], ctx=_ctx(), reason="Reviewed after the reprocess"
        )
        db.commit()

    entry = _history_entry(client, monkeypatch, source_a["run_id"], action_id)
    assert entry["replay_outcomes"] == sorted(
        [_outcome(a_id, "replayed"), _outcome(b_id, "orphaned", "target_missing")],
        key=lambda outcome: outcome["data_source_id"],
    )
    assert (_glucose_quality(a_id), _glucose_quality(b_id)) == ("bad", "suspect")

    response = _reverse(client, monkeypatch, action_id)

    assert response.status_code == 200, response.text
    assert response.json()["affected_count"] == 1
    assert (_glucose_quality(a_id), _glucose_quality(b_id)) == ("good", "suspect")
