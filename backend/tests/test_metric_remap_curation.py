"""What an applied, reversed, failed or refused metric remap leaves in PostgreSQL."""

from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import (
    AuditLog,
    CurationAction,
    MeasurementType,
    MetricMapping,
    Run,
    Unit,
)
from app.services.audit_context import AuditContext
from app.services.curation.remap_handler import RemapHandler, RemapTarget
from app.services.curation_errors import (
    CurationNotFoundError,
)
from tests.factories.access_requests import commit_workspace
from tests.factories.users import commit_membership, commit_user, session_authorization
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    create_run,
    ingest,
    keyed,
    mapping_for,
    prepare_ingest_env,
    remap_command_counts,
    run_ingestion_worker,
)

pytestmark = pytest.mark.integration

COLUMN = "Glucose (g/L)"


@pytest.fixture
def env(requires_postgres, client, monkeypatch, tmp_path):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    run_id = create_run("Remap curation")
    detail = ingest(
        client, auth, "remap.csv", f"Time (h),{COLUMN},pH\n0,13.0,7.0\n2,15.0,6.8\n", run_id
    )
    source_id = detail["data_source_id"]
    return SimpleNamespace(
        client=client,
        headers={"Authorization": auth},
        run_id=run_id,
        source_id=source_id,
        path=f"/api/curation/data-sources/{source_id}/columns/remap-metric",
    )


def _body(**target) -> dict:
    return {
        "column_name": COLUMN,
        "measurement_type_code": "product",
        "reason": "Column was titer",
        "change_reason": "data_curation",
        **target,
    }


def _finished_action(env, response) -> UUID:
    assert response.status_code == 202, response.text
    run_ingestion_worker()
    job = env.client.get(response.headers["Location"], headers=env.headers).json()
    assert job["status"] == "completed", job
    return UUID(job["curation_action_id"])


def _remap(env, **target) -> UUID:
    """Queue one remap, let the worker apply it, and return its action id."""
    response = env.client.post(env.path, json=_body(**target), headers=keyed(env.headers))
    return _finished_action(env, response)


def _reverse(env, action_id: UUID) -> UUID:
    response = env.client.post(
        f"/api/curation/actions/{action_id}/reverse",
        json={"reason": "Wrong target metric", "change_reason": "data_curation"},
        headers=keyed(env.headers),
    )
    return _finished_action(env, response)


def _mapping(env) -> dict:
    mapping = mapping_for(env.run_id, COLUMN)
    with SessionLocal() as db:
        unit = db.get(Unit, mapping.unit_id) if mapping.unit_id else None
        return {
            "metric": db.get_one(MeasurementType, mapping.measurement_type_id).code,
            "unit": unit.symbol if unit else None,
            "unit_origin": mapping.unit_origin,
            "method": mapping.resolution_method,
            "confirmed": mapping.is_confirmed,
        }


def _state(env) -> tuple:
    with SessionLocal() as db:
        revision = db.get_one(Run, UUID(env.run_id)).data_revision
    return _mapping(env), revision, remap_command_counts(env.source_id)


def _action(action_id: UUID) -> CurationAction:
    with SessionLocal() as db:
        return db.get_one(CurationAction, action_id)


@pytest.mark.core
def test_queueing_refuses_a_remap_the_job_would_fail_on(env):
    before = _state(env)

    def refused(**target):
        response = env.client.post(env.path, json=_body(**target), headers=keyed(env.headers))
        return response.status_code, response.json()["detail"]

    for target, status, code in (
        ({"unit_symbol": "furlong"}, 404, "not_found"),
        ({"measurement_type_code": "unlisted"}, 404, "not_found"),
        ({"confirm_mapping": False}, 422, "invalid_curation_request"),
    ):
        answered, detail = refused(**target)
        assert (answered, detail["code"]) == (status, code)
    answered, [error] = refused(unit_symbol="g/L", clear_unit=True)
    assert answered == 422
    assert "Use only one of unit_id, unit_symbol, or clear_unit" in error["msg"]
    assert _state(env) == before


