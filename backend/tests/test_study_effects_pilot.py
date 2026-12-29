"""The alpha pilot study's numbers in #2107, from its regenerated measurements."""

import json
from pathlib import Path
from uuid import uuid4

import pytest

from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.model import (
    fit_study_effects,
)
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies

PILOT = json.loads(
    (Path(__file__).parent / "fixtures/study_effects/ecoli_induction_pilot.json").read_text()
)["units"]
TEMPERATURE = ActiveFactor(uuid4(), "Induction temperature", 1)
IPTG = ActiveFactor(uuid4(), "IPTG", 1)


@pytest.fixture
def pilot(prepared_studies):
    titer, acetate = prepared_studies.response("Titer"), prepared_studies.response("Max acetate")

    def read(*extra):
        runs = [
            prepared_studies.run(
                {titer.id: unit["titer"], acetate.id: unit["max_acetate"]},
                {
                    TEMPERATURE.id: unit["induction_temperature"],
                    IPTG.id: unit["iptg"],
                    **{factor.id: unit["block_label"] for factor in extra},
                },
                block_label=unit["block_label"],
                sample_role=unit["sample_role"],
                design_role=unit["design_role"],
                replicate_kind=unit["replicate_kind"],
            )
            for unit in PILOT
        ]
        study = prepared_studies.study([titer, acetate], runs)
        factors = (TEMPERATURE, IPTG, *extra)
        effects, _, _ = study_effects(study, factors, prepared_studies.raw(study), EFFECTS_PLAN)
        return effects.responses

    return read


def _interaction(entry):
    return next(term for term in entry.fit.terms if len(term.factors) == 2)


def test_the_pilot_is_28_units_in_two_blocks_with_every_unit_used(pilot):
    titer, acetate = pilot()

    assert (titer.outcome, acetate.outcome) == ("fitted", "fitted")
    assert titer.exclusions == {} and len(titer.fit.units) == 28
    assert titer.fit.residual_df == 18


def test_titer_on_the_raw_scale(pilot):
    titer, _ = pilot()

    interaction = _interaction(titer)
    assert (interaction.numerator_df, interaction.denominator_df) == (4, 18)
    assert round(interaction.f_statistic, 2) == 4.67
    assert round(interaction.p_value, 4) == 0.0092
    block = next(effect for effect in titer.fit.effects if effect.factor is None)
    assert [round(value, 3) for value in (block.estimate, block.low, block.high)] == [
        -0.106,
        -0.323,
        0.110,
    ]
    assert round(block.detectable_effect, 3) == 0.305 and not block.resolved


def test_max_acetate_on_the_raw_scale(pilot):
    _, acetate = pilot()

    interaction = _interaction(acetate)
    assert (interaction.numerator_df, interaction.denominator_df) == (4, 18)
    assert round(interaction.f_statistic, 2) == 42.85
    assert f"{interaction.p_value:.1e}" == "5.8e-09"


def test_titer_on_the_log_scale_has_a_block_ratio_near_one():
    units = [
        StudyUnit(
            unit["unit"],
            unit["block_label"],
            {"Induction temperature": unit["induction_temperature"], "IPTG": unit["iptg"]},
            [unit["titer"]],
            unit["replicate_kind"] == "independent",
        )
        for unit in PILOT
    ]

    result = fit_study_effects(
        units, ("Induction temperature", "IPTG"), Scale.LOG, test_level=0.05, power=0.80
    )

    assert isinstance(result, StudyEffects)
    block = next(effect for effect in result.effects if effect.factor is None)
    assert block.low is not None and block.high is not None
    assert [round(value, 3) for value in (block.estimate, block.low, block.high)] == [
        0.920,
        0.804,
        1.054,
    ]


def test_a_factor_that_copies_the_blocks_refuses_naming_it(pilot):
    copy = ActiveFactor(uuid4(), "Block", 1)

    for entry in pilot(copy):
        assert (entry.outcome, entry.refusal.reason, entry.refusal.factors) == (
            "refused",
            "rank_deficient",
            ["Block"],
        )
