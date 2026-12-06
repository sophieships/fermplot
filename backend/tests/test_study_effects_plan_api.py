"""Analysis plan model choices and refusals over HTTP."""

import pytest

from tests.analysis_plan_fixtures import study as study
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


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
