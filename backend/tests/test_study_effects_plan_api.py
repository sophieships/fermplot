"""Analysis plan model choices and refusals over HTTP."""

from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Measurement, MeasurementNormalized, MeasurementType, Run
from tests.analysis_plan_fixtures import study as study
from tests.channel_eligibility_fixtures import rewrite_run_channels
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import attach_retained_source, retained_run
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("study", ["unexecuted-cell"], indirect=True)
def test_an_unexecuted_unit_preserves_the_no_current_values_outcome(study):
    definition = _versions(study.client, study.experiment_id)["Peak"]
    spec = definition["active_spec"]["spec"]
    spec["selection"]["window"] = {"kind": "interval", "start_hours": 100, "end_hours": 101}
    study.write("PUT", "/responses", {"responses": [{"id": definition["id"], "spec": spec}]})
    study.refresh(study.run_ids)

    response = study.effects()

    assert (response["outcome"], response["withheld"]) == ("withheld", "no_current_values")
    assert response["exclusions"] == {"unexecuted": 1}


@pytest.mark.parametrize("study", ["unexecuted-cell"], indirect=True)
def test_an_unexecuted_factor_combination_refuses_until_it_has_a_value(study, scalar_fixture):
    study.refresh(study.run_ids)
    planned = study.client.get(study.root + "/design-units").json()["units"][3]

    refused = study.effects()

    assert refused["refusal"] is not None, refused["outcome"]
    assert refused["refusal"]["reason"] == "empty_cell"
    assert refused["refusal"]["factors"] == ["Dose", "Feed"]
    assert refused["refusal"]["levels"] == ["10", "10"]
    assert refused["exclusions"] == {"unexecuted": 1}

    with Session(study.engine) as db:
        metric = db.get_one(MeasurementType, scalar_fixture.spec.input.metric_id)
        run = retained_run(db, metric, name="Fourth flask")
        attach_retained_source(db, run, scalar_fixture.root, quota=False)
        run_id = run.id
        db.commit()
    study.write("POST", "/runs", {"bindings": [{"run_id": str(run_id), "unit_id": planned["id"]}]})
    study.refresh([run_id])

    fitted = study.effects()
    assert fitted["exclusions"] == {}
    assert fitted["outcome"] == "fitted"
    assert fitted["fit"]["model"] == "main_effects"
    assert fitted["fit"]["residual_df"] == 1
    assert {tuple(point["levels"]) for point in fitted["fit"]["design_points"]} == {
        ("2", "2"),
        ("2", "10"),
        ("10", "2"),
        ("10", "10"),
    }


@pytest.mark.parametrize(
    ("block", "level", "factors", "refused_levels"),
    [("New block", "2", [], ["New block"]), (None, "50", ["Dose"], ["50"])],
)
def test_an_unexecuted_unit_declares_its_block_and_level(
    study, block, level, factors, refused_levels
):
    study.refresh(study.run_ids)
    study.write(
        "PUT",
        "/design-units",
        {
            "units": [
                {
                    "position": 5,
                    "sample_role": "treatment",
                    "design_role": "factorial",
                    "replicate_kind": "independent",
                    "block_label": block,
                }
            ]
        },
    )
    unit = study.client.get(study.root + "/design-units").json()["units"][4]
    factor = study.client.get(study.root + "/factors").json()["factors"][0]
    study.write(
        "PUT",
        "/conditions",
        {
            "assignments": [
                {
                    "unit_id": unit["id"],
                    "factor_id": factor["id"],
                    "kind": "planned",
                    "value_numeric": level,
                }
            ]
        },
    )

    response = study.effects()

    assert response["refusal"] is not None, response["outcome"]
    assert response["refusal"]["reason"] == "empty_cell"
    assert response["refusal"]["factors"] == factors
    assert response["refusal"]["levels"] == refused_levels
    assert response["exclusions"] == {"unexecuted": 1}


