"""Integration coverage for mandatory change_reason on run, curation, and reprocess mutations."""

from __future__ import annotations

import io
from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import AuditLog, CurationAction, IngestionJob, Run
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import (
    create_run,
    ingest,
    keyed,
    mapping_for,
    prepare_ingest_env,
    seen_channel,
)

pytestmark = pytest.mark.integration

SAMPLE_CSV = "Time (h),Glucose (g/L),pH\n0,13.0,7.0\n2,15.0,6.8\n"


def _run_worker() -> IngestionJob | CurationAction:
    with SessionLocal() as db:
        result = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        assert result is not None and result.status in {"completed", "applied"}, result
        return result


def _seed_ingested_run(client, monkeypatch, tmp_path):
    """Upload a CSV without change_reason and return run, source, mapping, event, phase, point."""
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    upload = client.post(
        "/api/upload",
        data={"timezone": "UTC"},
        files={"file": ("initial.csv", io.BytesIO(SAMPLE_CSV.encode()), "text/csv")},
        headers=keyed(headers),
    )
    assert upload.status_code == 202, upload.text
    _run_worker()
    payload = upload.json()
    run_id = payload["run_id"]
    source_id = payload["data_source_id"]

    event = client.post(
        f"/api/runs/{run_id}/events",
        json={"event_type": "induction", "event_time_hours": 1.0},
        headers=keyed(headers),
    )
    assert event.status_code == 201, event.text
    event_id = event.json()["result"]["id"]

    phase = client.post(
        f"/api/runs/{run_id}/phases",
        json={"phase_type": "production", "start_time_hours": 0.0},
        headers=keyed(headers),
    )
    assert phase.status_code == 201, phase.text
    phase_id = phase.json()["result"]["id"]

    mapping = mapping_for(run_id, "pH")
    point = {"data_source_id": source_id, "column_name": "Glucose (g/L)", "row_index": 0}
    seen = seen_channel(source_id, "Glucose (g/L)")
    return {
        "headers": headers,
        "run_id": run_id,
        "source_id": source_id,
        "event_id": event_id,
        "phase_id": phase_id,
        "mapping_id": str(mapping.id),
        "point": point,
        "seen": seen,
    }


def _if_match(client, headers: dict[str, str], run_id: str) -> str:
    revision = client.get(f"/api/runs/{run_id}", headers=headers).json()["data_revision"]
    return f'"run:{run_id}:{revision}"'


def _audits_for_receipt(receipt_id: str) -> list[AuditLog]:
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(AuditLog)
                .where(AuditLog.receipt_id == UUID(receipt_id))
                .order_by(AuditLog.id)
            ).all()
        )


def test_initial_creation_and_upload_succeed_without_change_reason(
    requires_postgres, client, monkeypatch, tmp_path
):
    """Initial file upload and event/phase creation do not require change_reason."""
    seeded = _seed_ingested_run(client, monkeypatch, tmp_path)
    with SessionLocal() as db:
        run = db.get_one(Run, UUID(seeded["run_id"]))
        assert run.status == "completed"


def test_missing_or_invalid_change_reason_rejected_across_runs_curation_and_reprocess(
    requires_postgres, client, monkeypatch, tmp_path
):
    """Every converted mutation rejects missing change_reason and 'other' without note (422)."""
    s = _seed_ingested_run(client, monkeypatch, tmp_path)
    headers = s["headers"]
    run_id, source_id = s["run_id"], s["source_id"]
    etag = _if_match(client, headers, run_id)

    applied = client.post(
        "/api/curation/measurements/mark-suspect",
        json={"points": [s["point"]], "reason": "Seed", "change_reason": "data_curation"},
        headers=keyed(headers),
    )
    assert applied.status_code == 200, applied.text
    action_id = applied.json()["id"]

    body_cases = [
        ("PATCH", f"/api/runs/{run_id}", {"name": "Renamed"}, {}),
        ("PUT", f"/api/runs/{run_id}/phases/{s['phase_id']}", {"description": "Edit"}, {}),
        (
            "PATCH",
            f"/api/runs/{run_id}/events/{s['event_id']}",
            {"event_kind": "transfer"},
            {"If-Match": etag},
        ),
        (
            "PUT",
            f"/api/runs/{run_id}/operation-mode",
            {"operation_mode": "fed_batch"},
            {"If-Match": etag},
        ),
        (
            "POST",
            "/api/curation/measurements/deviation-note",
            {"points": [s["point"]], "note": "Check"},
            {},
        ),
        (
            "POST",
            "/api/curation/measurements/edit-value",
            {"point": s["point"], **s["seen"], "value_numeric": 12.5, "reason": "Typo"},
            {},
        ),
        (
            "POST",
            f"/api/curation/metric-mappings/{s['mapping_id']}/remap",
            {"measurement_type_code": "temperature", "reason": "Swap"},
            {},
        ),
        (
            "POST",
            f"/api/curation/data-sources/{source_id}/columns/remap-metric",
            {"column_name": "pH", "measurement_type_code": "temperature", "reason": "Swap"},
            {},
        ),
        ("POST", f"/api/curation/actions/{action_id}/reverse", {"reason": "Undo"}, {}),
        ("POST", f"/api/ingestions/{source_id}/reprocess", {}, {}),
    ]

    for method, path, base_body, extra_headers in body_cases:
        missing = client.request(
            method, path, json=base_body, headers=keyed({**headers, **extra_headers})
        )
        assert missing.status_code == 422, (method, path, missing.text)

        other_without_note = client.request(
            method,
            path,
            json={**base_body, "change_reason": "other"},
            headers=keyed({**headers, **extra_headers}),
        )
        assert other_without_note.status_code == 422, (method, path, other_without_note.text)

        other_blank_note = client.request(
            method,
            path,
            json={**base_body, "change_reason": "other", "change_reason_note": "   "},
            headers=keyed({**headers, **extra_headers}),
        )
        assert other_blank_note.status_code == 422, (method, path, other_blank_note.text)

    for params in (
        {},
        {"change_reason": "other"},
        {"change_reason": "other", "change_reason_note": " "},
    ):
        refused_delete = client.delete(f"/api/runs/{run_id}", params=params, headers=keyed(headers))
        assert refused_delete.status_code == 422, (params, refused_delete.text)


