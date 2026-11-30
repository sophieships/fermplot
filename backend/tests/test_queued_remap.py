"""Remaps and remap reversals answer a receipt and are applied once by the worker (#1340)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db.database import SessionLocal
from app.kernel.wire import RECEIPT_ID_HEADER, REPLAYED_HEADER
from app.models.domain import (
    AuditLog,
    CommandReceipt,
    CurationAction,
    IngestionJob,
    Measurement,
    MeasurementType,
    MetricMapping,
    Run,
)
from app.services.curation_errors import RemapMetricError
from app.services.ingestion_pipeline import IngestionPipeline
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import create_run, ingest, keyed, prepare_ingest_env

pytestmark = [pytest.mark.integration, pytest.mark.core]

REMAP = {"column_name": "pH", "measurement_type_code": "temperature", "reason": "Probe identity"}


@pytest.fixture
def remap_env(requires_postgres, client, monkeypatch, tmp_path):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    run_id = create_run("Queued remap")
    detail = ingest(
        client,
        api_key,
        "queued-remap.csv",
        "Time (h),Glucose (g/L),pH\n0,13.0,7.0\n2,15.0,6.8\n",
        run_id,
    )
    source_id = detail["data_source_id"]
    return SimpleNamespace(
        client=client,
        headers={"X-Api-Key": api_key},
        run_id=run_id,
        source_id=source_id,
        remap_path=f"/api/curation/data-sources/{source_id}/columns/remap-metric",
    )


def _state(env) -> dict:
    with SessionLocal() as db:
        mapping = (
            db.query(MetricMapping)
            .filter(
                MetricMapping.data_source_id == env.source_id, MetricMapping.column_name == "pH"
            )
            .one()
        )
        return {
            "metric": db.get(MeasurementType, mapping.measurement_type_id).code,
            "confirmed": mapping.is_confirmed,
            "actions": sorted(
                (action.action_type, action.status) for action in db.query(CurationAction)
            ),
            "revision": db.get(Run, env.run_id).data_revision,
            "rows": sorted(
                str(row.id)
                for row in db.query(Measurement).filter(Measurement.run_id == env.run_id)
            ),
        }


def _counts(env) -> tuple[int, int]:
    with SessionLocal() as db:
        return (
            db.query(IngestionJob).filter(IngestionJob.data_source_id == env.source_id).count(),
            db.query(CommandReceipt).count(),
        )


def _run_worker():
    with SessionLocal() as db:
        return IngestionWorker(db, heartbeat_session_factory=None).run_once()


def _job(env, response) -> dict:
    detail = env.client.get(response.headers["Location"], headers=env.headers)
    assert detail.status_code == 200, detail.text
    return detail.json()


def _accepted(response) -> UUID:
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["result"]["kind"] == "ingestion_job"
    assert response.headers["Location"] == f"/api/ingestions/{body['result']['id']}"
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.headers[RECEIPT_ID_HEADER] == body["receipt_id"]
    return UUID(body["result"]["id"])


def _applied_remap(env) -> dict:
    response = env.client.post(env.remap_path, json=REMAP, headers=keyed(env.headers))
    _accepted(response)
    _run_worker()
    return _job(env, response)


def test_a_remap_and_its_reversal_change_nothing_until_the_worker_applies_each_once(remap_env):
    env = remap_env
    before = _state(env)

    remap = env.client.post(env.remap_path, json=REMAP, headers=keyed(env.headers))
    _accepted(remap)
    assert _state(env) == before
    assert _job(env, remap)["status"] == "pending"
    _run_worker()

    remap_job = _job(env, remap)
    applied = _state(env)
    assert (remap_job["status"], remap_job["retry_allowed"]) == ("completed", False)
    assert applied["metric"] == "temperature"
    assert applied["actions"] == [("remap_metric", "applied")]
    assert applied["revision"] == before["revision"] + 1
    assert int(remap_job["result"]["data_revision"]) == applied["revision"]

    reverse = env.client.post(
        f"/api/curation/actions/{remap_job['curation_action_id']}/reverse",
        json={"reason": "Restore the pH mapping"},
        headers=keyed(env.headers),
    )
    _accepted(reverse)
    assert _state(env) == applied
    _run_worker()

    reverse_job = _job(env, reverse)
    reversed_state = _state(env)
    assert reverse_job["status"] == "completed"
    assert reversed_state["metric"] == "ph"
    assert reversed_state["actions"] == [
        ("remap_metric", "reversed"),
        ("reverse_action", "applied"),
    ]
    assert reversed_state["revision"] == applied["revision"] + 1
    assert int(reverse_job["result"]["data_revision"]) == reversed_state["revision"]
    with SessionLocal() as db:
        reversal = db.get(CurationAction, UUID(reverse_job["curation_action_id"]))
        assert reversal.action_type == "reverse_action"
        assert reversal.actor == remap_job["actor"]
        remap = db.get(CurationAction, UUID(remap_job["curation_action_id"]))
        assert remap.reversed_by_action_id == reversal.id


_NAME_MAPPINGS = text(
    "UPDATE measurement_channels AS c SET metric_mapping_id = m.id FROM metric_mappings AS m "
    "WHERE m.data_source_id = c.data_source_id AND m.column_name = c.column_name "
    "AND c.data_source_id = :source"
)
_NAMED_MAPPINGS = text(
    "SELECT c.ingestion_job_id, c.column_name, c.metric_mapping_id, m.id IS NOT NULL "
    "FROM measurement_channels AS c LEFT JOIN metric_mappings AS m "
    "ON m.id = c.metric_mapping_id WHERE c.data_source_id = :source ORDER BY c.column_name"
)


def test_a_remap_replaces_the_channels_that_name_the_mappings_its_reprocess_deletes(remap_env):
    env = remap_env
    with SessionLocal() as db:
        assert db.execute(_NAME_MAPPINGS, {"source": env.source_id}).rowcount == 2
        db.commit()
        before = db.execute(_NAMED_MAPPINGS, {"source": env.source_id}).all()

    job = _applied_remap(env)

    assert job["status"] == "completed", job
    with SessionLocal() as db:
        after = db.execute(_NAMED_MAPPINGS, {"source": env.source_id}).all()
        glucose = before[0].metric_mapping_id
        assert db.get(MetricMapping, glucose) is None
    assert [(row.column_name, row[3]) for row in before] == [("Glucose (g/L)", True), ("pH", True)]
    assert [(str(row.ingestion_job_id), row[3]) for row in after] == [
        (job["id"], True),
        (job["id"], True),
    ]
    assert glucose not in {row.metric_mapping_id for row in after}


def test_a_repeated_remap_key_answers_one_receipt_and_one_job(remap_env):
    env = remap_env
    before = _state(env)
    headers = keyed(env.headers)

    def post(body=REMAP):
        return env.client.post(env.remap_path, json=body, headers=headers)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = [
            future.result(timeout=20) for future in (pool.submit(post), pool.submit(post))
        ]
    _run_worker()
    late = post()
    reused = post({**REMAP, "reason": "Different intent"})

    assert first.json() == second.json() == late.json()
    assert {first.status_code, second.status_code, late.status_code} == {202}
    assert sorted(r.headers.get(REPLAYED_HEADER, "") for r in (first, second, late)) == [
        "",
        "true",
        "true",
    ]
    assert reused.status_code == 409, reused.text
    assert reused.json()["detail"]["code"] == "idempotency_key_mismatch"
    assert _counts(env)[0] == 2
    after = _state(env)
    assert after["actions"] == [("remap_metric", "applied")]
    assert after["revision"] == before["revision"] + 1


def test_a_remap_or_reversal_is_refused_while_the_source_has_active_work(remap_env):
    env = remap_env
    action_id = _applied_remap(env)["curation_action_id"]
    reprocess = env.client.post(
        f"/api/ingestions/{env.source_id}/reprocess", headers=keyed(env.headers)
    )
    assert reprocess.status_code == 202, reprocess.text
    counts = _counts(env)

    refused = [
        env.client.post(env.remap_path, json=REMAP, headers=keyed(env.headers)),
        env.client.post(
            f"/api/curation/actions/{action_id}/reverse",
            json={"reason": "Restore"},
            headers=keyed(env.headers),
        ),
    ]

    for response in refused:
        assert response.status_code == 409, response.text
        detail = response.json()["detail"]
        assert (detail["code"], detail["job_id"]) == (
            "ingestion_already_active",
            reprocess.json()["id"],
        )
    assert _counts(env) == counts


def _fault(monkeypatch, failure_point: str, mapping_id: UUID) -> None:
    def fail_reprocess(pipeline, *args, **kwargs):
        if failure_point == "runtime":
            raise RuntimeError("temporary storage fault /srv/fermplot/uploads")
        pipeline._db.execute(text("SELECT 1 / 0"))

    def fail_worker(worker, job, payload, ctx):
        mapping = worker._db.get(MetricMapping, mapping_id)
        mapping.is_confirmed = not mapping.is_confirmed
        worker._db.flush()
        worker._db.execute(text("SELECT 1 / 0"))

    if failure_point == "worker_sql":
        monkeypatch.setattr(IngestionWorker, "_run_remap_metric", fail_worker)
    else:
        monkeypatch.setattr(IngestionPipeline, "reprocess", fail_reprocess)


@pytest.mark.parametrize(
    "operation,failure_point",
    [
        ("remap", "runtime"),
        ("remap", "handler_sql"),
        ("remap", "worker_sql"),
        ("reverse", "runtime"),
    ],
)
def test_a_failed_remap_is_dead_lettered_once_and_never_applied(
    remap_env, monkeypatch, operation, failure_point
):
    env = remap_env
    path, body, failed_type = env.remap_path, REMAP, "remap_metric"
    if operation == "reverse":
        action_id = _applied_remap(env)["curation_action_id"]
        path = f"/api/curation/actions/{action_id}/reverse"
        body, failed_type = {"reason": "Restore the pH mapping"}, "reverse_action"
    before = _state(env)
    with SessionLocal() as db:
        mapping_id = (
            db.query(MetricMapping.id)
            .filter(
                MetricMapping.data_source_id == env.source_id, MetricMapping.column_name == "pH"
            )
            .scalar()
        )
    headers = keyed(env.headers)
    remap = env.client.post(path, json=body, headers=headers)
    job_id = _accepted(remap)

    with monkeypatch.context() as fault:
        _fault(fault, failure_point, mapping_id)
        with pytest.raises((RemapMetricError, SQLAlchemyError)):
            _run_worker()
    with SessionLocal() as db:
        polls = iter([False, False, True])
        IngestionWorker(db, heartbeat_session_factory=None).run_until_stopped(
            lambda: next(polls),
            poll_seconds=0.01,
        )

    job = _job(env, remap)
    retry = env.client.post(f"/api/ingestions/{job_id}/retry", headers=keyed(env.headers))
    replay = env.client.post(path, json=body, headers=headers)
    actions = env.client.get(f"/api/runs/{env.run_id}/curation-actions", headers=env.headers)
    in_savepoint = failure_point != "worker_sql"
    assert (job["status"], job["job_attempt"], job["retry_allowed"]) == ("dead_letter", 1, False)
    assert job["error_code"] == "remap_metric_reprocess_failed"
    assert job["safe_error_message"] == (
        "Reprocessing after the metric change could not be completed."
    )
    assert (job["curation_action_id"] is not None) is in_savepoint
    failed = [item for item in actions.json()["actions"] if item["status"] == "failed"]
    assert [item["id"] for item in failed] == [job["curation_action_id"]] * in_savepoint
    assert _state(env) == {
        **before,
        "actions": sorted(before["actions"] + [(failed_type, "failed")] * in_savepoint),
    }
    assert retry.status_code == 409, retry.text
    assert retry.json()["detail"]["code"] == "ingestion_not_retryable"
    assert (replay.status_code, replay.json()) == (202, remap.json())
    assert replay.headers[REPLAYED_HEADER] == "true"
    for response in (remap, replay, retry, actions):
        assert "/srv/fermplot" not in response.text
        assert "division by zero" not in response.text
    assert "/srv/fermplot" not in str(job) and "division by zero" not in str(job)
    with SessionLocal() as db:
        stored = db.get(IngestionJob, job_id)
        assert stored.status == "dead_letter"
        assert "/srv/fermplot" not in str(stored.error_message)
        if in_savepoint:
            action = db.get(CurationAction, UUID(job["curation_action_id"]))
            assert "/srv/fermplot" not in str(action.after_state)
        failed_audit = (
            db.query(AuditLog).filter(AuditLog.idempotency_key == f"{job_id}:1:failed").count()
        )
        assert failed_audit == (0 if in_savepoint else 1)


def test_a_remap_dead_lettered_by_lease_expiry_cannot_be_retried(remap_env):
    env = remap_env
    before = _state(env)
    remap = env.client.post(env.remap_path, json=REMAP, headers=keyed(env.headers))
    job_id = _accepted(remap)
    with SessionLocal() as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None, worker_id=f"lost-{uuid4()}")
        assert worker.claim_next().id == job_id
        db.get(IngestionJob, job_id).lease_expires_at = datetime.now(timezone.utc) - timedelta(
            seconds=1
        )
        db.commit()
        assert worker.reap_expired_leases() == 1

    job = _job(env, remap)
    retry = env.client.post(f"/api/ingestions/{job_id}/retry", headers=keyed(env.headers))

    assert (job["status"], job["error_code"], job["retry_allowed"]) == (
        "dead_letter",
        "attempt_lease_expired",
        False,
    )
    assert retry.status_code == 409, retry.text
    assert retry.json()["detail"]["code"] == "ingestion_not_retryable"
    assert _state(env) == before
