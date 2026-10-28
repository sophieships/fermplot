"""Golden-contract cases for uploaded mappings and ingestion reads and commands."""

from pathlib import Path
from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.endpoints import upload
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID, membership_id
from app.models.domain import DataSource, MetricMapping, Role, WorkspaceMembership
from app.workers.ingestion import IngestionWorker
from tests.contract_conformance._harness import (
    authorized_headers, cases, check_case, operations, registered, settings,
)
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
        mapping = db.scalar(select(MetricMapping).where(MetricMapping.data_source_id == source.id))
        assert mapping is not None
        study.run_id = source.run_id
        study.data_source_id = source.id
        study.mapping_id = mapping.id
        study.file_id = source.uploaded_file_id
        study.job_id = job.id
        study.metric_id = mapping.measurement_type_id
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
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()
