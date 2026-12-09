"""The study effects read over HTTP: its guards, and one response computed end to end."""

import math
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.models.domain import Measurement, MeasurementNormalized, Run, Unit
from app.services.effects.fit.model import Scale, StudyEffects, StudyUnit, fit_study_effects
from tests.analysis_plan_fixtures import insert_convention_version_three
from tests.analysis_plan_fixtures import study as study
from tests.channel_eligibility_fixtures import rewrite_run_channels
from tests.delegated_fixtures import VIEWER_USER_ID
from tests.response_fixtures import _versions, claim_response
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


def test_a_fit_reads_only_current_values_and_its_digest_names_their_results(study):
    uncomputed = study.effects()
    assert uncomputed["withheld"] == "responses_not_current"
    assert sorted(run["run_id"] for run in uncomputed["not_current"]) == sorted(
        str(run) for run in study.run_ids
    )
    assert {run["freshness"] for run in uncomputed["not_current"]} == {"uncomputed"}
    study.refresh(study.run_ids)

    fitted = study.effects()

    assert study.effects() == fitted
    assert (fitted["outcome"], fitted["scale"], fitted["exclusions"]) == ("fitted", "raw", {})
    used = sorted(run for unit in fitted["fit"]["units"] for run in unit["run_ids"])
    assert used == sorted(str(run) for run in study.run_ids)
    assert str(study.reference_id) not in used
    rows = {row["id"]: row for row in study.client.get(study.root + "/matrix").json()["rows"]}
    units = fitted["fit"]["units"]
    assert [unit["unit_name"] for unit in units] == [
        rows[unit["run_ids"][0]]["name"] for unit in units
    ]
    assert fitted["output_unit"] == rows[used[0]]["cells"][0]["evidence"]["output_unit"]
    assert fitted["output_unit"] is not None
    assert [term["f_statistic"] for term in fitted["fit"]["terms"]] == [None]
    with Session(study.engine) as db:
        reading = db.scalar(
            select(Measurement).where(
                Measurement.run_id == study.run_ids[0],
                Measurement.time_hours == 1,
            )
        )
        reading.value_numeric = 5.0
        db.get(MeasurementNormalized, reading.normalized_measurement_id).value_numeric = 5.0
        rewrite_run_channels(db, study.run_ids[0])
        db.get(Run, study.run_ids[0]).data_revision += 1
        db.commit()
    assert study.effects()["withheld"] == "responses_not_current"
    study.refresh(study.run_ids[:1])

    refitted = study.effects()

    assert refitted["outcome"] == "fitted"
    assert refitted["inputs_digest"] != fitted["inputs_digest"]
    updated = next(
        unit for unit in refitted["fit"]["units"] if unit["run_ids"] == [str(study.run_ids[0])]
    )
    assert updated["response"] == 5.0


@pytest.mark.parametrize("study", ["quadratic"], indirect=True)
def test_fitted_responses_join_to_their_planned_levels_blocks_and_center_points(study):
    design = study.client.get(study.root + "/design-units").json()["units"]
    by_position = {unit["position"]: unit["id"] for unit in design}
    study.write(
        "PUT",
        "/design-units",
        {
            "units": [
                {"id": by_position[1], "block_label": "B1"},
                {"id": by_position[3], "block_label": "B1", "design_role": "center_point"},
            ]
        },
    )
    study.refresh(study.run_ids)

    fit = study.effects()["fit"]
    points = {point["unit_id"]: point for point in fit["design_points"]}
    plotted = {
        unit["run_ids"][0]: (
            points[unit["unit_id"]]["levels"],
            points[unit["unit_id"]]["block"],
            points[unit["unit_id"]]["center"],
            unit["response"],
        )
        for unit in fit["units"]
    }
    first, second, center, fourth = map(str, study.run_ids)
    assert plotted == {
        first: (["2"], "B1", False, 3.0),
        second: (["10"], None, False, 3.0),
        center: (["6"], "B1", True, 3.0),
        fourth: (["2"], None, False, 3.0),
    }


