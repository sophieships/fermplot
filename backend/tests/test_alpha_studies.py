"""Designed alpha studies: definitions, campaign recipes and the studies.json sidecar."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.db.corpus.studies import (
    StudiesSidecar,
    StudyDefinition,
    StudyLifecycle,
    StudyResponse,
)
from app.db.corpus.study_design import condition_text
from app.db.seeds.metrics import BIOPROCESS_METRICS
from scripts.synth_data.campaign_factory import build_campaign, generated_campaign_names
from scripts.synth_data.generate import _load_campaign
from scripts.synth_data.models import RunRecipe, SamplePoint
from scripts.synth_data.pathologies import apply_pathologies
from scripts.synth_data.studies.definitions import (
    CHO_CAMPAIGN,
    ECOLI_INDUCTION_DOE,
    QA_FIXTURE_STUDY,
    STUDIES,
    sidecar_study,
)
from scripts.synth_data.studies.recipes import HISTORY_PROGRAMS, HISTORY_RUNS_PER_PROGRAM
from scripts.synth_data.studies.sidecar import (
    RecordedConditionsMissing,
    _campaign_conclusion,
    build_sidecar,
    post_generation,
    write_sidecar,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
UNIT_ROWS = BACKEND_DIR / "alembic" / "baseline" / "structural_rows.sql"
EXPECTED_UNITS = {
    "qa-fixtures": 7,
    "ecoli-induction-doe": 28,
    "cho-feed-strategy-doe": 11,
    "pichia-methanol-setpoint": 12,
    "yeast-clone-comparison": 21,
    "bacillus-medium-ph": 8,
    "ecoli-scale-up-ladder": 8,
    "cho-manufacturing-campaign": 24,
    "penicillin-golden-batch": 6,
}


def _seeded_unit_symbols() -> set[str]:
    pattern = re.compile(
        r"INSERT INTO public\.units \(id, symbol[^)]*\) VALUES \('[^']*', '([^']*)'"
    )
    return set(pattern.findall(UNIT_ROWS.read_text()))


def _recipe(run) -> RunRecipe:
    data = {**RunRecipe().model_dump(), **run.overrides}
    data.update(name=run.name, seed=run.seed, model_key=run.recipe, pathologies=run.pathologies)
    return RunRecipe.model_validate(data)


def test_definitions_render_a_valid_sidecar_with_the_contract_study_set():
    sidecar = build_sidecar()
    document = json.loads(sidecar.model_dump_json())
    assert document["schema_version"] == 2
    assert sidecar.corpus_name == "alpha_studies"
    assert [study.key for study in sidecar.studies] == list(EXPECTED_UNITS)
    for study in sidecar.studies:
        assert len(study.units) == EXPECTED_UNITS[study.key], study.key
        assert sum(response.is_primary for response in study.responses) == 1
        assert all(unit.recorded is None for unit in study.units)
    # Round trip through JSON exactly as the generator writes it.
    again = StudiesSidecar.model_validate(document)
    assert again == sidecar


def test_every_planned_value_sits_inside_its_factor_levels():
    for study in build_sidecar().studies:
        levels = {factor.name: factor.level_strings() for factor in study.factors}
        for unit in study.units:
            assert set(unit.planned) <= set(levels), (study.key, unit.label)
            for name, value in unit.planned.items():
                assert condition_text(value) in levels[name], (study.key, unit.label, name)


def test_unit_roles_replicates_blanks_and_references_follow_the_contract():
    studies = {study.key: study for study in build_sidecar().studies}
    ecoli = studies["ecoli-induction-doe"]
    assert {unit.block_label for unit in ecoli.units} == {"1", "2"}
    pichia = studies["pichia-methanol-setpoint"]
    weeks = {}
    for unit in pichia.units:
        weeks.setdefault(unit.block_label, set()).add(unit.planned["Methanol setpoint"])
    assert weeks == {f"Week {week}": {0.5, 1.5, 3.0, 5.0} for week in (1, 2, 3)}
    assert sum(unit.design_role == "center_point" for unit in ecoli.units) == 4
    assert all(unit.replicate_kind == "independent" for unit in ecoli.units)
    corners = [u for u in ecoli.units if u.replicate_group in {"T25-I0.1", "T37-I1"}]
    assert len(corners) == 8
    bacillus = studies["bacillus-medium-ph"]
    blank = [unit for unit in bacillus.units if unit.sample_role == "blank"]
    assert len(blank) == 1 and blank[0].corpus_run_key is None
    assert sum(unit.sample_role == "control" for unit in bacillus.units) == 1
    yeast = studies["yeast-clone-comparison"]
    assert sum(unit.sample_role == "control" for unit in yeast.units) == 3
    assert studies["pichia-methanol-setpoint"].references[0].corpus_run_key.startswith("history:")
    assert studies["penicillin-golden-batch"].references[0].corpus_run_key.startswith("history:")
    campaign = studies["cho-manufacturing-campaign"]
    assert campaign.lifecycle.status == "completed" and campaign.lifecycle.conclusion
    assert all(
        study.lifecycle.status == "active"
        for key, study in studies.items()
        if key != "cho-manufacturing-campaign"
    )


def test_no_factor_copies_the_blocks():
    for study in build_sidecar().studies:
        blocks = {unit.block_label for unit in study.units}
        if len(blocks - {None}) < 2:
            continue
        for factor in study.factors:
            pairs = {(unit.block_label, unit.planned.get(factor.name)) for unit in study.units}
            levels = {level for _, level in pairs}
            assert not len(pairs) == len(blocks) == len(levels), (study.key, factor.name)


def test_response_metrics_and_units_exist_in_the_seeded_catalog():
    codes = {metric["code"] for metric in BIOPROCESS_METRICS}
    symbols = _seeded_unit_symbols()
    assert len(symbols) == 17
    for study in build_sidecar().studies:
        for response in study.responses:
            if isinstance(response, StudyResponse):
                assert response.metric_code in codes, (study.key, response.label)
                if response.unit is not None:
                    assert response.unit in symbols, (study.key, response.label)
            else:
                assert {
                    item["metric_code"]
                    for item in response.inputs.model_dump(exclude_none=True).values()
                } <= codes, (study.key, response.label)
        for factor in study.factors:
            if factor.unit is not None:
                assert factor.unit in symbols, (study.key, factor.name)


def test_alpha_studies_campaign_builds_about_two_hundred_unique_runs():
    assert "alpha_studies" in generated_campaign_names()
    campaign = build_campaign("alpha_studies")
    history = HISTORY_RUNS_PER_PROGRAM * len(HISTORY_PROGRAMS)
    study_runs = sum(len(sidecar_study(spec).run_keys()) for spec in STUDIES)
    assert len(campaign.runs) == history + study_runs
    assert 170 <= len(campaign.runs) <= 230
    assert len({run.seed for run in campaign.runs}) == len(campaign.runs)
    assert len({run.name for run in campaign.runs}) == len(campaign.runs)
    assert len({run.corpus_run_key for run in campaign.runs}) == len(campaign.runs)
    for run in campaign.runs:
        recipe = _recipe(run)
        assert recipe.run_start_day is not None and recipe.run_start_day % 7 < 5, run.name
    keys = {run.corpus_run_key for run in campaign.runs}
    assert build_sidecar().all_run_keys() <= keys


def test_the_sensor_fixtures_start_before_every_other_run():
    campaign = build_campaign("alpha_studies")
    fixtures = {QA_FIXTURE_STUDY.run_key(unit) for unit in QA_FIXTURE_STUDY.executed_units()}
    days = {run.corpus_run_key: run.overrides["run_start_day"] for run in campaign.runs}

    assert max(days[key] for key in fixtures) < min(
        day for key, day in days.items() if key not in fixtures
    )


def test_study_runs_carry_planned_values_and_site_naming():
    campaign = build_campaign("alpha_studies")
    by_key = {run.corpus_run_key: run for run in campaign.runs}
    convention = re.compile(r"^[A-Z]{3}\d{3}-[A-Z]+\d{2}-[A-Z]\d{2}$")
    for spec in STUDIES:
        if spec is QA_FIXTURE_STUDY:
            continue
        for unit in spec.executed_units():
            run = by_key[spec.run_key(unit)]
            assert convention.match(run.name), run.name
            recipe = _recipe(run)
            assert recipe.program == spec.program
            for factor in spec.factors:
                if factor.recipe_field is not None:
                    expected = factor.recipe_value(unit.planned[factor.name])
                    assert getattr(recipe, factor.recipe_field) == expected, (run.name, factor)
    ecoli = [by_key[ECOLI_INDUCTION_DOE.run_key(u)] for u in ECOLI_INDUCTION_DOE.units]
    assert [r.overrides["anomaly_profile"] for r in ecoli].count("underperforming") == 1
    assert (
        max(r.overrides["run_start_day"] for r in ecoli)
        - min(r.overrides["run_start_day"] for r in ecoli)
        <= 28
    )
    campaign_runs = [
        run for run in campaign.runs if run.corpus_run_key.startswith("cho-manufacturing")
    ]
    days = sorted(run.overrides["run_start_day"] for run in campaign_runs)
    assert 330 <= days[-1] - days[0] <= 370
    profiles = [run.overrides["anomaly_profile"] for run in campaign_runs]
    assert profiles.count("process_development") == 1 and profiles.count("underperforming") == 1
    scale = [run for run in campaign.runs if run.corpus_run_key.startswith("ecoli-scale-up")]
    assert sorted({run.overrides["scale_l"] for run in scale}) == [2.0, 15.0, 250.0, 2000.0]
    assert {run.overrides["site"] for run in scale if run.overrides["scale_l"] == 2000.0} == {
        "Durham GMP"
    }


def test_qa_fixtures_are_the_unchanged_quality_rule_suite():
    original = {run.seed: run for run in _load_campaign("quality_rule_test_suite").runs}
    qa = [
        run for run in build_campaign("alpha_studies").runs if run.corpus_run_key.startswith("qa-")
    ]
    assert {run.seed: run.name for run in qa} == {
        1001: "QA-U01",
        1002: "QA-U02",
        1003: "QA-U03",
        1004: "QA-U04",
        1005: "QA-U05",
        1006: "QA-U06",
        1007: "QA-U07",
    }
    for run in qa:
        source = original[run.seed]
        assert run.recipe == source.recipe
        assert run.pathologies == source.pathologies
        assert set(run.overrides) <= {
            "name",
            "seed",
            "program",
            "site",
            "scale_l",
            "anomaly_profile",
            "run_start_day",
            "tags",
        }


def _fake_artifact(key: str, truth: dict, path: str = "run.truth.json", csv_path=None):
    return SimpleNamespace(
        manifest=SimpleNamespace(corpus_run_key=key),
        truth=truth,
        truth_path=Path(path),
        csv_path=csv_path,
    )


def _observed_study_csv(path, *, product, viability, opening=True):
    header = "Time (h),Product Concentration (g/L),Ethanol (g/L),Penicillin (g/L),Viability (%),Vessel Volume (L)\n"
    first = "0,0,0,0,98,1\n" if opening else ""
    path.write_text(f"{header}{first}312,{product},{product},{product},{viability},2\n")


def _observed_study_truth(run):
    return {
        "recipe": run.name,
        "model_key": run.recipe,
        "events": [
            {"event_type": "inoculation", "time_hours": 0},
            {"event_type": "harvest", "time_hours": 312},
        ],
        "series_groups": [
            {
                "time_column": "Time (h)",
                "metrics": [
                    "Product Concentration (g/L)",
                    "Ethanol (g/L)",
                    "Penicillin (g/L)",
                    "Vessel Volume (L)",
                ],
            }
        ],
    }


def test_sidecar_fills_recorded_from_truth_and_keeps_null_for_unexecuted_units(tmp_path):
    campaign = build_campaign("alpha_studies")
    artifacts = []
    csv_path = tmp_path / "observed.csv"
    _observed_study_csv(csv_path, product=4, viability=80)
    for run in campaign.runs:
        recipe = _recipe(run)
        achieved = {
            field: (
                getattr(recipe, field) + 0.2 if field.endswith("_c") else getattr(recipe, field)
            )
            for field in (
                "production_temperature_c",
                "inducer_mm",
                "feed_bolus_percent_per_day",
                "temperature_shift_h",
                "methanol_setpoint_g_l",
                "ph_setpoint",
                "clone",
                "medium",
            )
            if getattr(recipe, field) is not None
        }
        truth = {
            **_observed_study_truth(run),
            "scale_l": recipe.scale_l,
            "recorded_conditions": achieved,
        }
        artifacts.append(
            _fake_artifact(run.corpus_run_key, truth, f"{run.name}.truth.json", csv_path)
        )
    path = write_sidecar(tmp_path, artifacts, strict=True)
    sidecar = StudiesSidecar.model_validate(json.loads(path.read_text()))
    for study in sidecar.studies:
        for unit in study.units:
            if unit.corpus_run_key is None:
                assert unit.recorded is None and unit.recorded_provenance is None
                assert unit.productivity is None
            else:
                assert unit.recorded is not None, (study.key, unit.label)
                assert unit.recorded_provenance is not None
                assert set(unit.recorded) == set(unit.planned)
                assert unit.corpus_run_key in unit.recorded_provenance
                assert ".truth.json" in unit.recorded_provenance
                assert unit.productivity is not None
                assert unit.productivity.harvest_hours == 312
                assert unit.productivity.harvest_volume_l == 2
                assert unit.productivity.opening is None
    ecoli = next(s for s in sidecar.studies if s.key == "ecoli-induction-doe")
    unit = ecoli.units[1]
    assert unit.recorded is not None and unit.recorded_provenance is not None
    assert unit.recorded["Induction temperature"] == pytest.approx(
        unit.planned["Induction temperature"] + 0.2
    )
    assert "Induction temperature: simulated condition" in unit.recorded_provenance
    cho = next(s for s in sidecar.studies if s.key == "cho-feed-strategy-doe")
    assert (
        cho.units[0].recorded["Temperature shift day"]
        == cho.units[0].planned["Temperature shift day"]
    )
    campaign_study = next(s for s in sidecar.studies if s.key == "cho-manufacturing-campaign")
    assert campaign_study.lifecycle.conclusion is not None
    assert campaign_study.lifecycle.conclusion.startswith("24 of 24 batches")
    assert "assigned metadata" in campaign_study.units[0].recorded_provenance
    _observed_study_csv(csv_path, product=2, viability=60, opening=False)
    rebuilt = build_sidecar(artifacts)
    conclusion = next(
        s.lifecycle.conclusion for s in rebuilt.studies if s.key == "cho-manufacturing-campaign"
    )
    assert conclusion.startswith("0 of 24 batches")
    assert "B17" in conclusion and "B21" in conclusion
    assert post_generation("company_history_preview", tmp_path, []) is None


def test_sidecar_refuses_or_skips_runs_without_achieved_values(tmp_path):
    csv_path = tmp_path / "observed.csv"
    _observed_study_csv(csv_path, product=4, viability=80, opening=False)
    campaign = build_campaign("alpha_studies")
    artifacts = [
        _fake_artifact(
            run.corpus_run_key, {**_observed_study_truth(run), "scale_l": 2.0}, csv_path=csv_path
        )
        for run in campaign.runs
    ]
    with pytest.raises(RecordedConditionsMissing):
        build_sidecar(artifacts, strict=True)
    lenient = build_sidecar(artifacts)
    ecoli = next(s for s in lenient.studies if s.key == "ecoli-induction-doe")
    assert all(unit.recorded is None for unit in ecoli.units)


def _study(**overrides) -> dict:
    base = {
        "key": "demo",
        "name": "Demo",
        "experiment_type": "process_development",
        "factors": [
            {"name": "Temp", "kind": "numeric", "unit": "C", "position": 1, "levels": [25, 30]},
            {
                "name": "Lot",
                "kind": "categorical",
                "dimensionless": True,
                "position": 2,
                "levels": ["A", "B"],
            },
        ],
        "units": [
            {
                "label": "U01",
                "position": 1,
                "corpus_run_key": "demo:U01",
                "sample_role": "treatment",
                "planned": {"Temp": 25, "Lot": "A"},
            },
        ],
        "responses": [
            {
                "label": "Titer",
                "position": 1,
                "metric_code": "product_concentration",
                "unit": "g/L",
                "method": "last:v1",
                "is_primary": True,
            },
        ],
    }
    base.update(overrides)
    return base


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            {"units": [_study()["units"][0], {**_study()["units"][0], "position": 2}]},
            "unit labels must be unique",
        ),
        ({"units": [{**_study()["units"][0], "planned": {"Temp": 27}}]}, "declared levels"),
        (
            {
                "factors": [
                    {"name": "Lot", "kind": "categorical", "dimensionless": True, "position": 1}
                ]
            },
            "needs levels",
        ),
        (
            {
                "units": [
                    _study()["units"][0],
                    {**_study()["units"][0], "label": "U02", "position": 2},
                ]
            },
            "corpus_run_keys must be unique",
        ),
        (
            {
                "responses": [
                    _study()["responses"][0],
                    {**_study()["responses"][0], "label": "B", "position": 2},
                ]
            },
            "exactly one primary",
        ),
        ({"responses": [{**_study()["responses"][0], "method": "rate:v1"}]}, "method"),
        ({"responses": [{**_study()["responses"][0], "window": {"kind": "slope"}}]}, "window"),
        ({"lifecycle": {"status": "completed"}}, "needs a conclusion"),
        (
            {"units": [{**_study()["units"][0], "recorded": {"Temp": 25.1}}]},
            "recorded values and provenance go together",
        ),
        (
            {"references": [{"corpus_run_key": "demo:U01", "label": "Ref", "position": 1}]},
            "is also a unit",
        ),
        ({"units": [{**_study()["units"][0], "sample_role": "blank"}]}, "must not bind a run"),
        ({"extra": 1}, "extra"),
    ],
)
def test_sidecar_schema_refuses_contract_violations(change, message):
    with pytest.raises(ValidationError, match=message):
        StudyDefinition.model_validate(_study(**change))


def test_sidecar_schema_limits():
    many_factors = [
        {"name": f"F{i}", "kind": "numeric", "dimensionless": True, "position": i, "levels": [1]}
        for i in range(1, 22)
    ]
    with pytest.raises(ValidationError):
        StudyDefinition.model_validate(_study(factors=many_factors))
    many_responses = [
        {**_study()["responses"][0], "label": f"R{i}", "position": i, "is_primary": False}
        for i in range(1, 14)
    ]
    with pytest.raises(ValidationError):
        StudyDefinition.model_validate(_study(responses=many_responses))
    StudyLifecycle(status="completed", conclusion="Done.")
    with pytest.raises(ValidationError, match="completed studies only"):
        StudyLifecycle(status="active", acknowledge_incomplete_reason="x")


def test_response_spec_matches_the_scientific_spec_shape():
    response = StudyResponse.model_validate(
        {
            "label": "Max lactate",
            "position": 1,
            "metric_code": "lactate_conc",
            "unit": "g/L",
            "method": "max:v1",
            "window": {"kind": "phase", "phase_type": "production"},
            "objective": "within_range",
            "range_low": 0,
            "range_high": 2.5,
        }
    )
    spec = response.spec("metric-id", "unit-id")
    assert spec["selection"]["window"] == {
        "kind": "phase",
        "phase": {"policy": "unique_phase_type:v1", "phase_type": "production"},
    }
    assert spec["calculation"] == {"method": "max:v1", "parameters": {}}
    assert spec["output"] == {"unit_id": "unit-id", "dimensionless": False}
    upsert = response.upsert("metric-id", "unit-id")
    assert upsert["range_high"] == "2.5" and upsert["range_low"] == "0"
    event = StudyResponse.model_validate(
        {
            "label": "DO at induction",
            "position": 2,
            "metric_code": "do",
            "unit": "%",
            "method": "event_value:v1",
            "window": {
                "kind": "event",
                "event_kind": "induction",
                "selection": "nearest",
                "tolerance_hours": 0.5,
            },
        }
    )
    event_spec = event.spec("m", "u")
    assert event_spec["selection"]["window"] == {
        "kind": "event",
        "event": {"policy": "unique_event_kind:v1", "event_kind": "induction"},
    }
    assert event_spec["calculation"]["parameters"] == {
        "selection": "nearest",
        "tolerance_hours": 0.5,
    }


def test_campaign_b17_offset_changes_only_observations_from_168_hours():
    campaign = build_campaign("alpha_studies")
    runs = {
        run.corpus_run_key.rsplit(":", 1)[-1]: run
        for run in campaign.runs
        if run.corpus_run_key.startswith("cho-manufacturing-campaign:")
    }
    before = [
        SamplePoint(time_h=t, value=value)
        for t, value in ((167.75, 7.0), (168.0, 7.0), (200.0, None), (312.0, 7.0), (312.25, 7.0))
    ]
    recorded = {"pH": [point.model_copy() for point in before]}
    recipe = _recipe(runs["B17"])
    assert len(recipe.pathologies) == 1
    assert apply_pathologies(recorded, recipe.pathologies) == []
    assert [point.value for point in recorded["pH"]] == [7.0, 7.065, None, 7.065, 7.0]
    assert [point.value for point in before] == [7.0, 7.0, None, 7.0, 7.0]
    assert _recipe(runs["B16"]).pathologies == []
    assert _recipe(runs["B18"]).pathologies == []


@pytest.mark.parametrize("titer,viability", [(3.0, 70.0), (6.0, 100.0)])
def test_campaign_conclusion_uses_latest_observed_endpoints_and_inclusive_limits(
    tmp_path, titer, viability
):
    study = sidecar_study(CHO_CAMPAIGN)
    csv_path = tmp_path / "observed.csv"
    csv_path.write_text(
        "Time (h),Product Concentration (g/L),Viability (%)\n"
        f"312,{titer},{viability}\n0,0,98\n313,,\n"
    )
    artifacts = {
        unit.corpus_run_key: _fake_artifact(unit.corpus_run_key, {}, csv_path=csv_path)
        for unit in study.units
    }
    assert _campaign_conclusion(study, artifacts).startswith("24 of 24 batches")


@pytest.mark.parametrize(
    "method", ["min:v1", "max:v1", "sample_mean:v1", "last:v1", "event_value:v1"]
)
def test_each_supported_sidecar_method_emits_a_valid_scientific_spec(method):
    from uuid import uuid4

    from app.schemas.scientific_specs import ScientificSpecV1

    payload = {**_study()["responses"][0], "method": method, "window": {"kind": "all"}}
    if method == "event_value:v1":
        payload["window"] = {
            "kind": "event",
            "event_kind": "induction",
            "selection": "exact",
            "tolerance_hours": 0,
        }
    response = StudyResponse.model_validate(payload)
    assert (
        ScientificSpecV1.model_validate(
            response.spec(str(uuid4()), str(uuid4()))
        ).calculation.method
        == method
    )
