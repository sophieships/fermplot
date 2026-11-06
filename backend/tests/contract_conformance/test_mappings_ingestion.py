"""Golden-contract cases for uploaded mappings and ingestion reads and commands."""

from pathlib import Path
from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.endpoints import upload
from app.models.domain import DataSource, MetricMapping
from app.workers.ingestion import IngestionWorker
from tests.contract_conformance._harness import (
    authorized_headers, cases, check_case, operation_key, operations, registered, schema, settings,
)
from tests.upload_fixtures import _plain_upload, _upload_capacity

pytestmark = pytest.mark.integration
OPERATIONS = [op for tag in ("metric-mappings", "ingestion", "data", "catalogue")
              for op in operations(tag=tag)]


@pytest.fixture
def ingestion_study(series_study, authed_client, monkeypatch, tmp_path, write_csv):
    """Upload and ingest a real source in the shared study workspace."""
    study = series_study
    client = authed_client(study)
    monkeypatch.setattr(upload, "UPLOAD_STORAGE_DIR", tmp_path)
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
        mapping = db.scalar(select(MetricMapping).where(MetricMapping.data_source_id == source.id,
            MetricMapping.column_name == "OD 600"))
        assert mapping is not None
        study.run_id = source.run_id
        study.data_source_id = source.id
        study.mapping_id = mapping.id
        study.file_id = source.uploaded_file_id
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

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        if operation.path == "/api/data/normalized":
            case.query = {**(case.query or {}), "run_id": identifiers["run_id"][0]}
        check_case(case, client, prepare=prepare, known=_known(identifiers))

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        if operation.path == "/api/data/normalized":
            case.query = {**(case.query or {}), "run_id": identifiers["run_id"][1]}
        check_case(case, client, prepare=prepare, known=_known(identifiers))

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare, known=_known(identifiers))

    valid()
    if operation.path_parameters or operation.path == "/api/data/normalized":
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


MISSING_OPERATIONS = [op for op in OPERATIONS if op.path_parameters]
MISSING_ISSUES = {
    'GET /api/data-sources/{data_source_id}/metric-mappings': 1648,
    'GET /api/data/{file_id}': 1640,
    'POST /api/ingestions/{data_source_id}/reprocess': 1649,
    'GET /api/ingestions/{job_id}': 1642,
    'POST /api/metric-mappings/{mapping_id}/confirm': 1650,
    'GET /api/runs/{run_id}/ingestions': 1645,
    'GET /api/runs/{run_id}/metric-mappings': 1647,
    'POST /api/ingestions/{job_id}/retry': 1643,
    'PATCH /api/metric-mappings/{mapping_id}': 1650,
}


def _known(identifiers):
    def missing_resource(case, response):
        return (
            response.status_code == 404 and response.json() == {"detail": {"code": "not_found"}}
            and (any(value == identifiers[name][1]
                     for name, value in (case.path_parameters or {}).items())
                 or (case.operation.path == "/api/data/normalized"
                     and (case.query or {}).get("run_id") != identifiers["run_id"][0]))
        )

    def quality_filter(case, response):
        if case.operation.path not in {"/api/data/normalized", "/api/data/{file_id}"}:
            return False
        detail = response.json().get("detail") if response.status_code == 422 else None
        return isinstance(detail, str) and (
            detail == "quality filter must include at least one of good, suspect, bad"
            or detail.startswith("quality must be one of: good, suspect, bad (got ")
        )

    def mapping_identity(case, response):
        detail = response.json().get("detail") if response.status_code == 422 else None
        return (operation_key(case.operation) == "PATCH /api/metric-mappings/{mapping_id}"
                and isinstance(detail, dict)
                and detail.get("code") in {"unit_not_found", "metric_not_found"})

    def ingestion_conflict(case, response):
        expected = {
            "POST /api/ingestions/{job_id}/retry": "ingestion_not_retryable",
            "POST /api/ingestions/{data_source_id}/reprocess": "ingestion_already_active",
        }.get(operation_key(case.operation))
        return (expected is not None and response.status_code == 409
                and response.json().get("detail", {}).get("code") == expected)

    def parser_error(case, response):
        return (operation_key(case.operation) in {
            "PATCH /api/metric-mappings/{mapping_id}",
            "POST /api/metric-mappings/{mapping_id}/confirm",
        } and isinstance(case.body, bytes)
            and _invalid_utf8(case.body)
            and response.status_code == 400
            and response.json() == {"detail": "There was an error parsing the body"})

    def ingestion_status(case, response):
        status = (case.query or {}).get("status", [])
        return (operation_key(case.operation) == "GET /api/ingestions"
                and any("\x00" in value for value in status)
                and response.status_code == 500 and response.text == "Internal Server Error")

    return (
        ("undeclared-status", missing_resource), ("body-schema", quality_filter),
        ("body-schema", mapping_identity), ("undeclared-status", ingestion_conflict),
        ("undeclared-status", parser_error), ("server-error", ingestion_status),
        ("undeclared-status", ingestion_status),
    )


