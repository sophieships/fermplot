"""Golden-contract cases for uploaded mappings and ingestion reads and commands."""

from pathlib import Path
from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.endpoints import upload
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID, membership_id
from app.models.domain import DataSource, MeasurementType, MetricMapping, Role, WorkspaceMembership
from app.workers.ingestion import IngestionWorker
from tests.contract_conformance._harness import (
    authorized_headers, cases, check_case, operation_key, operations, registered, schema, settings,
)
from tests.test_dimensionless_review_api import register_unitless_plan
from tests.upload_fixtures import _plain_upload, _upload_capacity

pytestmark = pytest.mark.integration
OPERATIONS = [op for tag in ("metric-mappings", "ingestion", "data", "catalogue")
              for op in operations(tag=tag)]


@pytest.fixture
def ingestion_study(series_study, authed_client, principal_factory, monkeypatch, tmp_path, write_csv):
    """Upload and ingest a real source under persisted workspace-admin authority."""
    study = series_study
    with Session(study.engine) as db:
        membership = db.get(WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID))
        membership.role_id = db.scalar(select(Role.id).where(Role.name == "admin"))
        metric = db.scalar(select(MeasurementType).where(MeasurementType.code == "od_600"))
        metric.is_reviewed = True
        db.commit()
    study.actor = principal_factory(
        "admin", id=DEVELOPER_USER_ID, principal_type="user", roles=["admin"],
        workspace_id=DEVELOPMENT_SANDBOX_ID,
    )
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
    register_unitless_plan(("od_600",))
    assert str(study.job_id) == payload["job_id"]
    return study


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

    def ingestion_offset(case, response):
        return (operation_key(case.operation) == "GET /api/ingestions"
                and response.status_code == 500
                and response.text == "Internal Server Error"
                and int((case.query or {}).get("offset", 0)) > 9223372036854775807)

    def ingestion_conflict(case, response):
        expected = {
            "POST /api/ingestions/{job_id}/retry": "ingestion_not_retryable",
            "POST /api/ingestions/{data_source_id}/reprocess": "ingestion_already_active",
            "POST /api/runs/{run_id}/dimensionless-review/{metric_id}": "unitless_review_changed",
        }.get(operation_key(case.operation))
        return (expected is not None and response.status_code == 409
                and response.json().get("detail", {}).get("code") == expected)

    return (
        ("undeclared-status", missing_resource), ("body-schema", quality_filter),
        ("body-schema", mapping_identity), ("server-error", ingestion_offset),
        ("undeclared-status", ingestion_offset), ("undeclared-status", ingestion_conflict),
    )


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: missing resource 404; issue TBD")
@pytest.mark.parametrize("operation", [registered(op) for op in MISSING_OPERATIONS])
def test_pin_missing_resource(operation, ingestion_study, authed_client, ids):
    study = ingestion_study
    identifiers = ids(study, run_id=study.run_id, metric_id=study.metric_id)
    kwargs = {"path_parameters": {p.name: identifiers[p.name][1] for p in operation.path_parameters},
              "headers": {**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())}}
    if operation.method == "patch":
        kwargs["body"] = {}
        kwargs["media_type"] = "application/json"
    elif "dimensionless-review/{metric_id}" in operation.path and operation.method == "post":
        kwargs["body"] = {"dimensionless": True, "manifest_digest": "0" * 64}
        kwargs["media_type"] = "application/json"
    check_case(operation.Case(**kwargs), authed_client(study))


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: quality refusal detail is a string; issue TBD")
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


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: mapping identity refusal detail is an object; issue TBD")
@pytest.mark.parametrize("field,value", [("unit_id", "00000000-0000-4000-8000-000000000099"),
                                        ("measurement_type_code", "missing-contract-metric")])
def test_pin_mapping_identity(field, value, ingestion_study, authed_client):
    study = ingestion_study
    operation = schema["/api/metric-mappings/{mapping_id}"]["patch"]
    check_case(operation.Case(
        path_parameters={"mapping_id": str(study.mapping_id)}, body={field: value}, media_type="application/json",
        headers={**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())},
    ), authed_client(study))


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: offset exceeds Postgres bigint; issue TBD")
def test_pin_ingestion_offset(ingestion_study, authed_client):
    study = ingestion_study
    check_case(schema["/api/ingestions"]["get"].Case(
        query={"offset": 9223372036854775808}, headers=authorized_headers(study.actor),
    ), authed_client(study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: completed ingestion retry 409; issue TBD")
def test_pin_retry_completed(ingestion_study, authed_client):
    study = ingestion_study
    check_case(schema["/api/ingestions/{job_id}/retry"]["post"].Case(
        path_parameters={"job_id": str(study.job_id)}, headers=authorized_headers(study.actor),
    ), authed_client(study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: normalized missing run 404; issue TBD")
def test_pin_normalized_missing_run(ingestion_study, authed_client):
    check_case(schema["/api/data/normalized"]["get"].Case(
        query={"run_id": "00000000-0000-4000-8000-000000000099"},
        headers=authorized_headers(ingestion_study.actor),
    ), authed_client(ingestion_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: repeated reprocess 409; issue TBD")
def test_pin_reprocess_active(ingestion_study, authed_client):
    study = ingestion_study
    client = authed_client(study)
    operation = schema["/api/ingestions/{data_source_id}/reprocess"]["post"]
    case = operation.Case(path_parameters={"data_source_id": str(study.data_source_id)},
                          headers=authorized_headers(study.actor))
    first = client.request(**case.as_transport_kwargs(base_url="http://testserver"))
    assert first.status_code == 202, first.text
    check_case(case, client)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: dimensionless stale manifest 409; issue TBD")
def test_pin_dimensionless_manifest(ingestion_study, authed_client):
    study = ingestion_study
    operation = schema["/api/runs/{run_id}/dimensionless-review/{metric_id}"]["post"]
    check_case(operation.Case(
        path_parameters={"run_id": str(study.run_id), "metric_id": str(study.metric_id)},
        body={"dimensionless": True, "manifest_digest": "0" * 64}, media_type="application/json",
        headers=authorized_headers(study.actor),
    ), authed_client(study))
