"""Analysis plan model choices and refusals over HTTP."""

import pytest

from tests.analysis_plan_fixtures import study as study
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


@pytest.mark.core
@pytest.mark.parametrize("study", ["factorial"], indirect=True)
def test_authored_coding_preserves_the_two_level_fit_and_cites_its_revision(study):
    dose, feed = study.client.get(study.root + "/factors").json()["factors"]
    path = study.root + "/analysis-plan"
    read = study.client.get(path).json()
    assert read["effects_factor_coding_suggestions"] == [
        {"factor_id": factor["id"], "name": factor["name"], "coding": "number"}
        for factor in (dose, feed)
    ]
    study.refresh(study.run_ids)
    before = study.effects()
    document = {
        "schema_version": 1,
        "factor_codings": [{"factor_id": dose["id"], "coding": "categories"}],
    }
    study.write("PUT", "/analysis-plan", {"document": document})
    current = study.client.get(path).json()["current"]
    revised = study.effects()
    assert revised["inputs_digest"] != before["inputs_digest"]
    assert revised["fit"]["factor_coding"]["Dose"]["kind"] == "categorical"
    assert revised["fit"]["factor_coding"]["Feed"]["kind"] == "numeric"
    for old, new in zip(before["fit"]["effects"], revised["fit"]["effects"], strict=True):
        assert (old["factor"], old["level"]) == (new["factor"], new["level"])
        fields = ("estimate", "low", "high", "resolution_threshold", "detectable_effect")
        assert [new[field] for field in fields] == pytest.approx(
            [old[field] for field in fields], rel=1e-9, abs=1e-12
        )
    choices = [choice for choice in revised["choices"] if choice["key"] == "effects_factor_coding"]
    default, chosen = choices
    assert default["value"] == {"Feed": "numeric"}
    assert default["origin"]["rule_id"] == "numeric_coding_from_design"
    assert chosen["value"] == {"Dose": "categorical"}
    assert chosen["non_default"]
    assert chosen["origin"] == {
        "kind": "person",
        "actor": current["actor"],
        "principal_id": current["actor_principal_id"],
        "time": current["created_at"],
        "level": "experiment",
        "analysis_plan_revision": current["revision"],
    }
    study.write(
        "PUT", "/analysis-plan", {"document": {**document, "primary_question": "best_condition"}}
    )
    assert chosen in study.effects()["choices"]


@pytest.mark.parametrize("study", ["factorial"], indirect=True)
def test_revising_effects_model_changes_the_fit_and_records_when_it_was_chosen(study):
    path = study.root + "/analysis-plan"
    before = study.client.get(path).json()
    assert before["current"]["document"] == {"schema_version": 1}
    assert before["effects_model_suggestion"] == {
        "model": "two_factor_interactions",
        "reason": "supports_two_factor_interactions",
    }
    study.refresh(study.run_ids)
    initial = study.effects()
    assert initial["fit"]["model"] == "two_factor_interactions"
    assert ["Dose", "Feed"] in [term["factors"] for term in initial["fit"]["terms"]]

    document = {"schema_version": 1, "effects_model": "main_effects"}
    study.write("PUT", "/analysis-plan", {"document": document})
    current = study.client.get(path).json()["current"]
    assert current["after_results"]
    assert current["results_evidence"][initial["response_id"]]["result_count"] == 8
    assert current["changed_fields"] == [
        {"path": "/document/effects_model", "before": None, "after": "main_effects"},
    ]
    revised = study.effects()
    assert revised["fit"]["model"] == "main_effects"
    assert [term["factors"] for term in revised["fit"]["terms"]] == [["Dose"], ["Feed"]]
    assert revised["fit"]["omitted_interactions"] == [{"factors": ["Dose", "Feed"], "aliases": []}]
    chosen = next(choice for choice in revised["choices"] if choice["key"] == "effects_model_terms")
    assert chosen["value"] == "main_effects"
    assert chosen["non_default"]
    assert chosen["origin"] == {
        "kind": "person",
        "level": "experiment",
        "actor": current["actor"],
        "principal_id": current["actor_principal_id"],
        "time": current["created_at"],
    }

    study.write(
        "PUT", "/analysis-plan", {"document": {**document, "primary_question": "best_condition"}}
    )
    assert chosen in study.effects()["choices"]
    study.write(
        "PUT",
        "/analysis-plan",
        {"document": {**document, "effects_model": "two_factor_interactions"}},
    )
    assert study.effects()["fit"]["model"] == "two_factor_interactions"
    study.write("PUT", "/analysis-plan", {"document": {"schema_version": 1, "effects_model": None}})
    cleared = study.client.get(path).json()
    assert cleared["current"]["document"] == {"schema_version": 1}
    assert cleared["effects_model_suggestion"] == before["effects_model_suggestion"]
    restored = study.effects()
    assert restored["fit"] == initial["fit"]
    default = next(
        choice for choice in restored["choices"] if choice["key"] == "effects_model_terms"
    )
    assert (default["value"], default["origin"]["kind"]) == ("two_factor_interactions", "default")


