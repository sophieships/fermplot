"""The calibration instrument's seeds, truths, tally and null variant on small inputs."""

from __future__ import annotations

import math
import random

import pytest

from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.model import (
    fit_study_effects,
)
from app.services.effects.fit.result import Scale, StudyEffects
from scripts.study_calibration.design import (
    DEFAULT_BASE_SEED,
    FACTORS,
    MAX_INDEX,
    SEED_CEILING,
    UNUSED_FACTOR,
    DesignUnit,
    Stream,
    Variant,
    campaign_runs,
    design_units,
    run_recipe,
    sampled_series,
    seed_base,
    truth_runs,
)
from scripts.study_calibration.estimands import (
    KindStats,
    Truth,
    expected_estimate,
    functionals,
    linear_truths,
)
from scripts.study_calibration.tally import summarize, tally
from scripts.synth_data.studies.recipes import build_alpha_studies


def _seeds(base_seed: int, index: int) -> list[int]:
    return [
        *(run.seed for variant in Variant for run in campaign_runs(variant, base_seed, index)),
        *(run.seed for run in truth_runs(base_seed, index).values()),
    ]


def test_seeds_repeat_for_a_base_seed_and_never_collide_or_reuse_a_corpus_seed():
    seeds = [seed for index in range(40) for seed in _seeds(DEFAULT_BASE_SEED, index)]

    assert seeds == [seed for index in range(40) for seed in _seeds(DEFAULT_BASE_SEED, index)]
    assert len(set(seeds)) == len(seeds) == 40 * (28 + 28 + 19)
    assert not set(seeds) & {run.seed for run in build_alpha_studies().runs}
    assert _seeds(DEFAULT_BASE_SEED + 1, 0) != _seeds(DEFAULT_BASE_SEED, 0)
    assert max(_seeds(SEED_CEILING, MAX_INDEX - 1)) < 2**32
    with pytest.raises(ValueError, match="draw index"):
        seed_base(DEFAULT_BASE_SEED, MAX_INDEX, Stream.TRUTH)
    with pytest.raises(ValueError, match="base seed"):
        seed_base(600_000, 0, Stream.PLANTED)


def _unit(label: str, block: str, level: str) -> DesignUnit:
    return DesignUnit(label, block, {"F": level}, True, f"{block}{level}", normal=True)


# Unequal cells with the same allocation in each block, as in the pilot, so the model's
# block estimate is the difference of the count-weighted block means.
HAND_MADE = [
    _unit(f"{block}{level}{copy}", block, level)
    for block in ("1", "2")
    for level, copies in (("a", 2), ("b", 1))
    for copy in range(copies)
]


def _noiseless_fit(means: dict[str, float]):
    units = [StudyUnit(u.label, u.block, u.levels, [means[u.kind]], True) for u in HAND_MADE]
    fit = fit_study_effects(units, ("F",), Scale.RAW, test_level=0.05, power=0.80)
    assert isinstance(fit, StudyEffects)
    return {
        (effect.factor, effect.level, effect.reference): effect.estimate for effect in fit.effects
    }


def _truths(means: dict[str, float]) -> dict[str, dict]:
    stats = {kind: KindStats(runs=4, mean=mean, variance=0.0) for kind, mean in means.items()}
    return {
        name: linear_truths(function, sorted(means), stats)
        for name, function in functionals(HAND_MADE, ("F",)).items()
    }


def test_truths_of_a_noiseless_additive_design_equal_the_models_estimate():
    means = {"1a": 10.0, "1b": 13.0, "2a": 11.0, "2b": 14.0}

    estimates = _noiseless_fit(means)
    truths = _truths(means)

    assert estimates == pytest.approx({(None, "2", "1"): 1.0, ("F", "b", "a"): 3.0})
    for truth in truths.values():
        assert {key: t.value for key, t in truth.items()} == pytest.approx(estimates)
        assert all(t.mc_se == 0.0 for t in truth.values())


def test_block_truth_weights_cells_by_count_when_the_block_effect_differs_by_cell():
    means = {"1a": 10.0, "1b": 13.0, "2a": 11.0, "2b": 16.0}

    estimates = _noiseless_fit(means)
    truths = _truths(means)

    assert estimates[(None, "2", "1")] == pytest.approx(5 / 3)
    assert truths["expected_estimate"][(None, "2", "1")].value == pytest.approx(5 / 3)
    assert truths["equal_weight_design"][(None, "2", "1")].value == pytest.approx(2.0)
    assert truths["expected_estimate"][("F", "b", "a")].value == pytest.approx(4.0)