def test_quality_writes_refuse_only_for_missing_or_incomplete_change_reason(
    requires_postgres, client, monkeypatch, tmp_path
):
    """Each quality write names change_reason in its 422 and succeeds once a valid one is sent."""
    s = _seed_ingested_run(client, monkeypatch, tmp_path)
    body = {"points": [s["point"]], "reason": "Probe bubble"}
    note_required = (
        ["body"],
        "Value error, change_reason_note is required when change_reason is 'other'",
    )
    refusals = [
        ({}, (["body", "change_reason"], "Field required")),
        ({"change_reason": "other"}, note_required),
        ({"change_reason": "other", "change_reason_note": "   "}, note_required),
    ]

    for action in ("mark-suspect", "mark-invalid", "restore-quality"):
        path = f"/api/curation/measurements/{action}"
        for change, expected in refusals:
            refused = client.post(path, json={**body, **change}, headers=keyed(s["headers"]))
            assert refused.status_code == 422, (action, change, refused.text)
            errors = [(error["loc"], error["msg"]) for error in refused.json()["detail"]]
            assert errors == [expected], (action, change)

        accepted = client.post(
            path, json={**body, "change_reason": "data_curation"}, headers=keyed(s["headers"])
        )
        assert accepted.status_code == 200, (action, accepted.text)


def test_valid_change_reason_persists_to_audit_logs_for_runs_and_curation(
    requires_postgres, client, monkeypatch, tmp_path
):
    """Valid change_reason and 'other'+note persist onto audit_logs across run and curation writes."""
    s = _seed_ingested_run(client, monkeypatch, tmp_path)
    headers = s["headers"]
    run_id = s["run_id"]

    renamed = client.patch(
        f"/api/runs/{run_id}",
        json={
            "name": "Corrected run",
            "change_reason": "other",
            "change_reason_note": "Matched notebook label",
        },
        headers=keyed(headers),
    )
    assert renamed.status_code == 200, renamed.text
    (rename_audit,) = _audits_for_receipt(renamed.json()["receipt_id"])
    assert (rename_audit.change_reason, rename_audit.change_reason_note) == (
        "other",
        "Matched notebook label",
    )

    phase_updated = client.put(
        f"/api/runs/{run_id}/phases/{s['phase_id']}",
        json={"description": "Adjusted window", "change_reason": "protocol_update"},
        headers=keyed(headers),
    )
    assert phase_updated.status_code == 200, phase_updated.text
    (phase_audit,) = _audits_for_receipt(phase_updated.json()["receipt_id"])
    assert (phase_audit.change_reason, phase_audit.change_reason_note) == ("protocol_update", None)

    event_updated = client.patch(
        f"/api/runs/{run_id}/events/{s['event_id']}",
        json={"event_kind": "transfer", "change_reason": "correction"},
        headers=keyed({**headers, "If-Match": _if_match(client, headers, run_id)}),
    )
    assert event_updated.status_code == 200, event_updated.text
    (event_audit,) = _audits_for_receipt(event_updated.json()["receipt_id"])
    assert (event_audit.change_reason, event_audit.change_reason_note) == ("correction", None)

    mode_updated = client.put(
        f"/api/runs/{run_id}/operation-mode",
        json={"operation_mode": "fed_batch", "change_reason": "protocol_update"},
        headers=keyed({**headers, "If-Match": _if_match(client, headers, run_id)}),
    )
    assert mode_updated.status_code == 200, mode_updated.text
    (mode_audit,) = _audits_for_receipt(mode_updated.json()["receipt_id"])
    assert (mode_audit.change_reason, mode_audit.change_reason_note) == ("protocol_update", None)

    curated = client.post(
        "/api/curation/measurements/mark-invalid",
        json={
            "points": [s["point"]],
            "reason": "Probe bubble",
            "change_reason": "data_curation",
            "change_reason_note": "Confirmed on duplicate sensor",
        },
        headers=keyed(headers),
    )
    assert curated.status_code == 200, curated.text
    curation_action_id = curated.json()["id"]
    with SessionLocal() as db:
        curation_audits = db.scalars(
            select(AuditLog)
            .where(
                AuditLog.target_type == "curation_action",
                AuditLog.target_id == curation_action_id,
            )
            .order_by(AuditLog.id)
        ).all()
    assert len(curation_audits) == 1
    assert (curation_audits[0].change_reason, curation_audits[0].change_reason_note) == (
        "data_curation",
        "Confirmed on duplicate sensor",
    )

    reversed_resp = client.post(
        f"/api/curation/actions/{curation_action_id}/reverse",
        json={"reason": "False alarm", "change_reason": "correction"},
        headers=keyed(headers),
    )
    assert reversed_resp.status_code == 200, reversed_resp.text
    with SessionLocal() as db:
        reverse_audits = db.scalars(
            select(AuditLog)
            .where(
                AuditLog.target_type == "curation_action",
                AuditLog.target_id == reversed_resp.json()["id"],
            )
            .order_by(AuditLog.id)
        ).all()
    assert len(reverse_audits) == 1
    assert (reverse_audits[0].change_reason, reverse_audits[0].change_reason_note) == (
        "correction",
        None,
    )

    archived = client.delete(
        f"/api/runs/{run_id}",
        params={
            "reason": "Superseded",
            "change_reason": "other",
            "change_reason_note": "Replaced by repeat batch",
        },
        headers=keyed(headers),
    )
    assert archived.status_code == 200, archived.text
    (archive_audit,) = _audits_for_receipt(archived.json()["receipt_id"])
    assert (archive_audit.change_reason, archive_audit.change_reason_note) == (
        "other",
        "Replaced by repeat batch",
    )


