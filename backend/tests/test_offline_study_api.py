"""An author can return native requests without installing the web application."""

import json
import subprocess
import sys
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.models.domain import Run
from app.portable.fermplot.draft import EffectsCitation, MeanCitation, comparison_requests
from app.portable.fermplot.study import Study
from app.schemas.artifacts import KpiSpec
from tests.analysis_plan_fixtures import effects_artifact_spec, refresh_effects_values
from tests.analysis_plan_fixtures import enable_effects_artifacts as enable_effects_artifacts
from tests.analysis_plan_fixtures import study as study
from tests.artifact_fixtures import _created_artifact, _detail
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("enable_effects_artifacts")]


@pytest.mark.parametrize("study", [("raw", "descriptive", "seeded")], indirect=True)
def test_export_to_example_to_native_previews(study, tmp_path):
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
    assert "Supply neither answers nor run subsets" in refused.json()["detail"]["message"]


def _planned_draft(study, *, factor_version_ids=None, **options):
    params = {"representation": "matrix", "condition_kind": "planned"}
    if factor_version_ids is not None:
        params["factor_version_ids"] = json.dumps(factor_version_ids)
    matrix = study.client.get(study.root + "/export", params=params)
    assert matrix.status_code == 200, matrix.text
    exported = Study.model_validate_json(matrix.content)
    draft = exported.compare(
        exported.matrix.responses[0].id, question="Which treatment has the higher mean?", **options
    )
    return {"experiment_id": str(study.experiment_id), "draft_json": draft.model_dump_json()}


def _review(study, body):
    result = study.client.post("/api/artifacts/review", json=body)
    assert result.status_code == 200, result.text
    return result.json()


@pytest.mark.parametrize("study", [("raw", "descriptive", "seeded")], indirect=True)
def test_reviews_keep_the_original_execution_after_two_reruns(study):
    draft = _planned_draft(study)
    spec = json.loads(draft["draft_json"])["requests"]["means"]["spec"]
    saved = _detail(study, _created_artifact(study, spec))["head_materialization"]
    run = study.run_ids[0]
    for _ in range(2):
        with Session(study.engine) as db, db.begin():
            db.get_one(Run, run).data_revision += 1
        study.refresh([run])

    history = study.client.get(
        study.root + f"/responses/{spec['response_id']}/history", params={"run_id": str(run)}
    )
    current, _, original = history.json()["entries"]
    for request in (draft, {"materialization_id": saved["id"]}):
        review = _review(study, request)
        row = next(row for row in review["runs"] if row["run_id"] == str(run))
        assert row["original_analysis_run_id"] == original["analysis_run_id"]
        assert row["analysis_run_id"] == current["analysis_run_id"]
        assert "Retained result" in row["changes"]


@pytest.mark.parametrize("study", [("raw", "descriptive", "seeded")], indirect=True)
def test_unavailable_original_run_keeps_the_current_condition_source(study):
    draft = _planned_draft(study)
    study.write("POST", f"/runs/{study.run_ids[-1]}/unassign", {"reason": "Wrong execution"})
    review = _review(study, draft)
    assert review["missing"] == [str(study.run_ids[-1])]
    assert review["condition_kind"] == "planned"
    assert review["kpi"] is None


def test_invalid_draft_feedback_does_not_echo_file_contents(study):
    draft = _planned_draft(study)
    document = json.loads(draft["draft_json"])
    citation = {"request": "means", "field": "value", "levels": ["private level"]}
    unpinned = {**document, "narrative": [citation]}
    document["narrative"] = [{"request": "private request"}]
    for text, hint in [
        (json.dumps(document), "Check the draft’s narrative field"),
        (json.dumps(unpinned), "Cite one level per pinned categorical factor version"),
        ('{"private key": 1, "private key": 2}', "valid JSON draft"),
    ]:
        result = study.client.post("/api/artifacts/review", json={**draft, "draft_json": text})
        assert result.status_code == 422
        assert hint in result.json()["detail"]["message"]
        assert "private" not in result.text


