"""Save Effects model terms, preserve prior fits and check revision ownership."""

from uuid import uuid4

import pytest

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from tests.analysis_plan_fixtures import refresh_effects_reference
from tests.analysis_plan_fixtures import study as study
from tests.migration_fixtures import _refused
from tests.planning_fixtures import _design_edit, _design_seed, _duplicate_command
from tests.planning_fixtures import planning as planning
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plan_factor_codings_api import _foreign_factor_ids
from tests.test_analysis_plans_api import EMPTY, _read, _revise
from tests.test_effects_captures_api import _assert_payload, _capture_path

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("study", ["box-behnken"], indirect=True)
def test_model_terms_keep_the_design_and_capture_each_prior_fit(study):
    refresh_effects_reference(study, "F")
    client, experiment = study.client, study.experiment_id
    before = study.effects()
    conditions = client.get(study.root + "/conditions").json()["assignments"]
    rows = client.get(study.root + "/factors").json()["factors"]
    factors = {row["name"]: row["id"] for row in rows}
    pair = [factors["C"], factors["A"]]
    selection = {
        "effects_model": "two_factor_interactions",
        "model_factor_ids": pair,
        "interaction_factor_ids": pair,
    }

    study.write(
        "PUT", "/analysis-plan", {"document": {**EMPTY, **selection}, "reason": "Test A by C"}
    )
    adopted = _read(client, experiment)["current"]
    assert adopted["after_results"]
    assert adopted["reason"] == "Test A by C"
    current = client.get(study.root + "/effects").json()
    assert current["factor_ids"] == factors
    assert current["model_factor_ids"] == current["interaction_factor_ids"] == sorted(pair)
    [selected] = current["responses"]
    assert selected["inputs_digest"] != before["inputs_digest"]
    assert [term["factors"] for term in selected["fit"]["terms"]] == [["A"], ["C"], ["A", "C"]]
    assert selected["fit"]["residual_df"] == 11
    choice = next(c for c in selected["choices"] if c["key"] == "effects_model_terms")
    assert choice["value"] == {
        "model": "two_factor_interactions",
        "factors": ["A", "C"],
        "interaction": ["A", "C"],
    }
    assert choice["origin"]["analysis_plan_revision"] == adopted["revision"]
    assert selected["fit"]["factors"] == ["A", "C"]
    assert selected["fit"]["setting_factors"] == ["A", "B", "C"]
    assert selected["fit"]["numeric_factor_units"] == before["fit"]["numeric_factor_units"]
    assert selected["fit"]["design_points"] == before["fit"]["design_points"]
    assert {margin["factor"] for margin in selected["fit"]["margins"]} == {"A", "C"}
    assert client.get(study.root + "/conditions").json()["assignments"] == conditions

    study.write(
        "PUT",
        "/analysis-plan",
        {"document": {**EMPTY, **selection, "model_factor_ids": []}, "reason": "Adjust for B"},
    )
    revised = _read(client, experiment)["current"]
    assert [change["path"] for change in revised["changed_fields"]] == [
        "/document/model_factor_ids"
    ]
    assert [term["factors"] for term in study.effects()["fit"]["terms"]] == [
        ["A"],
        ["B"],
        ["C"],
        ["A", "C"],
    ]
    new_choice = next(c for c in study.effects()["choices"] if c["key"] == "effects_model_terms")
    assert new_choice["origin"]["analysis_plan_revision"] == revised["revision"]
    study.write(
        "PUT",
        "/analysis-plan",
        {"document": {**revised["document"], "primary_question": "best_condition"}},
    )
    assert new_choice in study.effects()["choices"]
    for revision, prior in ((adopted, before), (revised, selected)):
        capture_id = revision["effects_captures"][prior["response_id"]]
        capture = client.get(_capture_path(study, capture_id))
        assert capture.status_code == 200, capture.text
        _assert_payload(capture.json()["response"], prior)


@pytest.mark.parametrize("study", ["factorial"], indirect=True)
def test_invalid_model_terms_leave_the_plan_unchanged(study):
    client, experiment = study.client, study.experiment_id
    before = _read(client, experiment)
    dose, feed = [row["id"] for row in client.get(study.root + "/factors").json()["factors"]]
    model = {"effects_model": "two_factor_interactions"}
    for fields in (
        {"model_factor_ids": [dose, dose]},
        {"interaction_factor_ids": [dose]},
        {"interaction_factor_ids": [feed, feed]},
        {"interaction_factor_ids": [dose, feed], "model_factor_ids": [dose]},
        {"interaction_factor_ids": [dose, feed], "effects_model": "main_effects"},
    ):
        selection = {**model, **fields}
        refused = _revise(client, experiment, {**EMPTY, **selection}, reason="Check interaction")
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == "analysis_plan_model_factors_invalid"

    document = {**EMPTY, **model, "interaction_factor_ids": [dose, feed]}
    refused = _revise(client, experiment, document, reason="  ")
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "analysis_plan_model_reason_required"
    assert _read(client, experiment) == before


@pytest.mark.core
def test_model_terms_hide_factors_outside_the_experiment(study):
    client, experiment = study.client, study.experiment_id
    [dose] = client.get(study.root + "/factors").json()["factors"]
    for foreign in _foreign_factor_ids(client, study.engine):
        for selection in (
            {"effects_model": "main_effects", "model_factor_ids": [foreign]},
            {
                "effects_model": "two_factor_interactions",
                "interaction_factor_ids": [dose["id"], foreign],
            },
        ):
            refused = _revise(
                client, experiment, {**EMPTY, **selection}, reason="Test dose by feed"
            )
            assert refused.status_code == 404, refused.text
            assert refused.json()["detail"] == {"code": "not_found"}
    assert _read(client, experiment)["current"]["document"] == EMPTY


