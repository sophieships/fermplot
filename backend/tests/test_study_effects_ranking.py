"""Response limits select the leading comparison without narrowing its family."""

from dataclasses import replace
from uuid import uuid4

import pytest

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.schemas.study_effects import EffectsFit
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies
from tests.test_study_effects_cancellation import _crossed_plots, _fit

pytestmark = pytest.mark.reference


@pytest.fixture
def recipes(prepared_studies):
    recipe = ActiveFactor(uuid4(), "Recipe", 1)
    feed = ActiveFactor(uuid4(), "Feed", 1)
    titer = prepared_studies.response()
    runs = [
        prepared_studies.run(
            {titer.id: mean + shift + error},
            {recipe.id: name, feed.id: setting},
        )
        for name, mean in (("A", 4), ("B", 8), ("C", 12))
        for setting, shift in (("low", 0), ("high", 0.25))
        for error in (-0.1, 0.1)
    ]

    def fit(objective=ResponseObjective.MAXIMIZE, *, control=None, **bounds):
        response = titer.model_copy(update={"objective": objective})
        study = prepared_studies.study([response], runs)
        plan = EFFECTS_PLAN
        if bounds:
            limit = AnalysisPlanResponseLimit(response_id=response.id, **bounds)
            plan = replace(plan, response_limits={response.id: limit})
        result, _, _ = study_effects(
            study,
            [recipe, feed],
            prepared_studies.raw(study),
            plan,
            control_levels={recipe.id: control} if control else None,
        )
        fitted = result.responses[0].fit
        assert isinstance(fitted, EffectsFit)
        return fitted

    return fit


def _recipe_intervals(fit):
    return {
        tuple(sorted((effect.level, effect.reference))): (effect.low, effect.high)
        if effect.level > effect.reference
        else (-effect.high, -effect.low)
        for effect in fit.effects
        if effect.factor == "Recipe"
    }


def test_only_two_recipes_pass_in_a_two_factor_study(recipes):
    fit = recipes(upper=10)
    assert fit.ranking_limits["Recipe"].verdicts == {"A": "pass", "B": "pass", "C": "fail"}
    assert fit.best_levels["Recipe"] == "B"
    lead = fit.effects[0]
    assert (lead.level, lead.reference, lead.priority) == ("B", "A", "primary")
    assert lead.best_vs_runner_up
    assert fit.ranking_limits["Feed"].verdicts == {"high": "unknown", "low": "unknown"}
    pairs = _recipe_intervals(fit)
    assert len(pairs) == 3
    assert pairs == _recipe_intervals(recipes(ResponseObjective.DESCRIPTIVE))


def test_an_unknown_one_unit_verdict_keeps_the_level_ranked(recipes):
    fit = recipes(upper=8.1)
    assert fit.ranking_limits["Recipe"].verdicts == {"A": "pass", "B": "unknown", "C": "fail"}
    assert fit.best_levels["Recipe"] == "B"
    lead = fit.effects[0]
    assert (lead.level, lead.reference, lead.best_vs_runner_up) == ("B", "A", True)


def test_minimizing_skips_a_failing_control_but_keeps_its_comparisons(recipes):
    fit = recipes(ResponseObjective.MINIMIZE, control="A", lower=6)
    assert fit.best_levels["Recipe"] == "B"
    assert [
        (e.level, e.reference, e.adjustment, e.best_vs_runner_up)
        for e in fit.effects
        if e.factor == "Recipe"
    ] == [
        ("B", "C", "tukey_kramer", True),
        ("B", "A", "dunnett", False),
        ("C", "A", "dunnett", False),
    ]


def test_no_surviving_level_explains_the_missing_lead_and_keeps_every_pair(recipes):
    fit = recipes(upper=1)
    assert not fit.best_levels
    assert fit.ranking_limits["Recipe"].reason == "all_levels_failed"
    assert fit.ranking_limits["Feed"].reason == "all_levels_failed"
    assert len(fit.effects) == 4
    assert all(not e.best_vs_runner_up and e.priority is None for e in fit.effects)


def test_one_eligible_level_has_no_runner_up(recipes):
    fit = recipes(lower=6, upper=10)
    assert fit.best_levels["Recipe"] == "B"
    assert fit.ranking_limits["Recipe"].reason == "one_eligible_level"
    assert not any(e.best_vs_runner_up for e in fit.effects if e.factor == "Recipe")


def test_a_range_uses_the_wider_two_sided_prediction_interval(recipes):
    assert recipes(upper=8.6).ranking_limits["Recipe"].verdicts["B"] == "pass"
    assert recipes(lower=1, upper=8.6).ranking_limits["Recipe"].verdicts["B"] == "unknown"


def test_split_plot_predictions_are_unknown_and_leave_the_leaders_eligible():
    fit = _fit(
        *_crossed_plots(lambda a, plot, b: 5 + a + b),
        objective=ResponseObjective.MAXIMIZE,
        response_limit=AnalysisPlanResponseLimit(response_id=uuid4(), upper=1),
    )
    assert fit.ranking_limits["A"].verdicts == {"0": "unknown", "1": "unknown"}
    assert fit.best_levels == {"A": "1", "B": "0"}
    assert all(effect.best_vs_runner_up for effect in fit.effects)
