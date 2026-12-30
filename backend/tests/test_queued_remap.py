"""Remaps and remap reversals answer a receipt and are applied once by the worker (#1340)."""

from concurrent.futures import ThreadPoolExecutor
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
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    Run,
    Sample,
    Unit,
    UnitAlias,
)
from app.services import audit_snapshots, metric_mapping_commands
from app.services.curation_errors import CurationConflictError, RemapMetricError
from app.services.ingestion_pipeline import IngestionPipeline
from app.workers import job_queue
from app.workers.ingestion import INGESTION_KIND, IngestionWorker
from tests.database_synchronization import wait_for_blocked_session
from tests.ingestion_job_fixtures import expire_ingestion_lease
from tests.unit_resolution_support import (
    channel_rows,
    create_run,
    curated_codes,
    ingest,
    keyed,
    mapping_for,
    prepare_ingest_env,
    upload,
)

pytestmark = pytest.mark.integration

REMAP = {
    "column_name": "pH",
    "measurement_type_code": "temperature",
    "reason": "Probe identity",
    "change_reason": "data_curation",
}


@pytest.fixture
def remap_env(requires_postgres, client, monkeypatch, tmp_path, request):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    glucose_unit = getattr(request, "param", "g/L")
    if glucose_unit != "g/L":
        with SessionLocal() as db:
            unit = db.query(Unit).filter_by(symbol="g/L").one()
            db.add(UnitAlias(alias=glucose_unit, unit_id=unit.id))
            db.commit()
    run_id = create_run("Queued remap")
    detail = ingest(
        client,
        auth,
        "queued-remap.csv",
        f"Time (h),Glucose ({glucose_unit}),pH\n0,13.0,7.0\n2,15.0,6.8\n",
        run_id,
    )
    source_id = detail["data_source_id"]
    return SimpleNamespace(
        client=client,
        headers={"Authorization": auth},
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
            "metric": db.get_one(MeasurementType, mapping.measurement_type_id).code,
            "confirmed": mapping.is_confirmed,
            "actions": sorted(
                (action.action_type, action.status) for action in db.query(CurationAction)
            ),
            "revision": db.get_one(Run, env.run_id).data_revision,
            "channels": sorted(
                str(row.id)
                for row in db.query(MeasurementChannel).filter(
                    MeasurementChannel.run_id == env.run_id
                )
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


def _applied_remap(env, **changes) -> dict:
    response = env.client.post(
        env.remap_path, json={**REMAP, **changes}, headers=keyed(env.headers)
    )
    _accepted(response)
    _run_worker()
    return _job(env, response)


def _request_reversal(env, action_id):
    return env.client.post(
        f"/api/curation/actions/{action_id}/reverse",
        json={"reason": "Restore the prior mapping", "change_reason": "data_curation"},
        headers=keyed(env.headers),
    )


def _reverse_remap(env, action_id) -> dict:
    response = _request_reversal(env, action_id)
    _accepted(response)
    _run_worker()
    return _job(env, response)


@pytest.mark.acceptance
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
        json={"reason": "Restore the pH mapping", "change_reason": "data_curation"},
        headers=keyed(env.headers),
    )
    _accepted(reverse)
    assert _state(env) == applied
    _run_worker()

    reverse_job = _job(env, reverse)
    reversed_state = _state(env)
    assert reverse_job["status"] == "completed"
    assert reversed_state["metric"] == "ph"
    assert reversed_state["confirmed"] == before["confirmed"]
    assert reversed_state["actions"] == [
        ("remap_metric", "reversed"),
        ("reverse_action", "applied"),
    ]
    assert reversed_state["revision"] == applied["revision"] + 1
    assert int(reverse_job["result"]["data_revision"]) == reversed_state["revision"]
    with SessionLocal() as db:
        reversal = db.get_one(CurationAction, UUID(reverse_job["curation_action_id"]))
        assert reversal.action_type == "reverse_action"
        assert reversal.actor == remap_job["actor"]
        remap = db.get_one(CurationAction, UUID(remap_job["curation_action_id"]))
        assert remap.reversed_by_action_id == reversal.id


def test_a_queued_reversal_waits_for_the_action_before_locking_the_mapping(remap_env):
    env = remap_env
    action_id = _applied_remap(env)["curation_action_id"]
    mapping_id = mapping_for(env.run_id, "pH").id
    reverse = _request_reversal(env, action_id)
    _accepted(reverse)

    with ThreadPoolExecutor(max_workers=1) as pool, SessionLocal() as blocker:
        blocker.query(CurationAction).filter_by(id=action_id).with_for_update(key_share=True).one()
        reversing = pool.submit(_run_worker)
        wait_for_blocked_session(blocker)
        blocker.query(MetricMapping).filter_by(id=mapping_id).with_for_update(nowait=True).one()
        blocker.commit()
        reversing.result(timeout=30)

    assert _job(env, reverse)["status"] == "completed"
    assert _state(env)["metric"] == "ph"


def test_reversal_refuses_a_direct_metric_edit_before_queueing(remap_env):
    env = remap_env
    action_id = _applied_remap(env)["curation_action_id"]
    response = env.client.patch(
        f"/api/metric-mappings/{mapping_for(env.run_id, 'pH').id}",
        json={"measurement_type_code": "glucose"},
        headers=keyed(env.headers),
    )
    assert response.status_code == 200, response.text
    counts = _counts(env)

    refused = _request_reversal(env, action_id)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "curation_remap_superseded"
    assert _counts(env) == counts
    assert _state(env)["metric"] == "glucose"


def test_remaps_must_be_reversed_newest_first_even_when_the_metric_matches_again(remap_env):
    env = remap_env
    first = _applied_remap(env)["curation_action_id"]
    second = _applied_remap(env, measurement_type_code="glucose")["curation_action_id"]
    third = _applied_remap(env)["curation_action_id"]
    assert _state(env)["metric"] == "temperature"

    refused = _request_reversal(env, first)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "curation_remap_superseded"
    for action, metric in [(third, "glucose"), (second, "temperature"), (first, "ph")]:
        assert _reverse_remap(env, action)["status"] == "completed"
        assert _state(env)["metric"] == metric


@pytest.mark.parametrize("symbol", ["mg/L", "g/L"])
def test_queued_reversal_preserves_a_later_operator_unit(remap_env, symbol):
    env = remap_env
    column = "Glucose (g/L)"
    remap = _applied_remap(env, column_name=column, measurement_type_code="glucose")
    reverse = _request_reversal(env, remap["curation_action_id"])
    _accepted(reverse)
    response = env.client.patch(
        f"/api/metric-mappings/{mapping_for(env.run_id, column).id}",
        json={"unit_symbol": symbol},
        headers=keyed(env.headers),
    )
    assert response.status_code == 200, response.text
    before = _state(env)

    with pytest.raises(CurationConflictError) as refused:
        _run_worker()

    assert isinstance(refused.value.detail, dict)
    assert refused.value.detail["code"] == "curation_remap_superseded"
    job = _job(env, reverse)
    assert (job["status"], job["retry_allowed"]) == ("dead_letter", False)
    assert job["error_code"] == "curation_remap_superseded"
    assert job["safe_error_message"] == "A newer mapping change prevents this reversal."
    assert _state(env) == before
    mapping = mapping_for(env.run_id, column)
    assert mapping.unit_origin == "mapping"
    with SessionLocal() as db:
        assert db.get_one(Unit, mapping.unit_id).symbol == symbol
        audit = db.query(AuditLog).filter_by(idempotency_key=f"{job['id']}:1:failed").one()
        assert audit.after_json is not None
        assert audit.after_json["code"] == "curation_remap_superseded"
        assert audit.after_json["step"] == "validate_reversal"


@pytest.mark.parametrize("remap_env", ["gram per liter"], indirect=True)
def test_reversing_a_legacy_remap_returns_a_deleted_header_alias_to_review(remap_env):
    env = remap_env
    column = "Glucose (gram per liter)"
    mapping = mapping_for(env.run_id, column)
    assert mapping.unit_origin == "header"
    response = env.client.patch(
        f"/api/metric-mappings/{mapping.id}", json={"confirm": True}, headers=keyed(env.headers)
    )
    assert response.status_code == 200, response.text
    remap = _applied_remap(
        env, column_name=column, measurement_type_code="glucose", unit_symbol="g/L"
    )
    assert remap["status"] == "completed", remap
    action_id = UUID(remap["curation_action_id"])
    with SessionLocal() as db:
        action = db.get_one(CurationAction, action_id)
        before = dict(action.before_state["mapping"])
        del before["unit_origin"]
        action.before_state = {**action.before_state, "mapping": before}
        db.query(UnitAlias).filter_by(alias="gram per liter").delete()
        db.commit()

    job = _reverse_remap(env, action_id)
    assert job["status"] == "completed", job
    mapping = mapping_for(env.run_id, column)
    assert (mapping.unit_id, mapping.unit_resolution, mapping.unit_origin) == (
        None,
        "explicit_unresolved",
        None,
    )
    assert "glucose" not in curated_codes(env.run_id)


@pytest.mark.parametrize(
    ("selection", "reversals", "has_unit_resolution"),
    [
        ("patch", 1, True),
        ("remap", 1, True),
        ("patch", 2, True),
        ("remap", 2, False),
    ],
)
def test_a_legacy_reversal_restores_the_audited_operator_unit(
    remap_env, monkeypatch, selection, reversals, has_unit_resolution
):
    env = remap_env
    column = "Glucose (g/L)"
    snapshot = audit_snapshots.mapping_snapshot

    def legacy_snapshot(*args, **kwargs):
        state = snapshot(*args, **kwargs)
        del state["unit_origin"]
        if not has_unit_resolution:
            del state["unit_resolution"]
        return state

    with monkeypatch.context() as legacy:
        legacy.setattr(audit_snapshots, "mapping_snapshot", legacy_snapshot)
        legacy.setattr(metric_mapping_commands, "mapping_snapshot", legacy_snapshot)
        if selection == "patch":
            response = env.client.patch(
                f"/api/metric-mappings/{mapping_for(env.run_id, column).id}",
                json={"unit_symbol": "mg/L", "confirm": True},
                headers=keyed(env.headers),
            )
            assert response.status_code == 200, response.text
        else:
            selected = _applied_remap(
                env, column_name=column, measurement_type_code="glucose", unit_symbol="mg/L"
            )
            assert selected["status"] == "completed", selected
    if selection == "patch":
        response = env.client.post(
            f"/api/ingestions/{env.source_id}/reprocess",
            json={"change_reason": "recalibration"},
            headers=keyed(env.headers),
        )
        assert response.status_code == 202, response.text
        _run_worker()

    monkeypatch.setattr(audit_snapshots, "mapping_snapshot", legacy_snapshot)
    for _ in range(reversals):
        remap = _applied_remap(
            env, column_name=column, measurement_type_code="glucose", unit_symbol="g/L"
        )
        assert remap["status"] == "completed", remap
        assert channel_rows(env.run_id, column)[0].value == [13.0, 15.0]
        with SessionLocal() as db:
            channels = db.query(MeasurementChannel).filter_by(
                data_source_id=env.source_id, column_name=column
            )
            assert {str(row.ingestion_job_id) for row in channels} == {remap["id"]}
        assert _reverse_remap(env, remap["curation_action_id"])["status"] == "completed"

    mapping = mapping_for(env.run_id, column)
    assert (mapping.unit_resolution, mapping.unit_origin) == ("resolved", "mapping")
    with SessionLocal() as db:
        assert db.get_one(Unit, mapping.unit_id).symbol == "mg/L"
    (channel,) = channel_rows(env.run_id, column)
    assert channel.value == [0.013, 0.015]
    assert channel.unit_evidence is not None
    assert channel.unit_evidence["unit_origin"] == "mapping"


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
        f"/api/ingestions/{env.source_id}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed(env.headers),
    )
    assert reprocess.status_code == 202, reprocess.text
    counts = _counts(env)

    refused = [
        env.client.post(env.remap_path, json=REMAP, headers=keyed(env.headers)),
        env.client.post(
            f"/api/curation/actions/{action_id}/reverse",
            json={"reason": "Restore", "change_reason": "data_curation"},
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
        mapping = worker._db.get_one(MetricMapping, mapping_id)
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
        body, failed_type = (
            {"reason": "Restore the pH mapping", "change_reason": "data_curation"},
            "reverse_action",
        )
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
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is None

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
        stored = db.get_one(IngestionJob, job_id)
        assert stored.status == "dead_letter"
        assert "/srv/fermplot" not in str(stored.error_message)
        if in_savepoint:
            action = db.get_one(CurationAction, UUID(job["curation_action_id"]))
            assert "/srv/fermplot" not in str(action.after_state)
        failed_audit = (
            db.query(AuditLog).filter(AuditLog.idempotency_key == f"{job_id}:1:failed").count()
        )
        assert failed_audit == (0 if in_savepoint else 1)


def test_a_failed_remap_keeps_the_samples_its_first_origin_disagrees_with(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Remap derives the first origin")
    uploaded = upload(
        client,
        auth,
        "unresolved.csv",
        "Timestamp,Qqzz Widget Index\n2025-01-01T08:00:00Z,7.0\n2025-01-01T09:00:00Z,6.8\n",
        run_id,
    )
    assert uploaded.status_code == 202, uploaded.text
    _run_worker()
    source_id = uploaded.json()["data_source_id"]
    created = client.post(
        f"/api/runs/{run_id}/samples",
        headers=keyed(headers),
        json={
            "sample_code": "S1",
            "sample_ts_utc": "2025-01-01T11:00:00Z",
            "sample_time_hours": 5.0,
        },
    )
    assert created.status_code == 201, created.text
    sample_id = created.json()["result"]["id"]
    env = SimpleNamespace(client=client, headers=headers)
    remap_path = f"/api/curation/data-sources/{source_id}/columns/remap-metric"
    body = {**REMAP, "column_name": "Qqzz Widget Index", "measurement_type_code": "ph"}

    remap = client.post(remap_path, json=body, headers=keyed(headers))
    job_id = _accepted(remap)
    with pytest.raises(RemapMetricError):
        _run_worker()

    message = (
        "Stored sample hours disagree with the origin this file gives the run, "
        "2025-01-01T08:00:00+00:00. "
        f"Sample 'S1' ({sample_id}): 5.0 h supplied, 3.0 h from its timestamp. "
        "Correct the samples or declare the run's origin, then try again."
    )
    job = _job(env, remap)
    assert (job["status"], job["job_attempt"], job["retry_allowed"]) == ("dead_letter", 1, False)
    assert (job["error_code"], job["safe_error_message"]) == ("run_origin_hours_disagree", message)
    with SessionLocal() as db:
        detail = db.get_one(IngestionJob, job_id).error_detail
        assert detail is not None
        assert detail["column_name"] == "Qqzz Widget Index"
        assert detail["conflicts"] == [
            {
                "kind": "sample",
                "id": sample_id,
                "sample_code": "S1",
                "supplied_hours": 5.0,
                "derived_hours": 3.0,
            }
        ]
        action = db.get_one(CurationAction, UUID(job["curation_action_id"]))
        assert (action.action_type, action.status) == ("remap_metric", "failed")
        assert action.after_state is not None
        assert action.after_state["error"]["message"] == message
        assert db.get_one(Run, run_id).origin_ts_utc is None
        assert db.get_one(Sample, sample_id).sample_time_hours == 5.0
    retry = client.post(f"/api/ingestions/{job_id}/retry", headers=keyed(headers))
    assert retry.status_code == 409, retry.text

    declared = client.patch(
        f"/api/runs/{run_id}",
        json={"origin_ts_utc": "2025-01-01T08:00:00Z", "change_reason": "correction"},
        headers=keyed(headers),
    )
    assert declared.status_code == 200, declared.text
    again = client.post(remap_path, json=body, headers=keyed(headers))
    _accepted(again)
    _run_worker()
    assert _job(env, again)["status"] == "completed"


def test_a_remap_dead_lettered_by_lease_expiry_cannot_be_retried(remap_env, guarded_database):
    env = remap_env
    before = _state(env)
    remap = env.client.post(env.remap_path, json=REMAP, headers=keyed(env.headers))
    job_id = _accepted(remap)
    with SessionLocal() as db:
        claim = job_queue.claim(db, INGESTION_KIND, owner=f"lost-{uuid4()}")
        db.commit()
    assert claim is not None and claim.job_id == UUID(str(job_id))
    expire_ingestion_lease(guarded_database, job_id)
    with SessionLocal() as db:
        assert job_queue.reap(db) == 1
        db.commit()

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