def test_queued_reprocess_and_remap_propagate_change_reason_to_audit_logs(
    requires_postgres, client, monkeypatch, tmp_path
):
    """Queued reprocess, remap, and remap-reversal persist change_reason through worker execution."""
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("worker-audit")
    detail = ingest(client, auth, "worker-audit.csv", SAMPLE_CSV, run_id)
    source_id = detail["data_source_id"]

    reprocess = client.post(
        f"/api/ingestions/{source_id}/reprocess",
        json={
            "change_reason": "recalibration",
            "change_reason_note": "Updated unit mapping",
        },
        headers=keyed(headers),
    )
    assert reprocess.status_code == 202, reprocess.text
    reprocess_job_id = reprocess.json()["id"]
    _run_worker()
    with SessionLocal() as db:
        job_audits = db.scalars(
            select(AuditLog)
            .where(
                AuditLog.target_type == "ingestion_job",
                AuditLog.target_id == reprocess_job_id,
            )
            .order_by(AuditLog.id)
        ).all()
    assert job_audits
    assert all(
        (row.change_reason, row.change_reason_note) == ("recalibration", "Updated unit mapping")
        for row in job_audits
    )

    remap = client.post(
        f"/api/curation/data-sources/{source_id}/columns/remap-metric",
        json={
            "column_name": "pH",
            "measurement_type_code": "temperature",
            "reason": "Channel swap",
            "change_reason": "other",
            "change_reason_note": "Cable swapped on port 2",
        },
        headers=keyed(headers),
    )
    assert remap.status_code == 202, remap.text
    _run_worker()
    remap_job = client.get(remap.headers["Location"], headers=headers).json()
    remap_action_id = remap_job["curation_action_id"]
    assert remap_action_id is not None

    with SessionLocal() as db:
        action = db.get_one(CurationAction, UUID(remap_action_id))
        assert action.status == "applied"
        remap_audits = db.scalars(
            select(AuditLog)
            .where(
                AuditLog.target_type == "curation_action",
                AuditLog.target_id == remap_action_id,
            )
            .order_by(AuditLog.id)
        ).all()
    assert len(remap_audits) == 1
    assert (remap_audits[0].change_reason, remap_audits[0].change_reason_note) == (
        "other",
        "Cable swapped on port 2",
    )

    reverse = client.post(
        f"/api/curation/actions/{remap_action_id}/reverse",
        json={"reason": "Restore pH", "change_reason": "correction"},
        headers=keyed(headers),
    )
    assert reverse.status_code == 202, reverse.text
    _run_worker()
    reverse_job = client.get(reverse.headers["Location"], headers=headers).json()
    reverse_action_id = reverse_job["curation_action_id"]
    assert reverse_action_id is not None
    with SessionLocal() as db:
        reverse_audits = db.scalars(
            select(AuditLog)
            .where(
                AuditLog.target_type == "curation_action",
                AuditLog.target_id == reverse_action_id,
            )
            .order_by(AuditLog.id)
        ).all()
    assert len(reverse_audits) == 1
    assert (reverse_audits[0].change_reason, reverse_audits[0].change_reason_note) == (
        "correction",
        None,
    )