@pytest.mark.core
def test_remap_stores_the_mapping_action_audit_and_revision(env):
    marked = env.client.post(
        "/api/curation/measurements/mark-invalid",
        json={
            "points": [{"data_source_id": env.source_id, "column_name": "pH", "row_index": 0}],
            "reason": "Probe fault",
            "change_reason": "data_curation",
        },
        headers=keyed(env.headers),
    )
    assert marked.status_code == 200, marked.text
    with SessionLocal() as db:
        mark_id = str(db.scalars(select(CurationAction.id)).one())
    before, revision, _counts = _state(env)

    action = _action(_remap(env, unit_symbol="mg/L"))

    assert _mapping(env) == {
        "metric": "product",
        "unit": "mg/L",
        "unit_origin": "mapping",
        "method": "manual",
        "confirmed": True,
    }
    mapping = mapping_for(env.run_id, COLUMN)
    assert (mapping.confidence, mapping.candidates_json) == (100.0, [])
    assert _state(env)[1] == revision + 1
    assert (action.action_type, action.status, action.workspace_id) == (
        "remap_metric",
        "applied",
        INGEST_WORKSPACE_ID,
    )
    assert action.target_identity == [
        {"kind": "column", "data_source_id": env.source_id, "column_name": COLUMN}
    ]
    assert action.before_state and action.after_state and action.audit_target_metadata
    assert action.before_state["mapping"]["measurement_type_code"] == before["metric"]
    assert action.after_state["mapping"]["measurement_type_code"] == "product"
    assert action.after_state["mapping"]["unit_origin"] == "mapping"
    job = action.after_state["reprocess_job"]
    assert (job["data_source_id"], job["status"]) == (env.source_id, "completed")
    assert job["curation_replay"] == {
        "replayed_action_ids": [mark_id],
        "orphaned_action_ids": [],
    }
    assert action.selection_query == {"data_source_id": env.source_id, "column_name": COLUMN}
    recorded = {
        "mapping_id": str(mapping.id),
        "data_source_id": env.source_id,
        "column_name": COLUMN,
        "run_ids": [env.run_id],
        "reprocess_job_id": job["id"],
        "reprocess_job_status": "completed",
        "affected_counts": {"raw_rows": 2, "curated_rows": 2},
    }
    assert action.audit_target_metadata.items() >= recorded.items()
    with SessionLocal() as db:
        audit = db.scalars(select(AuditLog).where(AuditLog.target_id == str(action.id))).one()
        assert (audit.workspace_id, audit.actor) == (INGEST_WORKSPACE_ID, action.actor)
        assert audit.after_json is not None
        assert audit.after_json["reprocess_job"] == job


@pytest.mark.core
def test_another_workspace_cannot_remap_or_reverse(env):
    action_id = _remap(env)
    annex = commit_workspace("annex", "Annex")
    outsider = commit_user("outsider@example.com")
    commit_membership(outsider, annex, "admin")
    headers = {"Authorization": session_authorization(outsider), "X-Workspace-ID": str(annex)}
    before = _state(env)

    refused = [
        env.client.post(env.path, json=_body(), headers=keyed(headers)),
        env.client.post(
            f"/api/curation/actions/{action_id}/reverse",
            json={"reason": "Not mine", "change_reason": "data_curation"},
            headers=keyed(headers),
        ),
    ]
    with SessionLocal() as db:
        mapping = db.get_one(MetricMapping, mapping_for(env.run_id, COLUMN).id)
        with pytest.raises(CurationNotFoundError):
            RemapHandler(db, workspace_id=annex).apply(
                mapping,
                ctx=AuditContext(actor_name="curator", source="test"),
                target=RemapTarget(measurement_type_code="ph"),
                reason="Column review",
            )
        db.rollback()

    for response in refused:
        assert response.status_code == 404, response.text
        assert COLUMN not in response.text
    assert _state(env) == before
