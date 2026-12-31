import io
import json
import zipfile
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import AnalysisRun, ResponseJob, Run, ScientificInputManifest
from app.workers.response_control import QUANTITY_KIND
from tests.response_fixtures import _spec, claim_response, publish_next_response, run_claimed
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study

pytestmark = pytest.mark.integration


def _declare(study):
    path = f"/api/runs/{study.run_id}/quantities"
    spec = _spec(study.catalogue, "sample_mean:v1")
    preview = study.client.post(path + "/preview", json=spec)
    assert preview.status_code == 200, preview.text
    body = {"action": "declare", "name": "Mean", "spec": spec, "review": preview.json()["review"]}
    response = study.client.post(path, json=body, headers={"Idempotency-Key": str(uuid4())})
    assert response.status_code == 200, response.text
    return path


def test_same_retained_result_on_run_and_experiment(
    retained_study, monkeypatch, api_client, principal_factory
):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    response = publish_next_response(study)
    path = _declare(study)
    claim = claim_response(study.engine, QUANTITY_KIND)
    assert run_claimed(claim, database_url=study.database_url, storage_root=study.root) is None
    (result,) = study.client.get(path).json()
    cell = study.client.get(f"/api/experiments/{study.experiment_id}/matrix").json()["rows"][0][
        "cells"
    ][0]
    assert result["published"]["value"]["result"]["value"] == cell["scalar"]["value"] == 2
    assert result["published"]["stale_reasons"] == []
    with Session(study.engine) as db:
        job = db.get_one(ResponseJob, response.job_id)
        analysis = db.get_one(AnalysisRun, job.analysis_run_id)
        experiment = db.get_one(ScientificInputManifest, analysis.input_manifest_id)
        run = db.get_one(ScientificInputManifest, UUID(result["published"]["manifest_id"]))
        expected = {c["key"]: c for c in experiment.context["choices"]}
        evidence = {c["key"]: c for c in run.context["choices"]}
        assert evidence["result_method_and_version"] == expected["result_method_and_version"]
        assert evidence["raw_reading_immutable"] == expected["raw_reading_immutable"]
        assert {k: v["value"] for k, v in evidence.items()} == {
            k: v["value"] for k, v in expected.items()
        }
    page = study.client.get(
        path + "/readings", params={"analysis_id": result["published"]["analysis_run_id"]}
    )
    assert page.status_code == 200, page.text
    assert [item["value"] for item in page.json()["readings"]] == [1, 3, 8, None]
    assert page.json()["plots"][0]["points"] == [[0, 1], [1, 3]]
    bundle = study.client.get(f"/api/runs/{study.run_id}/export?include=metadata")
    assert bundle.status_code == 200, bundle.text
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        (exported,) = json.loads(archive.read("run.json"))["quantities"]
    assert exported["published"]["analysis_result_id"] == result["published"]["analysis_result_id"]
    assert exported["published"]["value"]["result"]["value"] == 2
    admin = principal_factory("admin", id=DEVELOPER_USER_ID, workspace_id=DEVELOPMENT_SANDBOX_ID)
    workspace = api_client(authorization=admin).get("/api/workspace-export")
    assert workspace.status_code == 200, workspace.text
    with zipfile.ZipFile(io.BytesIO(workspace.content)) as archive:
        document = json.loads(archive.read(f"runs/{study.run_id}/run.json"))
    assert document["quantities"] == [exported]


def test_same_spec_needs_a_new_review_after_the_run_changes(retained_study, monkeypatch):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    path = f"/api/runs/{study.run_id}/quantities"
    spec = _spec(study.catalogue, "sample_mean:v1")
    review = study.client.post(path + "/preview", json=spec).json()["review"]
    with Session(study.engine) as db, db.begin():
        db.get_one(Run, study.run_id).data_revision += 1
    response = study.client.post(
        path,
        json={"action": "declare", "name": "Mean", "spec": spec, "review": review},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "quantity_review_changed"
    assert study.client.get(path).json() == []


def test_removed_declaration_fences_a_claim(retained_study, monkeypatch):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    path = _declare(study)
    claim = claim_response(study.engine, QUANTITY_KIND)
    response = study.client.post(
        path,
        json={"action": "remove", "current_job_id": str(claim.job_id), "change_reason": "cleanup"},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 200, response.text
    refusal = run_claimed(claim, database_url=study.database_url, storage_root=study.root)
    assert refusal is not None and refusal.code == "spec_version_stale"
    assert study.client.get(path).json() == []


def test_edit_requires_its_own_review_and_keeps_the_previous_result(retained_study, monkeypatch):
    study = retained_study
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.root))
    path = _declare(study)
    claim = claim_response(study.engine, QUANTITY_KIND)
    assert run_claimed(claim, database_url=study.database_url, storage_root=study.root) is None
    (before,) = study.client.get(path).json()
    edit = {
        "action": "edit",
        "name": "Maximum",
        "current_job_id": before["job_id"],
        "spec": _spec(study.catalogue, "max:v1"),
        "review": study.client.post(path + "/preview", json=before["spec"]).json()["review"],
        "change_reason": "cleanup",
    }
    refused = study.client.post(path, json=edit, headers={"Idempotency-Key": str(uuid4())})
    assert refused.status_code == 409, refused.text
    edit["review"] = study.client.post(path + "/preview", json=edit["spec"]).json()["review"]
    saved = study.client.post(path, json=edit, headers={"Idempotency-Key": str(uuid4())})
    assert saved.status_code == 200, saved.text
    (pending,) = study.client.get(path).json()
    assert pending["id"] == before["id"]
    assert pending["published"]["value"]["result"]["value"] == 2
    assert pending["published"]["stale_reasons"] == ["spec_changed", "method_changed"]
    claim = claim_response(study.engine, QUANTITY_KIND)
    assert run_claimed(claim, database_url=study.database_url, storage_root=study.root) is None
    (after,) = study.client.get(path).json()
    assert after["published"]["value"]["result"]["value"] == 3
    assert after["published"]["stale_reasons"] == []
