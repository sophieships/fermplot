"""Golden-contract cases for uploaded mappings and ingestion reads and commands."""

from pathlib import Path
from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import String, cast, select
from sqlalchemy.orm import Session

from app.models.domain import DataSource, MetricMapping, Run, StagedSourceFile
from app.models.source_profiles import SourceProfileRevision
from app.workers.ingestion import IngestionWorker
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    missing_refusals,
    operation_key,
    operations,
    refusal,
    registered,
    send,
    settings,
)
from tests.upload_fixtures import _plain_upload, _upload_capacity

pytestmark = pytest.mark.integration
OPERATIONS = [
    op
    for tag in ("metric-mappings", "data-sources", "ingestion", "data", "catalogue")
    for op in operations(tag=tag)
]


@pytest.fixture
def ingestion_study(series_study, authed_client, monkeypatch, tmp_path, write_csv):
    """Upload and ingest a real source in the shared study workspace."""
    study = series_study
    client = authed_client(study)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    _upload_capacity(study.engine, tmp_path)
    path = Path(write_csv("Time (h),Glucose (g/L),OD 600\n0,13,0.1\n1,14,0.2\n"))
    accepted = _plain_upload(client, content=path.read_bytes(), filename=path.name)
    assert accepted.status_code == 202, accepted.text
    payload = accepted.json()
    with Session(study.engine) as db:
        job = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        assert job is not None
        assert job.status == "completed", job.error_message
        source = db.scalar(select(DataSource).where(DataSource.id == job.data_source_id))
        mapping = db.scalar(
            select(MetricMapping).where(
                MetricMapping.data_source_id == source.id, MetricMapping.column_name == "OD 600"
            )
        )
        assert mapping is not None
        study.run_id = source.run_id
        study.data_source_id = source.id
        study.mapping_id = mapping.id
        study.job_id = job.id
        study.metric_id = mapping.measurement_type_id
    assert str(study.job_id) == payload["job_id"]
    return study


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_mappings_ingestion(operation, ingestion_study, authed_client, ids):
    study = ingestion_study
    client = authed_client(study)
    identifiers = ids(study, run_id=study.run_id, metric_id=study.metric_id)
    headers = authorized_headers(study.actor)
    not_found = _missing_resource(identifiers, study.engine)

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        if operation.path == "/api/data/normalized":
            case.query = {**(case.query or {}), "run_id": identifiers["run_id"][0]}
        check_case(case, client, prepare=prepare, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        if operation.path == "/api/data/normalized":
            case.query = {**(case.query or {}), "run_id": identifiers["run_id"][1]}
        check_case(case, client, prepare=prepare, not_found=not_found)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(
            case,
            client,
            invalid_body=True,
            prepare=prepare,
            not_found=not_found,
        )

    valid()
    if operation.path_parameters or operation.path == "/api/data/normalized":
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


def _revision_absent(case, engine, workspace_id):
    body = case.body if isinstance(case.body, dict) else {}
    revision_id = body.get("source_profile_revision_id")
    if case.operation.path != "/api/data-sources/{data_source_id}/channel-rules" or not isinstance(
        revision_id, str
    ):
        return False
    with Session(engine) as db:
        return (
            db.scalar(
                select(SourceProfileRevision.id).where(
                    cast(SourceProfileRevision.id, String) == revision_id,
                    cast(SourceProfileRevision.workspace_id, String) == workspace_id,
                )
            )
            is None
        )


def _change_input_absent(case, engine, workspace_id):
    if not case.operation.path.startswith("/api/data-sources/{data_source_id}/change"):
        return False
    body = case.body if isinstance(case.body, dict) else {}
    action = body.get("action")
    model, field = StagedSourceFile, "staged_file_id"
    if action == "move":
        model, field = Run, "destination_id"
    if action == "reread":
        model, field = SourceProfileRevision, "profile_revision_id"
    target = body.get(field)
    if not isinstance(target, str):
        return False
    with Session(engine) as db:
        return (
            db.scalar(
                select(model.id).where(
                    cast(model.id, String) == target,
                    cast(model.workspace_id, String) == workspace_id,
                )
            )
            is None
        )


def _missing_resource(identifiers, engine):
    def missing_resource(case, response):
        return (
            response.status_code == 404
            and response.json() == {"detail": {"code": "not_found"}}
            and (
                any(
                    value == identifiers[name][1]
                    for name, value in (case.path_parameters or {}).items()
                )
                or (
                    case.operation.path == "/api/data/normalized"
                    and (case.query or {}).get("run_id") != identifiers["run_id"][0]
                )
                or _revision_absent(case, engine, identifiers["workspace_id"][0])
                or _change_input_absent(case, engine, identifiers["workspace_id"][0])
            )
        )

    return missing_resource


def test_ingestion_requests_for_a_missing_row_answer_not_found(ingestion_study, authed_client):
    study = ingestion_study
    client = authed_client(study)
    headers = authorized_headers(study.actor)
    reprocess = {"change_reason": "recalibration"}
    bodies = {
        "POST /api/data-sources/{data_source_id}/change/preview": {"action": "remove"},
        "POST /api/data-sources/{data_source_id}/change": {
            "action": "remove",
            "review": "absent",
            "change_reason": "cleanup",
        },
        "PATCH /api/metric-mappings/{mapping_id}": {},
        "POST /api/ingestions/{data_source_id}/reprocess": reprocess,
    }
    listed = [
        operation
        for operation in OPERATIONS
        if operation.path_parameters and (not operation.body or operation_key(operation) in bodies)
    ]
    answers = missing_refusals(client, headers, listed, {}, bodies)
    answers["normalized"] = refusal(
        send(client, headers, "GET /api/data/normalized", query={"run_id": str(uuid4())})
    )

    assert answers == dict.fromkeys(answers, (404, "not_found"))


def test_ingestion_refusals_conform(ingestion_study, authed_client):
    study = ingestion_study
    client = authed_client(study)
    headers = authorized_headers(study.actor)
    rows = {
        "data_source_id": study.data_source_id,
        "job_id": study.job_id,
        "mapping_id": study.mapping_id,
    }
    quality = send(
        client,
        headers,
        "GET /api/data/normalized",
        query={"quality": "", "run_id": str(study.run_id)},
    )
    assert refusal(quality) == (422, "invalid_quality_filter")
    for change, expected in (
        ({"unit_id": str(uuid4())}, (422, "unit_not_found")),
        ({"measurement_type_code": "missing-contract-metric"}, (422, "metric_not_found")),
    ):
        mapping = "PATCH /api/metric-mappings/{mapping_id}"
        assert refusal(send(client, headers, mapping, path=rows, body=change)) == expected

    retried = send(client, headers, "POST /api/ingestions/{job_id}/retry", path=rows)
    assert refusal(retried) == (409, "ingestion_not_retryable")
    reprocess = "POST /api/ingestions/{data_source_id}/reprocess"
    body = {"change_reason": "recalibration"}
    queued = send(client, headers, reprocess, path=rows, body=body)
    assert queued.status_code == 202, queued.text
    repeated = send(client, headers, reprocess, path=rows, body=body)
    assert refusal(repeated) == (409, "ingestion_already_active")
    assert repeated.json()["detail"]["job_id"] == queued.json()["id"]