@pytest.mark.parametrize("study", [("quadratic", "maximize")], indirect=True)
@pytest.mark.parametrize("has_control", [False, True])
def test_optimization_comparisons_follow_the_saved_primary_question(study, has_control):
    document = {"schema_version": 1, "effects_model": "full_quadratic"}
    study.write("PUT", "/analysis-plan", {"document": document})
    units = {
        u["position"]: u["id"]
        for u in study.client.get(study.root + "/design-units").json()["units"]
    }
    if has_control:
        study.write(
            "PUT",
            "/design-units",
            {
                "units": [
                    {
                        "id": units[1],
                        "design_role": "factorial",
                        "sample_role": "control",
                    },
                ]
            },
        )
    with Session(study.engine) as db:
        for run_id, value in zip(study.run_ids, (4.0, 5.0, 6.0, 3.5), strict=True):
            reading = db.scalars(
                select(Measurement).where(Measurement.run_id == run_id, Measurement.time_hours == 1)
            ).one()
            reading.value_numeric = value
            assert reading.normalized_measurement_id is not None
            normalized = db.get_one(MeasurementNormalized, reading.normalized_measurement_id)
            normalized.value_numeric = value
            rewrite_run_channels(db, run_id)
        db.commit()
    study.refresh(study.run_ids)

    default = study.effects()
    assert default["fit"]["best_levels"] == {"Dose": "6"}
    limits = [{"response_id": default["response_id"], "upper": 7}]
    study.write("PUT", "/analysis-plan", {"document": {**document, "response_limits": limits}})
    with_limits = study.effects()
    if not has_control:
        lead, *others = default["fit"]["effects"]
        assert (lead["level"], lead["reference"], lead["priority"], lead["adjustment"]) == (
            "6",
            "10",
            "primary",
            "hsu",
        )
        assert lead["low"] <= 0 < lead["high"]
        assert lead["best_call"] == "could_be_best"
        assert {effect["level"] for effect in others if effect["adjustment"] == "hsu"} == {
            "2",
            "10",
        }
        assert len(others) == 2
        assert [
            (effect["level"], effect["reference"], effect["adjustment"])
            for effect in with_limits["fit"]["effects"]
        ] == [
            ("6", "10", "tukey_kramer"),
            ("6", "2", "tukey_kramer"),
            ("10", "2", "tukey_kramer"),
        ]
        return

    study.write(
        "PUT",
        "/analysis-plan",
        {
            "document": {
                **document,
                "response_limits": limits,
                "primary_question": "difference_from_control",
            }
        },
    )
    control_first = study.effects()
    assert control_first["inputs_digest"] != default["inputs_digest"]

    def comparisons(response):
        return [
            (
                e["level"],
                e["reference"],
                e["adjustment"],
                e.get("priority"),
                e.get("best_vs_runner_up"),
            )
            for e in response["fit"]["effects"]
        ]

    assert comparisons(default) == [
        ("6", "10", "tukey_kramer", "primary", True),
        ("6", "2", "dunnett", "secondary", None),
        ("10", "2", "dunnett", None, None),
    ]
    assert comparisons(with_limits) == comparisons(default)
    assert comparisons(control_first) == [
        ("6", "2", "dunnett", "primary", None),
        ("6", "10", "tukey_kramer", "secondary", True),
        ("10", "2", "dunnett", None, None),
    ]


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
    assert revised["fit"]["omitted_interactions"] == [
        {
            "factors": ["Dose", "Feed"],
            "aliases": [],
            "projections": [{"levels": [None, None], "exactly_confounded": False, "shifts": []}],
        }
    ]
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
    ("study", "categories", "expected", "reason"),
    [
        ("box-behnken", False, "full_quadratic", "supports_full_quadratic"),
        ("box-behnken", True, "main_effects", "screening_design"),
        (
            ("quadratic", "maximize"),
            False,
            "two_factor_interactions",
            "supports_two_factor_interactions",
        ),
    ],
    indirect=["study"],
)
def test_model_suggestion_matches_the_fit(study, categories, expected, reason):
    factors = study.client.get(study.root + "/factors").json()["factors"]
    if categories:
        study.write(
            "PUT",
            "/analysis-plan",
            {
                "document": {
                    "schema_version": 1,
                    "factor_codings": [
                        {"factor_id": factor["id"], "coding": "categories"} for factor in factors
                    ],
                }
            },
        )
    plan = study.client.get(study.root + "/analysis-plan").json()
    assert plan["effects_model_suggestion"] == {"model": expected, "reason": reason}
    assert plan["effects_factor_coding_suggestions"] == [
        {"factor_id": factor["id"], "name": factor["name"], "coding": "number"}
        for factor in factors
    ]
    study.refresh(study.run_ids)
    result = study.effects()
    assert result["fit"]["model"] == expected
    choice = next(choice for choice in result["choices"] if choice["key"] == "effects_model_terms")
    assert choice["value"] == expected
    assert {name: coding["kind"] for name, coding in result["fit"]["factor_coding"].items()} == {
        factor["name"]: "categorical" if categories else "numeric" for factor in factors
    }
    if expected == "full_quadratic":
        assert result["fit"]["residual_df"] == 5
        assert ["A", "A"] in [term["factors"] for term in result["fit"]["terms"]]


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