def test_duplicating_an_experiment_remaps_the_model_factors_and_interaction(planning):
    client, _, _ = planning
    experiment, factors, _ = _design_seed(client)
    assert [option["name"] for option in _read(client, experiment)["model_factors"]] == [
        "pH",
        "Feed",
    ]
    pair = sorted(row["id"] for row in factors)
    document = {
        **EMPTY,
        "effects_model": "two_factor_interactions",
        "model_factor_ids": pair[::-1],
        "interaction_factor_ids": pair[::-1],
    }
    saved = _revise(client, experiment, document, reason="Compare pH by feed")
    assert saved.status_code == 200, saved.text
    plan = _read(client, experiment)
    current = plan["current"]["document"]
    assert current["model_factor_ids"] == current["interaction_factor_ids"] == pair
    assert _revise(client, experiment, current).status_code == 200
    assert _read(client, experiment) == plan

    added = _design_edit(
        client,
        experiment,
        "factors",
        {"factors": [{"name": "Dose", "kind": "numeric", "dimensionless": True, "position": 3}]},
    )
    assert added.status_code == 200, added.text
    duplicate = _duplicate_command(
        client, experiment, {"name": "Follow-up", "experiment_type": "optimization"}
    )
    assert duplicate.status_code == 201, duplicate.text
    clone = duplicate.json()["result"]["id"]
    ph, feed, _ = client.get(f"/api/experiments/{clone}/factors").json()["factors"]
    remapped = sorted([ph["id"], feed["id"]])
    assert set(remapped).isdisjoint(pair)
    copied = _read(client, clone)["current"]["document"]
    assert copied == {
        **EMPTY,
        "effects_model": "two_factor_interactions",
        "model_factor_ids": remapped,
        "interaction_factor_ids": remapped,
    }


@pytest.mark.parametrize("study", ["box-behnken"], indirect=True)
def test_duplicate_clears_both_model_selections_when_a_selected_factor_retires(study):
    client, experiment = study.client, study.experiment_id
    a, _, c = client.get(study.root + "/factors").json()["factors"]
    pair = sorted([a["id"], c["id"]])
    model = {**EMPTY, "effects_model": "two_factor_interactions"}
    selection = {**model, "model_factor_ids": pair, "interaction_factor_ids": pair}
    study.write("PUT", "/analysis-plan", {"document": selection, "reason": "Check A by C"})
    study.write("PUT", "/factors", {"factors": [{"id": a["id"], "retire": True}]})

    duplicate = _duplicate_command(client, experiment, {"name": "Follow-up"})
    assert duplicate.status_code == 201, duplicate.text
    clone = _read(client, duplicate.json()["result"]["id"])
    assert [factor["name"] for factor in clone["model_factors"]] == ["B", "C"]
    assert clone["current"]["document"] == model
    assert _read(client, experiment)["current"]["document"] == selection


@pytest.mark.core
def test_database_seals_ordered_interactions_within_the_experiment(planning):
    client, engine, _ = planning
    experiment, factors, _ = _design_seed(client)
    first, second = sorted(item["id"] for item in factors)
    insert = """
        INSERT INTO experiment_analysis_plan_interactions
            (plan_revision_id, experiment_id, workspace_id, first_factor_id, second_factor_id)
        VALUES (:revision, :experiment, :workspace, :first, :second)
    """
    scope = {"experiment": experiment, "workspace": DEVELOPMENT_SANDBOX_ID, "revision": uuid4()}
    for other in _foreign_factor_ids(client, engine):
        left, right = sorted((first, other))
        refused = _refused(engine, insert, {**scope, "first": left, "second": right})
        assert refused == (
            "23503",
            f"fk_analysis_plan_interaction_{'first' if left == other else 'second'}",
        )
    for invalid in ({"first": second, "second": first}, {"first": first, "second": first}):
        assert _refused(engine, insert, {**scope, **invalid})[0] == "23514"
    initial = _read(client, experiment)["current"]
    pair = {**scope, "revision": initial["id"], "first": first, "second": second}
    assert _refused(engine, insert, pair)[0] == "23514"
    document = {
        **EMPTY,
        "effects_model": "two_factor_interactions",
        "interaction_factor_ids": [first, second],
    }
    assert _revise(client, experiment, document, reason="Test pH by feed").status_code == 200
    current = _read(client, experiment)["current"]
    for statement in (
        "UPDATE experiment_analysis_plan_interactions SET first_factor_id = first_factor_id WHERE plan_revision_id = :revision",
        "DELETE FROM experiment_analysis_plan_interactions WHERE plan_revision_id = :revision",
    ):
        assert _refused(engine, statement, {"revision": current["id"]})[0] == "23514"
    assert _read(client, experiment)["current"]["document"] == document


@pytest.mark.parametrize("study", ["factorial"], indirect=True)
def test_retirement_requires_a_new_selection_and_keeps_the_earlier_plan(study):
    client, experiment = study.client, study.experiment_id
    dose, feed = client.get(study.root + "/factors").json()["factors"]
    selected = {**EMPTY, "model_factor_ids": [dose["id"]]}
    assert _revise(client, experiment, selected, reason="Model dose").status_code == 200
    study.write("PUT", "/factors", {"factors": [{"id": dose["id"], "retire": True}]})
    assert study.effects()["refusal"]["reason"] == "model_factor_unavailable"
    assert _revise(client, experiment, selected, reason="Keep dose").status_code == 404
    study.refresh(study.run_ids)
    assert _revise(client, experiment, EMPTY).status_code == 200
    assert study.effects()["fit"]["factors"] == [feed["name"]]
    assert _read(client, experiment)["revisions"][1]["document"] == selected