def test_monte_carlo_error_of_a_truth_follows_its_weights():
    means = {"1a": 10.0, "1b": 13.0, "2a": 11.0, "2b": 14.0}
    stats = {kind: KindStats(runs=5, mean=mean, variance=2.0) for kind, mean in means.items()}

    truth = linear_truths(functionals(HAND_MADE, ("F",))["expected_estimate"], sorted(means), stats)

    # The block estimate is block 2's mean less block 1's: weights 2/3 and 1/3 per block.
    block = truth[(None, "2", "1")]
    assert block is not None
    assert block.mc_se == pytest.approx(math.sqrt(2.0 / 5 * 10 / 9))


def test_tally_counts_a_covered_and_an_uncovered_interval_and_a_refusal():
    rng = random.Random(7)
    values = {unit.label: 10.0 + rng.gauss(0, 0.1) for unit in HAND_MADE}
    shifted = {
        label: value + (10.0 if label.startswith("2") else 0.0) for label, value in values.items()
    }

    def fit(observed, scale=Scale.RAW):
        units = [
            StudyUnit(u.label, u.block, u.levels, [observed[u.label]], True) for u in HAND_MADE
        ]
        return summarize(fit_study_effects(units, ("F",), scale, test_level=0.05, power=0.80))

    near, far = fit(values), fit(shifted)
    refused = fit({**values, "1a0": -1.0}, Scale.LOG)
    truth = {(None, "2", "1"): Truth(0.0, 0.0), ("F", "b", "a"): None}
    truths = dict.fromkeys(
        ("expected_estimate", "equal_weight_design", "equal_weight_normal"), truth
    )

    counted = tally(Variant.NULL, [near, far, refused], truths)

    block = next(row for row in counted["effects"] if row["factor"] is None)
    assert counted["fits"] == 2
    assert counted["refusals"] == {"non_positive_response": 1}
    assert block["fits"] == 2
    assert block["null"] is True
    assert block["truth"]["expected_estimate"]["covered"] == 1
    assert {row["factor"]: row["covered"] for row in counted["families"]} == {None: 1, "F": 0}
    factor = next(row for row in counted["effects"] if row["factor"] == "F")
    assert factor["null"] is False
    assert factor["truth"]["expected_estimate"] is None


def _cells(variant: Variant) -> dict[tuple[str, ...], set[str]]:
    kinds: dict[tuple[str, ...], set[str]] = {}
    for unit in design_units(variant):
        kinds.setdefault(tuple(unit.levels[name] for name in FACTORS), set()).add(unit.kind)
    return kinds


def test_null_variant_runs_block_two_on_block_ones_recipe_and_planted_does_not():
    assert all(len(kinds) == 1 for kinds in _cells(Variant.NULL).values())
    planted = _cells(Variant.PLANTED)
    assert all(len(kinds) >= 2 for kinds in planted.values())
    assert len(planted[("37", "1")]) == 3


def _pair(variant: Variant):
    units = design_units(variant)
    runs = campaign_runs(variant, DEFAULT_BASE_SEED, 0)
    by_label = {unit.label: run for unit, run in zip(units, runs, strict=True)}
    first = units[0]
    twin = next(u for u in units if u.block == "2" and u.levels == first.levels)
    short = {"seed": 1_500_000_001, "duration_h": 15.0}
    return [
        sampled_series(run_recipe(by_label[unit.label]).model_copy(update=short))
        for unit in (first, twin)
    ]


def test_same_seed_gives_the_same_run_across_blocks_only_in_the_null_variant():
    null_one, null_two = _pair(Variant.NULL)
    planted_one, planted_two = _pair(Variant.PLANTED)

    assert null_one == null_two
    assert planted_one != planted_two


def test_expected_estimate_of_every_null_term_is_zero_whatever_the_type_means():
    rng = random.Random(11)
    null_units = design_units(Variant.NULL)
    planted_units = design_units(Variant.PLANTED)
    null_means = {unit.kind: rng.uniform(1, 5) for unit in null_units}
    planted_means = {unit.kind: rng.uniform(1, 5) for unit in planted_units}

    null = expected_estimate(null_units, (*FACTORS, UNUSED_FACTOR), null_means)
    planted = expected_estimate(planted_units, FACTORS, planted_means)

    assert null[(None, "2", "1")] == pytest.approx(0.0, abs=1e-12)
    assert null[(UNUSED_FACTOR, "B", "A")] == pytest.approx(0.0, abs=1e-12)
    assert planted[(None, "2", "1")] != pytest.approx(0.0, abs=1e-6)