@pytest.mark.parametrize("operation", [registered(op, marks=pytest.mark.xfail(
    strict=True, reason=f"#{MISSING_ISSUES[operation_key(op)]}: undeclared missing resource 404",
)) for op in MISSING_OPERATIONS])
def test_pin_missing_resource(operation, ingestion_study, authed_client, ids):
    study = ingestion_study
    identifiers = ids(study, run_id=study.run_id, metric_id=study.metric_id)
    kwargs = {"path_parameters": {p.name: identifiers[p.name][1] for p in operation.path_parameters},
              "headers": {**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())}}
    if operation.method == "patch":
        kwargs["body"] = {}
        kwargs["media_type"] = "application/json"
    check_case(operation.Case(**kwargs), authed_client(study))


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: quality refusal detail is a string; #1639")
@pytest.mark.parametrize("operation", [registered(schema[path]["get"]) for path in (
    "/api/data/normalized", "/api/data/{file_id}",
)])
def test_pin_quality_filter(operation, ingestion_study, authed_client):
    study = ingestion_study
    query = {"quality": ""}
    kwargs = {}
    if operation.path_parameters:
        kwargs["path_parameters"] = {"file_id": str(study.file_id)}
    else:
        query["run_id"] = str(study.run_id)
    check_case(operation.Case(query=query, headers=authorized_headers(study.actor), **kwargs), authed_client(study))


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: mapping identity refusal detail is an object; #1646")
@pytest.mark.parametrize("field,value", [("unit_id", "00000000-0000-4000-8000-000000000099"),
                                        ("measurement_type_code", "missing-contract-metric")])
def test_pin_mapping_identity(field, value, ingestion_study, authed_client):
    study = ingestion_study
    operation = schema["/api/metric-mappings/{mapping_id}"]["patch"]
    check_case(operation.Case(
        path_parameters={"mapping_id": str(study.mapping_id)}, body={field: value}, media_type="application/json",
        headers={**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())},
    ), authed_client(study))


def test_pin_ingestion_offset(ingestion_study, authed_client):
    study = ingestion_study
    response = check_case(schema["/api/ingestions"]["get"].Case(
        query={"offset": 9223372036854775808}, headers=authorized_headers(study.actor),
    ), authed_client(study))
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "offset"]


@pytest.mark.parametrize("path,parent", [
    ("/api/runs/{run_id}/metric-mappings", "run_id"),
    ("/api/data-sources/{data_source_id}/metric-mappings", "data_source_id"),
])
def test_pin_mapping_offset_overflow(path, parent, ingestion_study, authed_client):
    study = ingestion_study
    response = check_case(schema[path]["get"].Case(
        path_parameters={parent: str(getattr(study, parent))},
        query={"offset": 9223372036854775808}, headers=authorized_headers(study.actor),
    ), authed_client(study))
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "offset"]


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: completed ingestion retry 409; #1644")
def test_pin_retry_completed(ingestion_study, authed_client):
    study = ingestion_study
    check_case(schema["/api/ingestions/{job_id}/retry"]["post"].Case(
        path_parameters={"job_id": str(study.job_id)},
        headers={**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())},
    ), authed_client(study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: normalized missing run 404; #1638")
def test_pin_normalized_missing_run(ingestion_study, authed_client):
    check_case(schema["/api/data/normalized"]["get"].Case(
        query={"run_id": "00000000-0000-4000-8000-000000000099"},
        headers=authorized_headers(ingestion_study.actor),
    ), authed_client(ingestion_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: repeated reprocess 409; #1641")
def test_pin_reprocess_active(ingestion_study, authed_client):
    study = ingestion_study
    client = authed_client(study)
    operation = schema["/api/ingestions/{data_source_id}/reprocess"]["post"]
    case = operation.Case(path_parameters={"data_source_id": str(study.data_source_id)},
                          headers={**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())})
    first = client.request(**case.as_transport_kwargs(base_url="http://testserver"))
    assert first.status_code == 202, first.text
    case.headers["Idempotency-Key"] = str(uuid4())
    check_case(case, client)



def _invalid_utf8(body):
    try:
        body.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: invalid UTF-8 JSON parser 400; #1561")
@pytest.mark.parametrize("operation", [registered(schema[path][method]) for path, method in (
    ("/api/metric-mappings/{mapping_id}", "patch"),
    ("/api/metric-mappings/{mapping_id}/confirm", "post"),
)])
def test_pin_mapping_utf8(operation, ingestion_study, authed_client):
    study = ingestion_study
    check_case(operation.Case(
        path_parameters={"mapping_id": str(study.mapping_id)}, body=b"\x80", media_type="application/json",
        headers={**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())},
    ), authed_client(study), invalid_body=True)


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: NUL ingestion status reaches Postgres; #1651")
def test_pin_ingestion_status_nul(ingestion_study, authed_client):
    study = ingestion_study
    check_case(schema["/api/ingestions"]["get"].Case(
        query={"status": ["\x00"]}, headers=authorized_headers(study.actor),
    ), authed_client(study))