@pytest.mark.parametrize("study", ["screening"], indirect=True)
def test_requested_interaction_refusal_names_the_interaction_on_a_screening_design(study):
    plan = study.client.get(study.root + "/analysis-plan").json()
    assert plan["effects_model_suggestion"] == {
        "model": "main_effects",
        "reason": "screening_design",
    }
    study.write(
        "PUT",
        "/analysis-plan",
        {"document": {"schema_version": 1, "effects_model": "two_factor_interactions"}},
    )
    result = study.effects()

    assert result["outcome"] == "refused"
    assert result["fit"] is None
    assert result["refusal"]["reason"] == "interaction_not_estimable"
    assert result["refusal"]["factors"] == ["Dose", "Feed"]


@pytest.mark.parametrize(
    ("study", "categories", "expected", "objective"),
    [
        (("quadratic", "maximize"), False, "full_quadratic", "maximize"),
        (("quadratic", "minimize"), False, "full_quadratic", "minimize"),
        (("quadratic", "descriptive"), False, "two_factor_interactions", "descriptive"),
        (("quadratic", "maximize"), True, "two_factor_interactions", "maximize"),
        (("quadratic-saturated", "maximize"), False, "two_factor_interactions", "maximize"),
    ],
    indirect=["study"],
)
def test_model_suggestion_uses_the_primary_objective_and_design(
    study, categories, expected, objective
):
    if categories:
        (dose,) = study.client.get(study.root + "/factors").json()["factors"]
        study.write(
            "PUT",
            "/analysis-plan",
            {
                "document": {
                    "schema_version": 1,
                    "factor_codings": [{"factor_id": dose["id"], "coding": "categories"}],
                }
            },
        )
    reason = (
        "supports_full_quadratic"
        if expected == "full_quadratic"
        else "supports_two_factor_interactions"
    )
    plan = study.client.get(study.root + "/analysis-plan").json()
    assert plan["effects_model_suggestion"] == {"model": expected, "reason": reason}
    study.refresh(study.run_ids)
    result = study.effects()
    assert result["fit"]["model"] == expected
    choice = next(choice for choice in result["choices"] if choice["key"] == "effects_model_terms")
    assert choice["value"] == expected
    assert {"name": "primary_response_objective", "value": objective} in choice["origin"]["facts"]
    if expected == "full_quadratic":
        assert result["fit"]["residual_df"] == 1
        assert ["Dose", "Dose"] in [term["factors"] for term in result["fit"]["terms"]]


@pytest.mark.parametrize("study", [("quadratic-saturated", "maximize")], indirect=True)
def test_authored_quadratic_refusal_keeps_the_requested_model(study):
    study.refresh(study.run_ids)
    study.write(
        "PUT",
        "/analysis-plan",
        {"document": {"schema_version": 1, "effects_model": "full_quadratic"}},
    )
    result = study.effects()
    assert result["outcome"] == "refused"
    assert result["refusal"]["reason"] == "no_residual_degrees_of_freedom"
    choice = next(choice for choice in result["choices"] if choice["key"] == "effects_model_terms")
    assert (choice["value"], choice["origin"]["kind"]) == ("full_quadratic", "person")