@pytest.mark.parametrize("study", ["replicate-review"], indirect=True)
def test_five_runs_keep_their_means_when_two_replicates_change_kind(study):
    refresh_effects_values(study, [11.8, 12.2, 3.0, 8.0, 8.2])
    draft = _planned_draft(study)
    original = _review(study, draft)
    original_fit = original["effects"]["fit"]
    saved = _detail(study, _created_artifact(study, effects_artifact_spec(study)))
    retained = saved["head_materialization"]
    assert retained["payload"]["response"]["fit"] == original_fit
    assert len(original_fit["units"]) == 5
    assert {c["levels"][0]: c["estimate"] for c in original_fit["cells"]} == pytest.approx(
        {"A": 9, "B": 8.1}
    )

    units = study.client.get(study.root + "/design-units").json()["units"]

    def declare_pair(kind, group):
        study.write(
            "PUT",
            "/design-units",
            {
                "units": [
                    {"id": u["id"], "replicate_kind": kind, "replicate_group": group}
                    for u in units
                    if u["position"] in (1, 2)
                ]
            },
        )

    declare_pair("grouped", "Pair")
    review = _review(study, draft)
    assert len(review["runs"]) == 5
    for run in review["runs"]:
        assert run["original_analysis_run_id"] == run["analysis_run_id"] is not None
    pair = {str(study.run_ids[0]), str(study.run_ids[1])}
    changed = [run for run in review["runs"] if run["changes"]]
    assert {run["run_id"] for run in changed} == pair
    for run in changed:
        assert run["changes"] == ["Replicate declaration"]
        assert run["draft_declaration"] == {"kind": "independent", "group": None}
        assert (run["replicate"], run["group"]) == ("grouped", "Pair")
    assert review["kpi"] == original["kpi"]
    assert {t["levels"][0]["level"]: t["value"] for t in review["kpi"]["treatments"]} == {
        "A": 9,
        "B": 8.1,
    }
    fit = review["effects"]["fit"]
    replay = _review(study, {"materialization_id": retained["id"]})
    assert replay["effects"]["fit"] == fit
    assert len(fit["units"]) == 4
    grouped = next(unit for unit in fit["units"] if set(unit["run_ids"]) == pair)
    assert (grouped["value_count"], grouped["response"]) == (2, 12)
    assert {c["levels"][0]: c["estimate"] for c in fit["cells"]} == pytest.approx(
        {"A": 7.5, "B": 8.1}
    )

    grouped_draft = _planned_draft(study)
    declare_pair("independent", None)
    restored = _review(study, grouped_draft)
    assert restored["effects"]["fit"] == original_fit
    assert restored["kpi"] == original["kpi"]
    changes = [run for run in restored["runs"] if run["changes"]]
    assert {run["run_id"] for run in changes} == pair
    for run in changes:
        assert run["draft_declaration"] == {"kind": "grouped", "group": "Pair"}
        assert (run["replicate"], run["group"]) == ("independent", None)


@pytest.mark.parametrize("study", ["categorical-factorial"], indirect=True)
def test_reordering_factors_keeps_the_cited_versions_and_treatment(study):
    refresh_effects_values(study, [3, 10, 30, 4, 3, 10, 30, 4])
    dose, feed = study.client.get(study.root + "/factors").json()["factors"]
    draft = _planned_draft(
        study,
        factor_version_ids=[dose["active_version"]["id"], feed["active_version"]["id"]],
        narrative=[
            MeanCitation(request="means", field="value", levels=["A", "B"]),
            EffectsCitation(request="effects", field="estimate", levels=["A", "B"]),
        ],
    )
    saved = _detail(study, _created_artifact(study, effects_artifact_spec(study)))
    selection = saved["head_materialization"]["input_manifest"]["selection"]
    versions = selection["effects_factor_version_ids"]
    study.write(
        "PUT",
        "/factors",
        {"factors": [{"id": dose["id"], "position": 2}, {"id": feed["id"], "position": 1}]},
    )

    review = _review(study, draft)
    assert review["note"]["factor_version_ids"] == [versions["Dose"], versions["Feed"]]
    assert review["effects_factor_version_ids"] == versions
    fit = review["effects"]["fit"]
    assert fit["factors"] == ["Feed", "Dose"]
    assert next(c["estimate"] for c in fit["cells"] if c["levels"] == ["B", "A"]) == pytest.approx(
        10
    )
    treatment = next(t for t in review["kpi"]["treatments"] if t["value"] == 10)
    assert [(item["factor_version_id"], item["level"]) for item in treatment["levels"]] == [
        (versions["Feed"], "B"),
        (versions["Dose"], "A"),
    ]


