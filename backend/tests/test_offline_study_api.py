"""An author can return native requests without installing the web application."""

import json
import subprocess
import sys
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.models.domain import Run
from app.portable.fermplot.draft import comparison_requests
from app.schemas.artifacts import KpiSpec
from tests.analysis_plan_fixtures import effects_artifact_spec
from tests.analysis_plan_fixtures import enable_effects_artifacts as enable_effects_artifacts
from tests.analysis_plan_fixtures import study as study
from tests.artifact_fixtures import _created_artifact, _detail
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("enable_effects_artifacts")]


def test_export_to_example_to_native_previews(study, tmp_path):
    study.refresh(study.run_ids)
    matrix = study.client.get(
        study.root + "/export",
        params={"representation": "matrix", "limit": 200, "condition_kind": "planned"},
    )
    assert matrix.status_code == 200, matrix.text
    source = tmp_path / "matrix.json"
    source.write_bytes(matrix.content)
    draft = tmp_path / "draft.json"
    effects = study.effects()
    subprocess.run(
        [sys.executable, "-m", "fermplot.example", source, effects["response_id"], draft],
        cwd=Path(__file__).parents[1] / "app/portable",
        check=True,
    )
    requests = json.loads(draft.read_bytes())["requests"]
    means, fit = [
        study.client.post("/api/artifacts/preview", json=requests[key])
        for key in ("means", "effects")
    ]
    assert means.status_code == 200, means.text
    assert fit.status_code == 200, fit.text
    assert fit.json()["payload"]["response"] == effects
    assert sum(row["eligible_count"] for row in means.json()["payload"]["treatments"]) == len(
        study.run_ids
    )

    body = {"experiment_id": str(study.experiment_id), "draft_json": draft.read_text()}
    checked = study.client.post("/api/artifacts/review", json=body)
    assert checked.status_code == 200, checked.text
    review = checked.json()
    assert review["effects"] == effects
    assert review["kpi"] == means.json()["payload"]
    assert not review["changes"]
    assert all(row["analysis_result_id"] and not row["changes"] for row in review["runs"])

    document = json.loads(draft.read_bytes())
    pin = document["selection"]["runs"][0]
    pin["declaration"] = {"kind": "grouped", "group": "Pair"}
    edited = study.client.post(
        "/api/artifacts/review", json={**body, "draft_json": json.dumps(document)}
    ).json()
    assert edited["effects"] == effects
    changed = next(row for row in edited["runs"] if row["draft_declaration"])
    assert changed["run_id"] == pin["run_id"]
    assert changed["replicate"] == "independent"

    document["requests"]["means"]["spec"]["value"] = 99
    refused = study.client.post(
        "/api/artifacts/review", json={**body, "draft_json": json.dumps(document)}
    )
    assert refused.status_code == 422


def test_saved_selection_requires_explicit_whole_study_preview(study):
    study.refresh(study.run_ids)
    requests = comparison_requests(study.experiment_id, UUID(study.effects()["response_id"]))
    spec = KpiSpec.model_validate(requests["means"]["spec"]).model_dump(mode="json")
    selected = [str(run) for run in study.run_ids[:2]]
    spec["query"]["run_ids"] = selected
    saved = _detail(study, _created_artifact(study, spec))["head_materialization"]
    body = {"materialization_id": saved["id"]}
    result = study.client.post("/api/artifacts/review", json=body)
    assert result.status_code == 200, result.text
    review = result.json()
    assert set(review["original"]) == set(selected)
    assert len(review["outside"]) == 2
    assert review["effects"] is None
    assert review["kpi"] == saved["payload"]
    whole = study.client.post("/api/artifacts/review", json={**body, "whole_current": True})
    assert whole.json()["effects"] == study.effects()
    assert whole.json()["kpi"]["eligible_count"] == 4


def test_stale_input_withholds_fit_but_shows_remaining_evidence(study):
    study.refresh(study.run_ids)
    saved = _detail(study, _created_artifact(study, effects_artifact_spec(study)))
    with Session(study.engine) as db, db.begin():
        db.get_one(Run, study.run_ids[0]).data_revision += 1
    result = study.client.post(
        "/api/artifacts/review", json={"materialization_id": saved["head_materialization"]["id"]}
    )
    assert result.status_code == 200, result.text
    review = result.json()
    assert review["effects"]["withheld"] == "responses_not_current"
    assert review["kpi"]["eligible_count"] == 3
    changed = next(row for row in review["runs"] if row["exclusion"] == "stale")
    assert changed["run_id"] == str(study.run_ids[0])
    assert "Run data" in changed["changes"]
