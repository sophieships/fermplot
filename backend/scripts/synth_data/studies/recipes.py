"""Turn the designed studies into the ``alpha_studies`` campaign recipe.

Every executed unit becomes one ``CampaignRun`` whose overrides start from the program's
defaults in ``campaign_factory.PROGRAMS``, then apply the study's constants, the unit's
planned factor values (through each factor's recipe binding) and finally the unit's own
overrides. Seeds are deterministic per study and unit position. The campaign also carries
an unassigned program history (the pool the reference runs come from) and the seven QA
fixtures, unchanged from ``campaigns/quality_rule_test_suite.toml``.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from app.db.corpus.manifest import AnomalyProfile
from scripts.synth_data.models import CampaignRecipe, CampaignRun, PathologySpec
from scripts.synth_data.studies.definitions import (
    QA_FIXTURE_STUDY,
    STUDIES,
    STUDY_CONSTANTS,
    STUDY_START_DAY,
    StudySpec,
    UnitSpec,
    program_short,
    weekday,
)

ALPHA_STUDIES_CAMPAIGN = "alpha_studies"
HISTORY_PROGRAMS = (
    "FP-ECP-101",
    "FP-MAB-310",
    "FP-KOM-510",
    "FP-YEA-610",
    "FP-BAC-720",
    "FP-MAB-411",
    "FP-PEN-810",
)
HISTORY_RUNS_PER_PROGRAM = 8
HISTORY_SEED_BASE = 600_000
_HISTORY_SCALES = (2.0, 2.0, 15.0, 2.0, 250.0, 2.0, 15.0, 2000.0)
_HISTORY_SITES = {
    2.0: "Redwood City PD",
    15.0: "Redwood City PD",
    250.0: "Basel Pilot",
    2000.0: "Durham GMP",
}
_HISTORY_PROFILES: tuple[AnomalyProfile, ...] = (
    "normal",
    "normal",
    "process_development",
    "normal",
    "normal",
    "underperforming",
    "normal",
    "normal",
)
QA_CAMPAIGN_TOML = (
    Path(__file__).resolve().parents[1] / "campaigns" / "quality_rule_test_suite.toml"
)


def program_defaults(program: str) -> dict[str, Any]:
    """The ``campaign_factory.PROGRAMS`` entry for a program name."""
    from scripts.synth_data.campaign_factory import PROGRAMS

    for entry in PROGRAMS:
        if entry["program"] == program:
            return dict(entry)
    raise KeyError(f"unknown program {program!r}")


def history_run_key(program: str, index: int) -> str:
    """Corpus run key of one unassigned history run."""
    return f"history:{program_short(program)}-{index:04d}"


def history_runs() -> list[CampaignRun]:
    """Unassigned prior runs per program: the pool references are borrowed from."""
    runs: list[CampaignRun] = []
    counter = 0
    for program in HISTORY_PROGRAMS:
        defaults = program_defaults(program)
        for index in range(1, HISTORY_RUNS_PER_PROGRAM + 1):
            scale = _HISTORY_SCALES[index - 1]
            profile = _HISTORY_PROFILES[index - 1]
            seed = HISTORY_SEED_BASE + counter + 1
            name = f"{program_short(program)}-HIST-{index:04d}"
            overrides = {
                **defaults,
                "name": name,
                "seed": seed,
                "site": _HISTORY_SITES[scale],
                "scale_l": scale,
                "operation_mode": "fed_batch",
                "anomaly_profile": profile,
                "sampling_profile": "company_history",
                "run_start_day": weekday(20 + counter * 6),
                "tags": ["alpha_studies", "history", defaults["model_key"], profile],
            }
            if (program, index) == ("FP-KOM-510", 3):
                overrides["reported_productivity_g_l_h"] = 0.025
            runs.append(
                CampaignRun(
                    name=name,
                    seed=seed,
                    corpus_run_key=history_run_key(program, index),
                    recipe=defaults["model_key"],
                    overrides=overrides,
                )
            )
            counter += 1
    return runs


def unit_overrides(spec: StudySpec, unit: UnitSpec) -> dict[str, Any]:
    """Resolve one executed unit's ``RunRecipe`` overrides."""
    if spec is QA_FIXTURE_STUDY:
        return _qa_overrides(spec, unit)
    defaults = program_defaults(spec.program)
    position = spec.units.index(unit) + 1
    overrides: dict[str, Any] = {
        **defaults,
        "name": spec.run_name(unit),
        "seed": spec.seed_base + position,
        "site": unit.site or spec.site,
        "scale_l": unit.scale_l if unit.scale_l is not None else spec.scale_l,
        "operation_mode": "fed_batch",
        "anomaly_profile": unit.anomaly_profile,
        "sampling_profile": "company_history",
        "run_start_day": STUDY_START_DAY[spec.key] + unit.run_start_day,
        "tags": [
            "alpha_studies",
            spec.key,
            defaults["model_key"],
            unit.anomaly_profile,
            f"scale_{int(unit.scale_l if unit.scale_l is not None else spec.scale_l)}l",
        ],
    }
    overrides.update(STUDY_CONSTANTS.get(spec.key, {}))
    for factor in spec.factors:
        if factor.recipe_field is None or factor.name not in unit.planned:
            continue
        overrides[factor.recipe_field] = factor.recipe_value(unit.planned[factor.name])
    overrides.update(unit.overrides)
    return overrides


def _qa_overrides(spec: StudySpec, unit: UnitSpec) -> dict[str, Any]:
    # The fixture recipes stay exactly as the TOML declares them; only manifest-level
    # placement (program, site, calendar, tags) is added, which does not touch the data.
    return {
        "name": spec.run_name(unit),
        "seed": unit.overrides["seed"],
        "program": spec.program,
        "site": spec.site,
        "scale_l": spec.scale_l,
        "anomaly_profile": "pathology" if unit.planned["Scenario"] != "clean" else "normal",
        "run_start_day": STUDY_START_DAY[spec.key] + unit.run_start_day,
        "tags": ["alpha_studies", spec.key, "quality_rule_test_suite"],
    }


def _qa_pathologies() -> dict[str, list[PathologySpec]]:
    payload = tomllib.loads(QA_CAMPAIGN_TOML.read_text())
    return {
        run["name"]: [PathologySpec.model_validate(spec) for spec in run.get("pathologies", [])]
        for run in payload["runs"]
    }


def study_runs(spec: StudySpec) -> list[CampaignRun]:
    """Campaign runs for one study's executed units."""
    runs: list[CampaignRun] = []
    qa_pathologies = _qa_pathologies() if spec is QA_FIXTURE_STUDY else {}
    for unit in spec.executed_units():
        overrides = unit_overrides(spec, unit)
        recipe = overrides.get("model_key", "ecoli_glucose_baseline")
        runs.append(
            CampaignRun(
                name=overrides["name"],
                seed=overrides["seed"],
                corpus_run_key=spec.run_key(unit),
                recipe=recipe,
                overrides=overrides,
                pathologies=qa_pathologies.get(
                    unit.planned.get("Scenario"), list(unit.pathologies)
                ),
            )
        )
    return runs


def build_alpha_studies() -> CampaignRecipe:
    """The complete ``alpha_studies`` campaign: history, then each study in order."""
    runs = history_runs()
    for spec in STUDIES:
        runs.extend(study_runs(spec))
    return CampaignRecipe(name=ALPHA_STUDIES_CAMPAIGN, runs=runs)