@pytest.mark.parametrize("study", [("raw", "descriptive", "seeded")], indirect=True)
def test_saved_selection_requires_explicit_whole_study_preview(study):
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

    matrix = study.client.get(study.root + "/export", params={"representation": "matrix"})
    assignments = []
    for row in Study.model_validate_json(matrix.content).matrix.rows:
        if row.unit and str(row.id) in selected:
            cell = {"unit_id": str(row.unit.id), "factor_id": str(row.unit.conditions[0].factor_id)}
            assignments.append(
                {**cell, "kind": "recorded", "value_numeric": "10", "provenance": "Log"}
            )
            assignments.append({**cell, "kind": "planned", "clear": True})
    study.write("PUT", "/conditions", {"assignments": assignments})
    refused = study.client.post("/api/artifacts/review", json=body)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "review_conditions_unsupported"
    assert refused.json()["detail"]["can_preview_whole"] is True
    whole = study.client.post("/api/artifacts/review", json={**body, "whole_current": True})
    assert whole.json()["kpi"]["eligible_count"] == 2
    assert whole.json()["condition_kind"] == "planned"


@pytest.mark.parametrize("study", [("raw", "descriptive", "seeded")], indirect=True)
def test_stale_input_withholds_fit_but_shows_remaining_evidence(study):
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


@pytest.mark.parametrize("study", [("raw", "descriptive", "seeded")], indirect=True)
def test_review_cannot_switch_condition_source_when_a_partial_plan_appears(study):
    matrix = study.client.get(study.root + "/export", params={"representation": "matrix"})
    draft = Study.model_validate_json(matrix.content).compare(
        study.effects()["response_id"], question="Compare the planned levels"
    )
    body = {"experiment_id": str(study.experiment_id), "draft_json": draft.model_dump_json()}
    cells = [
        {"unit_id": item["unit_id"], "factor_id": item["factor_id"]}
        for item in study.client.get(study.root + "/conditions").json()["assignments"]
    ]
    study.write(
        "PUT",
        "/conditions",
        {
            "assignments": [
                {**cell, "kind": "recorded", "value_numeric": level, "provenance": "Log"}
                for cell, level in zip(cells, ("10", "10", "2", "2"), strict=True)
            ]
            + [{**cell, "kind": "planned", "clear": True} for cell in cells]
        },
    )
    changed = study.client.post("/api/artifacts/review", json=body)
    assert changed.status_code == 409, changed.text
    assert changed.json()["detail"]["can_preview_whole"] is False
    assert "Group by factor" in changed.json()["detail"]["message"]

    spec = draft.requests["means"]["spec"]
    saved = _detail(study, _created_artifact(study, spec))["head_materialization"]
    study.write(
        "PUT",
        "/conditions",
        {"assignments": [{**cells[0], "kind": "planned", "value_numeric": "2"}]},
    )
    recorded = study.client.get(
        study.root + "/export", params={"representation": "matrix", "condition_kind": "recorded"}
    )
    exported = Study.model_validate_json(recorded.content)
    with pytest.raises(ValueError, match="planned conditions"):
        exported.compare(draft.selection.response_id, question="Compare the recorded levels")

    for whole in (False, True):
        result = study.client.post(
            "/api/artifacts/review",
            json={"materialization_id": saved["id"], "whole_current": whole},
        )
        assert result.status_code == 409, result.text
        assert result.json()["detail"]["code"] == "review_conditions_unsupported"
        message = result.json()["detail"]["message"]
        assert "original condition source is recorded" in message
        assert "current source is planned" in message

    control = study.client.post("/api/artifacts/review", json=body)
    assert control.json()["kpi"]["eligible_count"] == 1
    unpinned = json.loads(body["draft_json"])
    del unpinned["selection"]["condition_kind"]
    result = study.client.post(
        "/api/artifacts/review", json={**body, "draft_json": json.dumps(unpinned)}
    )
    assert result.status_code == 422
    assert "planned conditions" in result.json()["detail"]["message"]

    study.write("POST", f"/runs/{study.run_ids[-1]}/unassign", {"reason": "Wrong execution"})
    missing = study.client.post("/api/artifacts/review", json={"materialization_id": saved["id"]})
    assert missing.status_code == 409, missing.text
    assert missing.json()["detail"]["code"] == "review_conditions_unsupported"
    assert missing.json()["detail"]["can_preview_whole"] is False