@pytest.mark.parametrize("study", [("quadratic", "maximize")], indirect=True)
def test_the_control_pair_leads_when_it_also_compares_the_best_and_runner_up(study):
    units = {
        u["position"]: u["id"]
        for u in study.client.get(study.root + "/design-units").json()["units"]
    }
    study.write(
        "PUT",
        "/design-units",
        {
            "units": [
                {"id": units[3], "design_role": "factorial", "sample_role": "control"},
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

    study.write(
        "PUT",
        "/analysis-plan",
        {
            "document": {
                "schema_version": 1,
                "primary_question": "difference_from_control",
            }
        },
    )
    control_first = study.effects()
    assert control_first["inputs_digest"] != default["inputs_digest"]
    for response in (default, control_first):
        assert [
            (
                e["level"],
                e["reference"],
                e["adjustment"],
                e.get("priority"),
                e.get("best_vs_runner_up"),
            )
            for e in response["fit"]["effects"]
        ] == [
            ("10", "6", "dunnett", "primary", True),
            ("2", "6", "dunnett", None, None),
        ]


@pytest.mark.parametrize("refresh_status", ["needed", "running"])
def test_a_stale_run_withholds_only_its_response(study, refresh_status):
    peak = _versions(study.client, study.experiment_id)["Peak"]
    study.write(
        "PUT",
        "/responses",
        {"responses": [{"label": "Titer", "position": 2, "spec": peak["active_spec"]["spec"]}]},
    )
    study.refresh(study.run_ids)
    study.refresh(study.run_ids, "Titer")
    stale_run = study.run_ids[1]
    with Session(study.engine) as db:
        db.get_one(Run, stale_run).data_revision += 1
        db.commit()
    study.refresh([stale_run])
    if refresh_status == "running":
        study.queue_refresh([stale_run], "Titer")
        assert claim_response(study.engine) is not None

    read = study.client.get(study.root + "/effects")

    assert read.status_code == 200, read.text
    fitted, withheld = read.json()["responses"]
    assert (fitted["label"], fitted["outcome"], fitted["not_current"]) == ("Peak", "fitted", [])
    assert len(fitted["fit"]["units"]) == 4
    assert (withheld["label"], withheld["outcome"], withheld["withheld"]) == (
        "Titer",
        "withheld",
        "responses_not_current",
    )
    assert withheld["fit"] is None
    assert withheld["not_current"] == [
        {
            "run_id": str(stale_run),
            "run_name": "Flask 0",
            "freshness": "stale",
            "freshness_reasons": ["run_changed"],
            "refresh_status": refresh_status,
        }
    ]


def test_the_fit_reports_the_choices_from_its_pinned_plan(study):
    study.refresh(study.run_ids)

    fitted = study.effects()

    assert (fitted["analysis_plan_revision"], fitted["convention_version"]) == (1, 2)
    assert (fitted["fit"]["test_level"], fitted["fit"]["power"]) == (0.05, 0.80)
    assert fitted["fit"]["effects"][0]["adjustment"] == "pointwise"
    register = study.client.get("/api/analysis-choices").json()["choices"]
    assert register["effects_test_level_and_power"]["settable_at"] == ["organisation"]
    assert register["effects_test_level_and_power"]["made_before_results"]
    choices = {choice["key"]: choice for choice in fitted["choices"]}
    assert choices.keys() == {
        key
        for key, entry in register.items()
        if "effects_read" in entry["affects"]
        and entry["kind"] != "declaration"
        and key
        not in {
            "effects_lenth_screening",
            "effects_prediction_interval",
            "effects_optimum_search",
            "effects_limit_verdict",
        }
    }
    assert choices["analysis_scale"] == {
        "key": "analysis_scale",
        "value": "raw",
        "origin": {
            "kind": "default",
            "rule_id": "raw_analysis_scale",
            "rule_version": 1,
            "facts": [],
        },
        "non_default": False,
    }
    assert choices["effects_test_level_and_power"]["origin"] == {"kind": "convention", "version": 2}
    assert choices["effects_test_level_and_power"]["value"] == {"test_level": 0.05, "power": 0.80}
    assert choices["effects_lack_of_fit"]["origin"]["rule_id"] == (
        "pure_error_from_repeated_design_points"
    )
    assert choices["effects_lack_of_fit"]["origin"]["rule_version"] == 1
    fit = fitted["fit"]
    assert fit["fit_checks"]["pure_error"]["reason"] == "zero_pure_error"
    assert fit["fit_checks"]["lack_of_fit"]["reason"] == "no_lack_of_fit_df"
    assert fit["warnings"] == []
    assert choices["one_definition_per_response"]["origin"] == {"kind": "guarantee"}
    assert all(not choice["non_default"] for choice in choices.values())
    for key in (
        "effects_comparison_family",
        "effects_model_terms",
        "effects_reference_level",
        "effects_replicate_mean",
        "effects_run_eligibility",
        "effects_outlier_test",
        "cohort_exclusion",
    ):
        origin = choices[key]["origin"]
        assert (origin["kind"], origin["rule_id"], origin["rule_version"]) == (
            "default",
            register[key]["rule"]["id"],
            register[key]["rule"]["version"],
        )
    assert {"name": "response_scale", "value": "raw"} in choices["effects_replicate_mean"][
        "origin"
    ]["facts"]
    assert choices["effects_reference_level"]["origin"]["facts"] == [
        {"name": "design_levels", "value": {"Dose": ["2", "10"]}},
    ]


def test_mixed_planned_units_refuse_with_the_factor_and_unit_names(study):
    factor = study.client.get(study.root + "/factors").json()["factors"][0]
    unit = study.client.get(study.root + "/design-units").json()["units"][0]
    with Session(study.engine) as db:
        grams_per_liter = db.scalar(select(Unit.id).where(Unit.symbol == "g/L"))
    assert grams_per_liter is not None
    study.write(
        "PUT",
        "/factors",
        {
            "factors": [
                {
                    "id": factor["id"],
                    "unit_id": str(grams_per_liter),
                    "dimensionless": False,
                }
            ]
        },
    )
    study.write(
        "PUT",
        "/conditions",
        {
            "assignments": [
                {
                    "unit_id": unit["id"],
                    "factor_id": factor["id"],
                    "kind": "planned",
                    "value_numeric": "3",
                }
            ]
        },
    )

    refused = study.effects()

    assert refused["outcome"] == "refused"
    assert (
        refused["refusal"]["reason"],
        refused["refusal"]["factors"],
        refused["refusal"]["units"],
    ) == ("factor_units_differ", ["Dose"], [None, "g/L"])


def test_the_digest_tracks_plan_revisions_and_adopted_conventions(study):
    study.refresh(study.run_ids)
    first = study.effects()
    assert study.effects()["inputs_digest"] == first["inputs_digest"]

    insert_convention_version_three(study.engine)
    assert study.effects() == first
    document = {"schema_version": 1, "primary_question": "best_condition"}
    study.write("PUT", "/analysis-plan", {"document": document})
    revised = study.effects()
    assert (revised["analysis_plan_revision"], revised["convention_version"]) == (2, 2)
    assert revised["inputs_digest"] != first["inputs_digest"]

    study.write("PUT", "/analysis-plan", {"document": document, "convention_version": 3})
    adopted = study.effects()
    assert (adopted["analysis_plan_revision"], adopted["convention_version"]) == (3, 3)
    assert adopted["inputs_digest"] != revised["inputs_digest"]
    assert adopted["fit"] == revised["fit"] == first["fit"]
    assert next(
        choice["origin"]
        for choice in adopted["choices"]
        if choice["key"] == "effects_test_level_and_power"
    ) == {
        "kind": "convention",
        "version": 3,
    }


def test_a_response_without_an_analysis_plan_is_refused(study):
    unit = study.client.get(study.root + "/design-units").json()["units"][0]
    study.write(
        "PUT", "/design-units", {"units": [{"id": unit["id"], "design_role": "validation"}]}
    )
    experiment_id = UUID(study.root.rsplit("/", 1)[-1])
    with study.engine.begin() as db:
        db.exec_driver_sql("""
            ALTER TABLE experiment_analysis_plan_revisions DISABLE TRIGGER trg_analysis_plan_retained
        """)
        db.exec_driver_sql(
            "DELETE FROM experiment_analysis_plan_revisions WHERE experiment_id = %s",
            (experiment_id,),
        )
        db.exec_driver_sql("""
            ALTER TABLE experiment_analysis_plan_revisions ENABLE TRIGGER trg_analysis_plan_retained
        """)

    response = study.effects()

    assert response["outcome"] == "refused"
    assert response["refusal"]["reason"] == "analysis_plan_missing"
    assert response["analysis_plan_revision"] is response["convention_version"] is None
    assert response["fit"] is response["inputs_digest"] is None
    assert response["exclusions"] == {"validation": 1}
    choices = {choice["key"]: choice for choice in response["choices"]}
    assert "effects_test_level_and_power" not in choices
    assert choices["effects_reference_level"]["origin"]["facts"] == [
        {"name": "design_levels", "value": {"Dose": ["2", "10"]}},
    ]


def test_the_digest_follows_replicate_declarations_and_run_revisions_but_not_labels(study):
    study.refresh(study.run_ids)
    fitted = study.effects()
    unit_id = study.client.get(study.root + "/design-units").json()["units"][0]["id"]

    def edit_unit(**fields):
        study.write("PUT", "/design-units", {"units": [{"id": unit_id, **fields}]})
        return study.effects()

    relabelled = edit_unit(label="Renamed flask")
    undeclared = edit_unit(replicate_kind="unspecified")
    redeclared = edit_unit(replicate_kind="independent")

    assert (fitted["outcome"], relabelled["outcome"]) == ("fitted", "fitted")
    assert relabelled["inputs_digest"] == fitted["inputs_digest"]
    assert undeclared["refusal"]["reason"] == "undeclared_replicates"
    assert (undeclared["analysis_plan_revision"], undeclared["convention_version"]) == (1, 2)
    assert undeclared["inputs_digest"] != fitted["inputs_digest"]
    assert redeclared["inputs_digest"] == fitted["inputs_digest"]

    factor = study.client.get(study.root + "/factors").json()["factors"][0]
    study.write(
        "PUT",
        "/conditions",
        {
            "assignments": [
                {
                    "unit_id": unit_id,
                    "factor_id": factor["id"],
                    "kind": "recorded",
                    "value_numeric": "9",
                    "provenance": "Run log",
                }
            ]
        },
    )
    assert study.effects() == fitted

    sampled = study.client.post(
        f"/api/runs/{study.run_ids[0]}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 8},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert sampled.status_code == 201, sampled.text
    advanced = study.effects()

    assert advanced["withheld"] == "responses_not_current"
    assert advanced["inputs_digest"] != fitted["inputs_digest"]


def test_effects_are_a_private_read_for_workspace_viewers_only(
    study, api_client, principal_factory
):
    viewer = api_client(
        principal=principal_factory(
            "viewer",
            id=VIEWER_USER_ID,
            principal_type="user",
            roles=[],
            workspace_id=DEVELOPMENT_SANDBOX_ID,
        )
    )
    read = viewer.get(study.root + "/effects")
    assert read.status_code == 200, read.text
    assert read.headers["Cache-Control"] == "private, no-store"
    assert read.json()["active_responses"] == 1
    response_id = read.json()["responses"][0]["response_id"]
    repeated = viewer.get(study.root + "/effects", params={"response_ids": [response_id] * 2})
    assert repeated.status_code == 422
    assert repeated.json() == {"detail": {"code": "invalid_effects_selection"}}

    outsider = api_client(
        principal=principal_factory(
            "scientist",
            id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            roles=["scientist"],
            workspace_id=COMPANY_HISTORY_ID,
        )
    )
    hidden = outsider.get(study.root + "/effects")

    assert hidden.status_code == 404
    assert hidden.json() == {"detail": {"code": "not_found"}}
    assert hidden.headers["Cache-Control"] == "private, no-store"


@pytest.mark.parametrize("study", ["log"], indirect=True)
def test_a_log_response_is_fitted_on_its_declared_scale(study):
    study.refresh(study.run_ids)

    fitted = study.effects()

    assert (fitted["outcome"], fitted["scale"], fitted["fit"]["scale"]) == ("fitted", "log", "log")
    doses = {str(run): "2" if index < 2 else "10" for index, run in enumerate(study.run_ids)}
    matrix = study.client.get(study.root + "/matrix").json()["rows"]
    values = {row["id"]: row["cells"][0]["scalar"]["value"] for row in matrix if row["id"] in doses}
    logs = {unit["run_ids"][0]: unit["response"] for unit in fitted["fit"]["units"]}
    assert logs == {run: math.log(values[run]) for run in doses}
    expected = fit_study_effects(
        [StudyUnit(run, None, {"Dose": dose}, [values[run]], True) for run, dose in doses.items()],
        ("Dose",),
        Scale.LOG,
        test_level=0.05,
        power=0.80,
    )
    (effect,) = fitted["fit"]["effects"]
    assert isinstance(expected, StudyEffects)
    assert effect["estimate"] == pytest.approx(expected.effects[0].estimate, rel=1e-12)
    mean = {
        level: sum(logs[run] for run in doses if doses[run] == level) / 2 for level in ("2", "10")
    }
    assert effect["estimate"] == pytest.approx(math.exp(mean["10"] - mean["2"]), rel=1e-12)

    changes = study.client.get(study.root + "/activity").json()["changes"]
    authored = next(
        change for change in changes if change["operation"] == "experiment.responses.write"
    )
    log_choice = {
        "key": "analysis_scale",
        "value": "log",
        "origin": {
            "kind": "person",
            "actor": authored["actor"],
            "principal_id": authored["actor_principal_id"],
            "time": authored["created_at"],
            "level": "response",
        },
        "non_default": True,
    }
    assert log_choice in fitted["choices"]

    (definition,) = study.client.get(study.root + "/responses").json()["responses"]
    spec = definition["active_spec"]["spec"]
    spec["calculation"]["method"] = "last:v1"
    study.write("PUT", "/responses", {"responses": [{"id": definition["id"], "spec": spec}]})
    assert log_choice in study.effects()["choices"]
