"""Golden-contract cases for uploaded mappings and ingestion reads and commands."""

from pathlib import Path
from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import String, cast, select
from sqlalchemy.orm import Session

from app.models.domain import DataSource, MetricMapping
from app.models.source_profiles import SourceProfileRevision
from app.workers.ingestion import IngestionWorker
from tests.contract_conformance._harness import (
    assert_nul_refused,
    authorized_headers,
    cases,
    check_case,
    operation_key,
    operations,
    registered,
    schema,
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


MISSING_OPERATIONS = [op for op in OPERATIONS if op.path_parameters]
LOOKED_UP_FIRST = {
    "GET /api/data-sources/{data_source_id}/metric-mappings",
    "POST /api/ingestions/{data_source_id}/reprocess",
    "GET /api/ingestions/{job_id}",
    "POST /api/metric-mappings/{mapping_id}/confirm",
    "GET /api/runs/{run_id}/ingestions",
    "GET /api/runs/{run_id}/metric-mappings",
    "POST /api/ingestions/{job_id}/retry",
    "PATCH /api/metric-mappings/{mapping_id}",
}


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
            )
        )

    return missing_resource


@pytest.mark.parametrize("operation", [registered(op) for op in MISSING_OPERATIONS])
def test_pin_missing_resource(operation, ingestion_study, authed_client, ids):
    study = ingestion_study
    identifiers = ids(study, run_id=study.run_id, metric_id=study.metric_id)
    kwargs = {
        "path_parameters": {p.name: identifiers[p.name][1] for p in operation.path_parameters},
        "headers": {**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())},
    }
    if operation.method in {"patch", "put"}:
        kwargs["body"] = {"kind": "run_zero"} if operation.method == "put" else {}
        kwargs["media_type"] = "application/json"
    elif operation.path == "/api/ingestions/{data_source_id}/reprocess":
        kwargs["body"] = {"change_reason": "recalibration"}
        kwargs["media_type"] = "application/json"
    response = check_case(operation.Case(**kwargs), authed_client(study))
    if operation_key(operation) in LOOKED_UP_FIRST:
        assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


def test_pin_quality_filter(ingestion_study, authed_client):
    study = ingestion_study
    operation = schema["/api/data/normalized"]["get"]
    query = {"quality": "", "run_id": str(study.run_id)}
    check_case(
        operation.Case(query=query, headers=authorized_headers(study.actor)), authed_client(study)
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("unit_id", "00000000-0000-4000-8000-000000000099"),
        ("measurement_type_code", "missing-contract-metric"),
    ],
)
def test_pin_mapping_identity(field, value, ingestion_study, authed_client):
    study = ingestion_study
    operation = schema["/api/metric-mappings/{mapping_id}"]["patch"]
    check_case(
        operation.Case(
            path_parameters={"mapping_id": str(study.mapping_id)},
            body={field: value},
            media_type="application/json",
            headers={**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())},
        ),
        authed_client(study),
    )


def test_pin_ingestion_offset(ingestion_study, authed_client):
    study = ingestion_study
    response = check_case(
        schema["/api/ingestions"]["get"].Case(
            query={"offset": 9223372036854775808},
            headers=authorized_headers(study.actor),
        ),
        authed_client(study),
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "offset"]


@pytest.mark.parametrize(
    "path,parent",
    [
        ("/api/runs/{run_id}/metric-mappings", "run_id"),
        ("/api/data-sources/{data_source_id}/metric-mappings", "data_source_id"),
    ],
)
def test_pin_mapping_offset_overflow(path, parent, ingestion_study, authed_client):
    study = ingestion_study
    response = check_case(
        schema[path]["get"].Case(
            path_parameters={parent: str(getattr(study, parent))},
            query={"offset": 9223372036854775808},
            headers=authorized_headers(study.actor),
        ),
        authed_client(study),
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "offset"]


def test_pin_retry_completed(ingestion_study, authed_client):
    study = ingestion_study
    response = check_case(
        schema["/api/ingestions/{job_id}/retry"]["post"].Case(
            path_parameters={"job_id": str(study.job_id)},
            headers={**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())},
        ),
        authed_client(study),
    )
    assert (response.status_code, response.json()) == (
        409,
        {
            "detail": {
                "code": "ingestion_not_retryable",
                "job_id": str(study.job_id),
                "message": "This ingestion job cannot be retried",
            }
        },
    )


def test_pin_normalized_missing_run(ingestion_study, authed_client):
    response = check_case(
        schema["/api/data/normalized"]["get"].Case(
            query={"run_id": "00000000-0000-4000-8000-000000000099"},
            headers=authorized_headers(ingestion_study.actor),
        ),
        authed_client(ingestion_study),
    )
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


def test_pin_reprocess_active(ingestion_study, authed_client):
    study = ingestion_study
    client = authed_client(study)
    operation = schema["/api/ingestions/{data_source_id}/reprocess"]["post"]
    case = operation.Case(
        path_parameters={"data_source_id": str(study.data_source_id)},
        body={"change_reason": "recalibration"},
        media_type="application/json",
        headers={**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())},
    )
    first = client.request(**case.as_transport_kwargs(base_url="http://testserver"))
    assert first.status_code == 202, first.text
    case.headers["Idempotency-Key"] = str(uuid4())
    response = check_case(case, client)
    assert (response.status_code, response.json()) == (
        409,
        {
            "detail": {
                "code": "ingestion_already_active",
                "data_source_id": str(study.data_source_id),
                "job_id": first.json()["id"],
                "message": "This data source already has active ingestion work",
            }
        },
    )


def test_pin_ingestion_status_nul(ingestion_study, authed_client):
    study = ingestion_study
    response = check_case(
        schema["/api/ingestions"]["get"].Case(
            query={"status": ["\x00"]},
            headers=authorized_headers(study.actor),
        ),
        authed_client(study),
    )
    assert_nul_refused(response, "query", "status")
