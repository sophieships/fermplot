"""The Effects read chooses coding on planned units and the selected model."""

from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_choice_records import DefaultOrigin, PersonOrigin
from app.schemas.study_effects import EffectsFit
from app.services.effects.fit import Refusal, Scale, StudyEffects, StudyUnit, fit_study_effects
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from scripts.effects_reference.least_squares import compute
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies
from tests.test_study_effects_reference import _fixture
from tests.test_study_effects_units import A, B, _fitted, _square


def _fit_numeric_pair(levels, model=None):
    units = [
        StudyUnit(str(i), None, {"A": a, "B": b}, [1.0], True) for i, (a, b) in enumerate(levels)
    ]

    return fit_study_effects(
        units,
        ("A", "B"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model=model,
        declared_numeric=("A", "B"),
    )


@pytest.mark.reference
def test_single_level_category_is_named_when_interactions_are_requested():
    units = [
        StudyUnit(str(i), None, {"A": str(i % 2), "B": str(i // 2 % 2), "C": "only"}, [1.0], True)
        for i in range(8)
    ]
    result = fit_study_effects(
        units,
        ("A", "B", "C"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="two_factor_interactions",
    )

    assert isinstance(result, Refusal)
    assert (result.reason, result.factors) == ("single_level_factor", ("C",))


@pytest.mark.reference
@pytest.mark.parametrize("model", ["main_effects", "two_factor_interactions"])
@pytest.mark.parametrize("extra", [[], [("0", "0")]])
def test_nearly_collinear_numeric_factors_refuse_effects_on_a_constant_response(model, extra):
    levels = [("-1", "-1"), ("-0.5", "-0.49999999999999"), ("0.5", "0.5"), ("1", "1")]
    result = _fit_numeric_pair(levels + extra, model=model)

    assert isinstance(result, Refusal)
    assert (result.reason, result.factors) == ("rank_deficient", ("B",))


@pytest.mark.reference
@pytest.mark.parametrize(
    ("b", "model", "residual_df"),
    [("1e-15", "two_factor_interactions", 1), ("0", "main_effects", 2)],
)
def test_model_selection_distinguishes_a_small_interaction_column_from_zero(b, model, residual_df):
    levels = [("-1", "0"), ("1", "0"), ("0", "-1"), ("0", "1"), ("1", b)]
    result = _fit_numeric_pair(levels)

    assert isinstance(result, StudyEffects)
    assert (result.model, result.residual_df) == (model, residual_df)


@pytest.mark.reference
def test_constant_response_has_no_effects_on_an_estimable_nearly_collinear_design():
    levels = [("-1", "-1"), ("-0.5", "-0.49999999999"), ("0", "0"), ("0.5", "0.5"), ("1", "1")]
    result = _fit_numeric_pair(levels, model="main_effects")

    assert isinstance(result, StudyEffects)
    assert result.effects
    assert all(effect.estimate == 0 and not effect.resolved for effect in result.effects)


def test_numeric_center_runs_stay_in_the_fit(prepared_studies):
    titer = prepared_studies.response("Titer")
    runs = _square(prepared_studies, titer, ("2", "3", "center_point"))
    entry = _fitted(prepared_studies, titer, runs, (replace(A, kind="numeric"), B))
    fit = entry.fit
    center_id = str(runs[-1].unit.id)
    coding = fit.factor_coding["A"]
    point = next(point for point in fit.design_points if point.unit_id == center_id)

    assert (coding.kind, coding.center, coding.half_range) == ("numeric", 2, 1)
    assert point.coded == [0.0, "3"]
    assert center_id in {unit.unit_id for unit in fit.units}
    assert [(cell.levels, cell.units) for cell in fit.cells] == [(["1"], 4), (["3"], 5)]
    choice = next(choice for choice in entry.choices if choice.key == "effects_factor_coding")
    assert choice.value == {"A": "numeric", "B": "categorical"}
    assert isinstance(choice.origin, DefaultOrigin)
    assert any(
        fact.name == "factor_kinds" and fact.value == choice.value for fact in choice.origin.facts
    )


def test_interaction_means_predict_unrun_numeric_pairs_with_pointwise_intervals(prepared_studies):
    titer = prepared_studies.response("Titer")
    runs = _square(prepared_studies, titer, ("2", "3", "center_point"))
    fit = _fitted(prepared_studies, titer, runs, (replace(A, kind="numeric"), B)).fit

    (interaction,) = fit.interaction_means
    assert interaction.factors == ["A", "B"]
    assert [(cell.levels, cell.units, cell.run) for cell in interaction.cells] == [
        (["1", "1"], 2, True),
        (["1", "3"], 2, True),
        (["2", "1"], 0, False),
        (["2", "3"], 1, True),
        (["3", "1"], 2, True),
        (["3", "3"], 2, True),
    ]
    predicted = interaction.cells[2]
    assert (predicted.estimate, predicted.low, predicted.high) == pytest.approx(
        (4.65, 3.805, 5.495), abs=0.001
    )


def test_box_behnken_defaults_to_a_numeric_quadratic_and_honors_overrides(prepared_studies):
    inputs = _fixture("F")["inputs"]
    factors = [ActiveFactor(uuid4(), factor["name"], 1, "numeric") for factor in inputs["factors"]]
    titer = prepared_studies.response("Titer").model_copy(
        update={"objective": ResponseObjective.DESCRIPTIVE}
    )
    runs = [
        prepared_studies.run(
            {titer.id: row["response"]},
            {factor.id: level for factor, level in zip(factors, row["levels"], strict=True)},
            design_role=(
                "center_point" if row["levels"] == ["1.95", "0.35", "3.75"] else "factorial"
            ),
        )
        for row in inputs["units"]
    ]
    study = prepared_studies.study([titer], runs)
    scales = prepared_studies.raw(study)

    suggested_read, _, _ = study_effects(study, factors, scales, EFFECTS_PLAN)
    (suggested,) = suggested_read.responses
    plan = replace(EFFECTS_PLAN, model="two_factor_interactions")
    requested_read, _, _ = study_effects(study, factors, scales, plan)
    (requested,) = requested_read.responses

    assert isinstance(suggested.fit, EffectsFit)
    assert suggested.fit.model == "full_quadratic"
    assert all(coding.kind == "numeric" for coding in suggested.fit.factor_coding.values())
    effect = next(
        effect
        for effect in suggested.fit.effects
        if (effect.factor, effect.level, effect.reference) == ("A", "3.25", "0.65")
    )
    assert effect.adjustment == "tukey_kramer"
    assert (effect.estimate, effect.low, effect.high) == pytest.approx(
        (1.61925, 1.487202711134417, 1.7512972888655831)
    )
    assert isinstance(requested.fit, EffectsFit)
    assert requested.fit.model == "two_factor_interactions"
    assert all(coding.kind == "numeric" for coding in requested.fit.factor_coding.values())

    author = PersonOrigin(
        kind="person",
        actor="Scientist",
        principal_id=uuid4(),
        time=datetime.now(UTC),
        level="experiment",
        analysis_plan_revision=2,
    )
    numeric = {factor.id: ("number", author) for factor in factors}
    for model, terms in ((None, "quadratic"), ("main_effects", "main")):
        plan = replace(EFFECTS_PLAN, revision=2, model=model, factor_codings=numeric)
        read, _, _ = study_effects(study, factors, scales, plan)
        (revised,) = read.responses
        reference = compute(inputs, {"terms": terms})
        fit = revised.fit
        assert isinstance(fit, EffectsFit)
        assert fit.model == (model or "full_quadratic")
        assert all(coding.kind == "numeric" for coding in fit.factor_coding.values())
        assert (fit.residual_df, fit.residual_sum_of_squares) == pytest.approx(
            (reference["df"], reference["rss"]), rel=1e-9, abs=1e-12
        )
        for factor, expected in reference["effects"].items():
            levels = next(item["levels"] for item in inputs["factors"] if item["name"] == factor)
            effect = next(
                item
                for item in fit.effects
                if (item.factor, item.level, item.reference) == (factor, levels[-1], levels[0])
            )
            if sum(margin.factor == factor for margin in fit.margins) > 2:
                assert effect.estimate == pytest.approx(expected["estimate"], rel=1e-9, abs=1e-12)
                assert effect.low <= expected["interval"][0] + 1e-12
                assert effect.high >= expected["interval"][1] - 1e-12
                continue
            assert (
                effect.estimate,
                effect.low,
                effect.high,
                effect.resolution_threshold,
                effect.detectable_effect,
            ) == pytest.approx(
                (
                    expected["estimate"],
                    *expected["interval"],
                    expected["threshold"],
                    expected["detectable"],
                ),
                rel=1e-9,
                abs=1e-12,
            )
        assert revised.inputs_digest != suggested.inputs_digest

    categorical = {factor.id: ("categories", author) for factor in factors}
    plan = replace(
        EFFECTS_PLAN, revision=2, model="two_factor_interactions", factor_codings=categorical
    )
    read, _, _ = study_effects(study, factors, scales, plan)
    (refused,) = read.responses
    assert refused.fit is None
    assert refused.refusal is not None
    assert refused.refusal.reason == "interaction_not_estimable"


@pytest.mark.parametrize(
    ("confidence", "warnings"),
    [
        (0.95, ["lack_of_fit_resolved", "curvature_resolved"]),
        (0.998, ["curvature_resolved"]),
        (0.999, []),
    ],
)
def test_the_read_warns_at_the_pinned_test_level(prepared_studies, confidence, warnings):
    inputs = _fixture("A1")["inputs"]
    factors = [ActiveFactor(uuid4(), item["name"], 1, "numeric") for item in inputs["factors"]]
    titer = prepared_studies.response("Titer")
    runs = [
        prepared_studies.run(
            {titer.id: row["response"]},
            {factor.id: level for factor, level in zip(factors, row["levels"], strict=True)},
            design_role=("center_point" if row["levels"] == ["32", "6.7", "0.4"] else "factorial"),
        )
        for row in inputs["units"]
    ]
    study = prepared_studies.study([titer], runs)
    plan = replace(
        EFFECTS_PLAN,
        model="main_effects",
        convention=EFFECTS_PLAN.convention.model_copy(update={"confidence_level": confidence}),
    )

    read, _, _ = study_effects(study, factors, prepared_studies.raw(study), plan)
    (entry,) = read.responses

    assert isinstance(entry.fit, EffectsFit)
    assert entry.fit.fit_checks.lack_of_fit.p_value == pytest.approx(0.004319071755194142)
    assert entry.fit.fit_checks.curvature.p_value == pytest.approx(0.0014425266771876158)
    assert [term.factors for term in entry.fit.terms] == [["A"], ["B"], ["C"]]
    assert entry.fit.warnings == warnings