@pytest.mark.parametrize("study", ["box-behnken"], indirect=True)
def test_archived_box_behnken_edge_keeps_the_quadratic(study):
    removed, *remaining = study.run_ids
    with Session(study.engine) as db:
        db.get_one(Run, removed).status = "archived"
        db.commit()

    plan = study.client.get(study.root + "/analysis-plan").json()
    assert plan["effects_model_suggestion"]["model"] == "full_quadratic"
    assert [factor["coding"] for factor in plan["effects_factor_coding_suggestions"]] == [
        "number",
        "number",
        "number",
    ]
    study.refresh(remaining)
    effects = study.effects()
    assert effects["exclusions"]["archived"] == 1
    assert (effects["fit"]["model"], effects["fit"]["residual_df"]) == ("full_quadratic", 4)


@pytest.mark.parametrize("study", ["central-composite"], indirect=True)
def test_unbound_composite_axial_unit_refuses_when_its_setting_is_uncovered(study):
    plan = study.client.get(study.root + "/analysis-plan").json()
    assert plan["effects_model_suggestion"]["model"] == "full_quadratic"
    study.refresh(study.run_ids)
    response = study.effects()

    assert response["outcome"] == "refused"
    assert response["refusal"]["reason"] == "empty_cell"
    assert response["refusal"]["factors"] == ["A"]
    assert response["exclusions"] == {"unexecuted": 1}


@pytest.mark.parametrize("study", ["central-composite-repeated-axial"], indirect=True)
def test_unbound_composite_axial_unit_keeps_the_factorial_coding(study):
    study.refresh(study.run_ids)

    response = study.effects()

    assert response["outcome"] == "fitted"
    assert response["exclusions"] == {"unexecuted": 1}
    fit = response["fit"]
    assert (fit["model"], fit["residual_df"]) == ("full_quadratic", 7)
    assert Decimal(fit["factor_coding"]["A"]["half_range"]) == Decimal("1.30")
    fitted_ids = {unit["unit_id"] for unit in fit["units"]}
    (unbound,) = [point for point in fit["design_points"] if point["unit_id"] not in fitted_ids]
    assert unbound["coded"][0] == pytest.approx(1.414213562373095)
    assert len(fit["design_points"]) == 14
    a = [point["coded"][0] for point in fit["design_points"]]
    b = [point["coded"][1] for point in fit["design_points"]]
    assert (min(a), max(a)) == pytest.approx((-1.414213562373095, 1.414213562373095))
    assert (min(b), max(b)) == pytest.approx((-1.414213562373095, 1.414213562373095))


@pytest.mark.parametrize("study", ["grid"], indirect=True)
def test_authored_model_changes_grid_coding_suggestions_only(study):
    path = study.root + "/analysis-plan"
    before = study.client.get(path).json()
    assert before["effects_model_suggestion"]["model"] == "main_effects"
    assert [factor["coding"] for factor in before["effects_factor_coding_suggestions"]] == [
        "categories",
        "categories",
    ]

    study.write(
        "PUT",
        "/analysis-plan",
        {"document": {"schema_version": 1, "effects_model": "two_factor_interactions"}},
    )

    revised = study.client.get(path).json()
    assert revised["effects_model_suggestion"]["model"] == "main_effects"
    assert [factor["coding"] for factor in revised["effects_factor_coding_suggestions"]] == [
        "number",
        "number",
    ]
