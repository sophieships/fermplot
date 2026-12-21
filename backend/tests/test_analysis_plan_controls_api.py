"""Comparison controls through design edits, published results and plan history."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.analysis_plans import ExperimentAnalysisPlanRevision
from app.models.domain import ExperimentChange
from tests.analysis_plan_fixtures import refresh_effects_values
from tests.analysis_plan_fixtures import study as study
from tests.migration_fixtures import _refused
from tests.planning_fixtures import (
    _binding_command,
    _design_edit,
    _design_seed,
    _duplicate_command,
    _execution_rows,
    _move_request,
)
from tests.planning_fixtures import planning as planning
from tests.response_fixtures import _etag
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plan_equivalence_api import _target
from tests.test_analysis_plans_api import DIFFERENCE, FACTORS, _new_experiment, _read, _revise

pytestmark = pytest.mark.integration


def _preview(client, experiment, body):
    response = client.post(
        f"/api/experiments/{experiment}/analysis-plan/control-preview", json=body
    )
    assert response.status_code == 200, response.text
    assert response.headers["ETag"] == _etag(client, experiment)
    return response.json()


def _values(control):
    return {item["factor_name"]: item["value"] for item in control["factors"]}


@pytest.mark.core
@pytest.mark.parametrize("study", ["quadratic"], indirect=True)
def test_control_switch_after_publication_keeps_the_original_comparison(study):
    client, experiment = study.client, study.experiment_id
    first, second, center, _ = client.get(study.root + "/design-units").json()["units"]
    study.write(
        "PUT",
        "/design-units",
        {
            "units": [
                {"id": first["id"], "sample_role": "control"},
                {"id": center["id"], "design_role": "factorial"},
            ]
        },
    )
    target = _target(study)
    response, factor = target["response_id"], target["factor_id"]
    document = {
        **DIFFERENCE,
        "effects_model": "main_effects",
        "factor_codings": [{"factor_id": factor, "coding": "categories"}],
        "equivalence_targets": [target],
        "response_limits": [{"response_id": response, "lower": 1.0}],
    }
    study.write("PUT", "/analysis-plan", {"document": document})
    original = _read(client, experiment)["current"]
    assert original["control"] == {
        "status": "identified",
        "factors": [{"factor_id": factor, "factor_name": "Dose", "value": "2"}],
    }
    assert not original["after_results"]
    refresh_effects_values(study, (4.0, 5.0, 6.0, 3.5))
    live = study.effects()
    assert {(e["adjustment"], e["reference"]) for e in live["fit"]["effects"]} == {("dunnett", "2")}
    batch = {
        "units": [
            {"id": first["id"], "sample_role": "treatment"},
            {"id": second["id"], "sample_role": "control"},
        ]
    }
    preview = _preview(client, experiment, batch)
    assert preview["changed"] and preview["before"] == original["control"]
    assert _values(preview["after"]) == {"Dose": "10"}
    assert _read(client, experiment)["current"] == original
    key, etag = str(uuid4()), _etag(client, experiment)
    saved = _design_edit(client, experiment, "design-units", batch, key=key, etag=etag)
    assert saved.status_code == 200, saved.text
    replay = _design_edit(client, experiment, "design-units", batch, key=key, etag=etag)
    assert replay.json() == saved.json()
    history = _read(client, experiment, offset=1, limit=1)
    assert history["revisions"] == [original]
    revised = history["current"]
    assert revised["revision"] == original["revision"] + 1
    assert revised["control"] == preview["after"]
    assert revised["document"] == document
    assert revised["changed_fields"] == [
        {"path": "/control", "before": original["control"], "after": revised["control"]}
    ]
    assert revised["after_results"] and revised["results_evidence"][response]["result_count"] == 4
    capture = client.get(study.root + "/effects/captures/" + revised["effects_captures"][response])
    assert capture.json()["response"] == live
    updated = study.effects()["fit"]
    assert {(e["adjustment"], e["reference"]) for e in updated["effects"]} == {("dunnett", "10")}
    assert not updated["equivalence"][0]["after_results"]
    with Session(study.engine) as db:
        row = db.get_one(ExperimentAnalysisPlanRevision, UUID(revised["id"]))
        change = db.get_one(ExperimentChange, row.change_id)
        assert change.operation == "experiment.units.edit"
        assert str(change.record_revision) == saved.json()["result"]["record_revision"]
        assert not row.response_limits[0].after_results


def test_incomplete_and_conflicting_controls_keep_other_factor_values(planning):
    client, _, _ = planning
    experiment, (ph, feed), (control, treatment) = _design_seed(client)
    a, b = control["id"], treatment["id"]
    cells = [
        {"unit_id": unit, "factor_id": factor["id"], "kind": "planned", field: value}
        for unit, factor, field, value in (
            (a, ph, "value_numeric", "6.500"),
            (b, ph, "value_numeric", "6.5"),
            (a, feed, "value_categorical", "A"),
            (b, feed, "value_categorical", "B"),
        )
    ]
    assert _design_edit(client, experiment, "conditions", {"assignments": cells}).status_code == 200
    add = {"units": [{"id": b, "sample_role": "control"}]}
    preview = _preview(client, experiment, add)
    assert _values(preview["before"]) == {"pH": "6.5", "Feed": "A"}
    assert preview["changed"] and preview["after"]["status"] == "ambiguous"
    assert _values(preview["after"]) == {"pH": "6.5", "Feed": None}
    assert _design_edit(client, experiment, "design-units", add).status_code == 200
    assert _read(client, experiment)["current"]["control"] == preview["after"]
    clear = {
        "assignments": [{"unit_id": b, "factor_id": ph["id"], "kind": "planned", "clear": True}]
    }
    assert _design_edit(client, experiment, "conditions", clear).status_code == 200
    assert _values(_read(client, experiment)["current"]["control"]) == {"pH": None, "Feed": None}
    retire = {"units": [{"id": b, "retire": True}]}
    assert _design_edit(client, experiment, "design-units", retire).status_code == 200
    assert _read(client, experiment)["current"]["control"] == preview["before"]
    assert (
        _design_edit(
            client, experiment, "factors", {"factors": [{"id": ph["id"], "retire": True}]}
        ).status_code
        == 200
    )
    assert _values(_read(client, experiment)["current"]["control"]) == {"Feed": "A"}
    remove = {"units": [{"id": a, "sample_role": "treatment"}]}
    assert _design_edit(client, experiment, "design-units", remove).status_code == 200
    assert _read(client, experiment)["current"]["control"] == {"status": "none", "factors": []}


def test_planned_values_and_renames_keep_historical_labels_without_noise(study):
    client, experiment = study.client, study.experiment_id
    first, second, *_ = client.get(study.root + "/design-units").json()["units"]
    [factor] = client.get(study.root + "/factors").json()["factors"]
    study.write("PUT", "/design-units", {"units": [{"id": first["id"], "sample_role": "control"}]})
    original = _read(client, experiment)["current"]
    cell = {
        "unit_id": first["id"],
        "factor_id": factor["id"],
        "kind": "planned",
        "value_numeric": "2.00",
    }
    for edit in (
        cell,
        {**cell, "kind": "recorded", "provenance": "Notebook", "value_numeric": "8"},
        {**cell, "unit_id": second["id"], "value_numeric": "7"},
    ):
        study.write("PUT", "/conditions", {"assignments": [edit]})
    study.write("PUT", "/factors", {"factors": [{"id": factor["id"], "name": "Amount"}]})
    assert _read(client, experiment)["current"] == original
    batch = {"assignments": [{**cell, "value_numeric": "4.50"}]}
    preview = _preview(client, experiment, batch)
    study.write("PUT", "/conditions", batch)
    revised, prior, *_ = _read(client, experiment)["revisions"]
    assert _values(prior["control"]) == {"Dose": "2"}
    assert _values(revised["control"]) == {"Amount": "4.5"}
    assert revised["control"] == preview["after"]
    assert revised["revision"] == original["revision"] + 1
    assert (
        _revise(client, experiment, {**DIFFERENCE, "control": original["control"]}).status_code
        == 422
    )
    assert _revise(client, experiment, DIFFERENCE, control=original["control"]).status_code == 422


def test_duplicate_uses_only_copied_control_values_and_new_factor_ids(planning):
    client, engine, _ = planning
    source, (ph, _), (control, treatment) = _design_seed(client)
    batch = {
        "assignments": [
            {
                "unit_id": control["id"],
                "factor_id": ph["id"],
                "kind": "planned",
                "value_numeric": "6.2",
            }
        ]
    }
    assert _design_edit(client, source, "conditions", batch).status_code == 200
    for unit in (control, treatment):
        answer = _duplicate_command(client, source, {"name": "Follow-up", "unit_ids": [unit["id"]]})
        assert answer.status_code == 201, answer.text
        copy = answer.json()["result"]["id"]
        current = _read(client, copy)["current"]
        if unit is treatment:
            assert current["control"] == {"status": "none", "factors": []}
            continue
        assert current["revision"] == 1
        assert _values(current["control"]) == {"pH": "6.2", "Feed": None}
        factors = client.get(f"/api/experiments/{copy}/factors").json()["factors"]
        assert {item["factor_id"] for item in current["control"]["factors"]} == {
            f["id"] for f in factors
        }
        hidden = client.post(f"/api/experiments/{copy}/analysis-plan/control-preview", json=batch)
        assert hidden.status_code == 404 and hidden.json()["detail"] == {"code": "not_found"}
        assert (
            _refused(
                engine,
                """
            UPDATE experiment_analysis_plan_factor_codings SET control_value = '7'
            WHERE plan_revision_id = :revision
        """,
                {"revision": current["id"]},
            )[0]
            == "23514"
        )


@pytest.mark.parametrize("move", [False, True])
def test_new_control_slots_in_run_commands_revise_the_destination(planning, move):
    client, engine, _ = planning
    destination = _new_experiment(client)
    assert _design_edit(client, destination, "factors", FACTORS).status_code == 200
    item = {"run_id": _execution_rows(engine)[0], "unit": {"sample_role": "control"}}
    if move:
        saved, _ = _move_request(
            client, [{**item, "expected_home_experiment_id": None, "experiment_id": destination}]
        )
    else:
        saved = _binding_command(client, destination, {"bindings": [item]})
    assert saved.status_code == 200, saved.text
    latest, first = _read(client, destination)["revisions"]
    assert first["control"]["status"] == "none"
    assert latest["control"]["status"] == "ambiguous"
    assert _values(latest["control"]) == {"pH": None}


def test_legacy_history_stays_unknown_until_a_real_change(planning):
    client, engine, _ = planning
    source, _, _ = _design_seed(client)
    legacy = _new_experiment(client)
    with engine.begin() as connection:
        connection.execute(
            text("""
            INSERT INTO experiment_analysis_plan_revisions (
                workspace_id, experiment_id, revision, document, document_digest,
                convention_version_id, cause, first_use_operation, after_results,
                results_evidence, correction
            )
            SELECT workspace_id, :legacy, 1, document, document_digest, convention_version_id,
                   'first_use', 'backfill', false, '{}'::jsonb, false
            FROM experiment_analysis_plan_revisions WHERE experiment_id = :source AND revision = 1
        """),
            {"legacy": legacy, "source": source},
        )
    assert _design_edit(client, legacy, "factors", FACTORS).status_code == 200
    assert _read(client, legacy)["total"] == 1
    assert _revise(client, legacy, DIFFERENCE).status_code == 200
    latest, prior = _read(client, legacy)["revisions"]
    assert prior["control"] is None
    assert latest["control"] == {"status": "none", "factors": []}


def test_control_preview_includes_controls_beyond_the_first_design_page(planning):
    client, _, _ = planning
    experiment = _new_experiment(client)
    assert _design_edit(client, experiment, "factors", FACTORS).status_code == 200
    units = [
        {"position": i, "sample_role": "control" if i == 201 else "treatment"}
        for i in range(1, 202)
    ]
    assert _design_edit(client, experiment, "design-units", {"units": units}).status_code == 200
    root = f"/api/experiments/{experiment}"
    first = client.get(root + "/design-units").json()["units"][0]
    last = client.get(root + "/design-units", params={"offset": 200}).json()["units"][0]
    factor = client.get(root + "/factors").json()["factors"][0]
    assignments = [
        {
            "unit_id": item["id"],
            "factor_id": factor["id"],
            "kind": "planned",
            "value_numeric": value,
        }
        for item, value in ((first, "7"), (last, "6"))
    ]
    assert (
        _design_edit(client, experiment, "conditions", {"assignments": assignments}).status_code
        == 200
    )
    edit = {"units": [{"id": first["id"], "sample_role": "control"}]}
    preview = _preview(client, experiment, edit)
    assert _values(preview["before"]) == {"pH": "6"}
    assert preview["changed"] and preview["after"]["status"] == "ambiguous"
    assert _design_edit(client, experiment, "design-units", edit).status_code == 200
    assert _read(client, experiment)["current"]["control"] == preview["after"]


@pytest.mark.parametrize("study", ["box-behnken"], indirect=True)
def test_control_switch_retains_selected_factors_pair_and_original_model_author(study):
    client, experiment = study.client, study.experiment_id
    first, second, *_ = client.get(study.root + "/design-units").json()["units"]
    a, _, c = client.get(study.root + "/factors").json()["factors"]
    choice = {
        "schema_version": 1,
        "effects_model": "two_factor_interactions",
        "model_factor_ids": [a["id"], c["id"]],
        "interaction_factor_ids": [c["id"], a["id"]],
    }
    study.write("PUT", "/design-units", {"units": [{"id": first["id"], "sample_role": "control"}]})
    study.write("PUT", "/analysis-plan", {"document": choice, "reason": "Check A by C"})
    original = _read(client, experiment)["current"]
    refresh_effects_values(study, [float(i) for i in range(len(study.run_ids))])
    study.write(
        "PUT",
        "/design-units",
        {
            "units": [
                {"id": first["id"], "sample_role": "treatment"},
                {"id": second["id"], "sample_role": "control"},
            ]
        },
    )
    current = _read(client, experiment)["current"]
    assert current["revision"] == original["revision"] + 1
    assert current["document"] == original["document"]
    assert [item["path"] for item in current["changed_fields"]] == ["/control"]
    response = study.effects()
    assert [term["factors"] for term in response["fit"]["terms"]] == [["A"], ["C"], ["A", "C"]]
    origin = next(item for item in response["choices"] if item["key"] == "effects_model_terms")
    assert origin["origin"]["analysis_plan_revision"] == original["revision"]
