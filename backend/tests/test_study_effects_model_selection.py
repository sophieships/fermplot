"""Reference fits for prespecified interactions and exploratory model subsets."""

from dataclasses import replace
from itertools import product
from uuid import uuid4

import pytest

from app.schemas.study_effects import EffectsFit
from app.services.effects.fit import (
    Refusal,
    Scale,
    StudyEffects,
    StudyUnit,
    effects_coding_defaults,
    fit_study_effects,
)
from app.services.effects.retained.prepared_design import ActiveFactor, effects_suggestions
from app.services.effects.retained.read import study_effects
from scripts.effects_reference.designs import box_behnken, plackett_burman
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies
from tests.test_study_effects_reference import _fixture


@pytest.mark.reference
def test_phase_blocked_repeats_can_restore_one_selected_interaction():
    names = tuple(f"X{i}" for i in range(1, 9))
    points = plackett_burman(12)[:, :8]

    def repair(setting):
        rows = [*points, points[setting - 1], points[6]]
        units = [
            StudyUnit(
                str(index),
                "initial" if index <= 12 else "repair",
                dict(zip(names, map(str, row), strict=True)),
                [value],
                True,
            )
            for index, (row, value) in enumerate(
                zip(rows, [1, 2, 3, None, 5, 6, 7, 8, 9, 10, None, 12, 5, 15], strict=True),
                start=1,
            )
        ]
        return fit_study_effects(
            units,
            names,
            Scale.RAW,
            test_level=0.05,
            power=0.80,
            model="two_factor_interactions",
            declared_numeric=names,
            interaction_factors=("X3", "X2"),
        )

    refused = repair(5)
    assert isinstance(refused, Refusal)
    assert (refused.reason, refused.factors) == ("rank_deficient", ("X2", "X3"))
    result = repair(4)
    assert isinstance(result, StudyEffects)
    assert (len(result.units), result.residual_df) == (12, 1)
    assert result.residual_sum_of_squares == pytest.approx(1.5)
    [pair] = [term for term in result.terms if len(term.factors) == 2]
    assert pair.factors == ("X2", "X3")
    assert pair.sum_of_squares == pytest.approx(20.055555555555546)
    assert len(result.omitted_interactions) == 27


@pytest.mark.reference
@pytest.mark.parametrize(
    ("fixture", "df", "rss", "p_value"),
    [
        ("G", 3, 0.0094456, 0.00375587886235522),
        ("G2", 5, 0.0121051666666664, 0.0000779777049290731),
    ],
)
def test_definitive_screening_subset_recovers_pure_curvature(
    prepared_studies, fixture, df, rss, p_value
):
    inputs = _fixture(fixture)["inputs"]
    factors = [ActiveFactor(uuid4(), item["name"], 1, "numeric") for item in inputs["factors"]]
    response = prepared_studies.response()
    runs = [
        prepared_studies.run(
            {response.id: row["response"]},
            {factor.id: value for factor, value in zip(factors, row["levels"], strict=True)},
        )
        for row in inputs["units"]
    ]
    study = prepared_studies.study([response], runs)
    plan = replace(
        EFFECTS_PLAN,
        model="full_quadratic",
        model_factor_ids=tuple(item.id for item in factors if item.name in ("A", "C", "D")),
    )
    read, _, _ = study_effects(study, factors, prepared_studies.raw(study), plan)
    fit = read.responses[0].fit
    assert isinstance(fit, EffectsFit)
    assert fit.residual_df == df
    assert fit.residual_sum_of_squares == pytest.approx(rss)
    square = next(term for term in fit.terms if term.factors == ["D", "D"])
    assert square.p_value == pytest.approx(p_value)
    assert fit.candidate_refusal is not None
    assert fit.candidate_refusal.reason == "exploratory_model"


@pytest.mark.reference
@pytest.mark.parametrize("missing_center", [False, True])
def test_excluded_square_explains_both_fitted_squares_on_box_behnken_edges(
    prepared_studies, missing_center
):
    factors = [ActiveFactor(uuid4(), name, 1, "numeric") for name in ("A", "B", "C")]
    response = prepared_studies.response()
    runs = [
        prepared_studies.run(
            {response.id: float(row[2] ** 2) if i < 12 else None},
            {factor.id: str(value) for factor, value in zip(factors, row, strict=True)},
        )
        for i, row in enumerate(box_behnken()[: 13 if missing_center else 12])
    ]
    study = prepared_studies.study([response], runs)
    plan = replace(EFFECTS_PLAN, model_factor_ids=(factors[0].id, factors[1].id))
    read, predictors, _ = study_effects(study, factors, prepared_studies.raw(study), plan)
    fit = read.responses[0].fit
    assert isinstance(fit, EffectsFit)
    assert fit.model == "full_quadratic"
    assert [term.factors for term in fit.terms if term.sum_of_squares > 0] == [
        ["A", "A"],
        ["B", "B"],
    ]
    assert all(term.resolved is None for term in fit.terms)
    point = predictors[response.id].predict({"A": "0", "B": "0", "C": "0"})
    assert point["estimate"] == pytest.approx(2)
    assert point["confidence"] is None
    assert point["prediction"] is None
    [square] = fit.omitted_squares
    assert square.factors == ["C", "C"]
    [projection] = square.projections
    assert projection.exactly_confounded
    assert [(s.factor, s.second_factor) for s in projection.shifts] == [
        (None, None),
        ("A", "A"),
        ("B", "B"),
    ]
    assert [s.coefficient for s in projection.shifts] == pytest.approx([2, -1, -1])
    assert [s.correlation for s in projection.shifts[1:]] == pytest.approx([-0.5, -0.5])
    if missing_center:
        assert square.planned is not None
        assert not square.planned.projections[0].exactly_confounded


def test_an_omitted_factor_still_distinguishes_replicates_and_support(prepared_studies):
    a, b = (ActiveFactor(uuid4(), name, 1, "numeric") for name in ("A", "B"))
    response = prepared_studies.response()
    runs = [
        prepared_studies.run({response.id: value}, {a.id: left, b.id: right})
        for left, right, value in (("0", "0", 1), ("0", "1", 2), ("1", "0", 4))
    ]
    study = prepared_studies.study([response], runs)
    plan = replace(EFFECTS_PLAN, model="main_effects", model_factor_ids=(a.id,))
    read, predictors, _ = study_effects(study, [a, b], prepared_studies.raw(study), plan)
    fit = read.responses[0].fit
    assert isinstance(fit, EffectsFit)
    assert fit.fit_checks.pure_error.reason == "no_repeated_design_points"
    prediction = predictors[response.id].predict({"A": "1", "B": "1"})
    assert prediction["estimate"] == pytest.approx(4)
    assert prediction["support"]["status"] == "untested"


def test_cell_levels_follow_fitted_categories_while_points_keep_design_order(prepared_studies):
    lot, feed = (ActiveFactor(uuid4(), name, 1, "categorical") for name in ("Lot", "Feed"))
    response = prepared_studies.response()
    runs = [
        prepared_studies.run({response.id: value}, {lot.id: left, feed.id: right})
        for left, right, value in (("A", "X", 1), ("B", "X", 3), ("B", "Y", 4))
    ]
    study = prepared_studies.study([response], runs)
    plan = replace(EFFECTS_PLAN, model="main_effects", model_factor_ids=(feed.id,))
    read, _, _ = study_effects(study, [lot, feed], prepared_studies.raw(study), plan)
    fit = read.responses[0].fit
    assert isinstance(fit, EffectsFit)
    assert fit.factors == ["Feed"]
    assert [(cell.levels, cell.units) for cell in fit.cells] == [(["X"], 2), (["Y"], 1)]
    assert fit.setting_factors == ["Lot", "Feed"]
    assert sorted(p.levels for p in fit.design_points) == [["A", "X"], ["B", "X"], ["B", "Y"]]


@pytest.mark.reference
@pytest.mark.parametrize("modeled", [(), ("A", "B")])
def test_omitted_pair_projects_onto_the_selected_categorical_interaction(modeled):
    names = ("A", "B", "C", "D")
    units = [
        StudyUnit(str(i), None, dict(zip(names, row, strict=True)), [float(i)], True)
        for i, row in enumerate(("----", "--++", "-+-+", "-++-", "+--+", "+-+-", "++--", "++++"))
    ]
    result = fit_study_effects(
        units,
        names,
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="two_factor_interactions",
        model_factors=modeled,
        interaction_factors=("B", "A"),
    )
    assert isinstance(result, StudyEffects)
    omitted = {tuple(term.factors): term for term in result.omitted_interactions}
    assert set(omitted) == {("A", "C"), ("A", "D"), ("B", "C"), ("B", "D"), ("C", "D")}
    [projection] = omitted["C", "D"].projections
    assert projection.exactly_confounded
    [shift] = projection.shifts
    assert (shift.factor, shift.second_factor, shift.level, shift.second_level) == (
        "A",
        "B",
        "-",
        "-",
    )
    assert shift.coefficient == pytest.approx(1)
    assert shift.correlation == pytest.approx(1)


@pytest.mark.reference
@pytest.mark.parametrize("numeric", [(), ("A", "B", "C")])
def test_omitted_main_effect_cannot_be_attributed_to_a_selected_interaction(numeric):
    units = [
        StudyUnit(str(i), None, {"A": str(a), "B": str(b), "C": str(a * b)}, [a * b], True)
        for i, (a, b) in enumerate(list(product((-1, 1), repeat=2)) * 2)
    ]
    result = fit_study_effects(
        units,
        ("A", "B", "C"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="two_factor_interactions",
        model_factors=("A", "B"),
        declared_numeric=numeric,
    )
    assert isinstance(result, Refusal)
    assert (result.reason, result.factors) == ("omitted_factor_confounded", ("C",))


@pytest.mark.reference
def test_missing_response_can_confound_a_fitted_factor_with_two_omitted_factors():
    names = ("A", "B", "C")
    units = [
        StudyUnit(str(i), None, dict(zip(names, row, strict=True)), [value], True)
        for i, (row, value) in enumerate((("000", 0), ("101", 1), ("110", 1), ("100", None)))
    ]
    result = fit_study_effects(
        units, names, Scale.RAW, test_level=0.05, power=0.8, model_factors=("A",)
    )
    assert isinstance(result, Refusal)
    assert (result.reason, result.factors) == ("omitted_factor_confounded", ("B", "C"))


def test_aliases_among_omitted_factors_blocks_and_constants_allow_estimation():
    units = [
        StudyUnit(
            str(i),
            block,
            {"A": a, "B": b, "C": b, "D": block, "E": "1"},
            [int(a) + int(b)],
            True,
        )
        for i, (block, a, b) in enumerate(product(("0", "1"), repeat=3))
    ]
    result = fit_study_effects(
        units,
        ("A", "B", "C", "D", "E"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model_factors=("A",),
    )
    assert isinstance(result, StudyEffects)
    assert next(e.estimate for e in result.effects if e.factor == "A") == pytest.approx(1)


def test_split_plot_subset_requires_all_factors_even_with_complete_strata():
    units = [
        StudyUnit(
            str(i),
            None,
            {"A": str(i // 4), "B": str(i % 2)},
            [i],
            True,
            whole_plot_label=str(i // 2),
        )
        for i in range(8)
    ]
    result = fit_study_effects(
        units,
        ("A", "B"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model_factors=("A",),
        factor_strata={"A": "whole_plot", "B": "sub_plot"},
    )
    assert isinstance(result, Refusal)
    assert result.reason == "split_plot_requires_all_factors"


@pytest.mark.reference
@pytest.mark.parametrize("plackett", [False, True])
def test_suggest_main_effects_when_excluded_factors_explain_the_interaction(plackett):
    points = (
        plackett_burman(12)
        if plackett
        else [(a, b, c, a * b, a * c, b * c, a * b * c) for a, b, c in product((-1, 1), repeat=3)]
    )
    names = tuple("ABCDEFGHIJK"[: len(points[0])])
    units = [
        StudyUnit(str(i), None, dict(zip(names, map(str, row), strict=True)), [i], True)
        for i, row in enumerate(points)
    ]

    def fit(model=None):
        return fit_study_effects(
            units,
            names,
            Scale.RAW,
            test_level=0.05,
            power=0.8,
            model=model,
            model_factors=("A", "B"),
        )

    result = fit()
    assert isinstance(result, StudyEffects)
    assert result.model == "main_effects"
    explicit = fit("two_factor_interactions")
    assert isinstance(explicit, Refusal)
    assert explicit.reason == "omitted_factor_confounded"
    assert explicit.factors == (tuple("CDEFGHIJK") if plackett else ("D",))


@pytest.mark.reference
@pytest.mark.parametrize("numeric", [(), ("A", "B", "C")])
def test_missing_response_exposes_partial_alias_of_excluded_main_effect(numeric):
    names = ("A", "B", "C")
    units = [
        StudyUnit(
            str(i),
            None,
            dict(zip(names, map(str, row), strict=True)),
            [10 * row[2] if i < 15 else None],
            True,
        )
        for i, row in enumerate(list(product((-1, 1), repeat=3)) * 2)
    ]
    result = fit_study_effects(
        units,
        names,
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="main_effects",
        model_factors=("A", "B"),
        declared_numeric=numeric,
    )
    assert isinstance(result, StudyEffects)
    [excluded] = result.omitted_main_effects
    assert excluded.factors == ["C"]
    assert excluded.planned is not None
    assert excluded.planned.projections[0].shifts == []
    [projection] = excluded.projections
    assert not projection.exactly_confounded
    shifts = {shift.factor: shift for shift in projection.shifts}
    for name in ("A", "B"):
        assert shifts[name].coefficient == pytest.approx(-0.0769230769230769)
        assert shifts[name].correlation == pytest.approx(-0.0714285714285714)


@pytest.mark.parametrize(
    ("corners", "expected"),
    [([], set()), (list(product(("20", "40"), ("1", "3"))), {"Dose", "Feed"})],
    ids=["center-only", "complete"],
)
def test_coding_defaults_accept_a_center_point_before_any_corner(corners, expected):
    names = ("Dose", "Feed")
    units = [
        StudyUnit(
            str(index),
            None,
            dict(zip(names, levels, strict=True)),
            [None],
            True,
            center=index == 0,
        )
        for index, levels in enumerate([("30", "2"), *corners])
    ]
    shape, numeric = effects_coding_defaults(units, names, names, None)
    assert not shape.response_surface
    assert not shape.definitive_screening
    assert numeric == expected


def _surface(prepared_studies, inputs, omitted, *, archived=False):
    """Return a design whose omitted unit has an archived run, or no run."""
    names = [item["name"] for item in inputs["factors"]]
    factors = [ActiveFactor(uuid4(), name, 1, "numeric") for name in names]
    response = prepared_studies.response()
    planned, runs = [], []
    for index, row in enumerate(inputs["units"]):
        center = row["levels"] == ["1.95", "0.35", "3.75"][: len(names)]
        levels = dict(zip(names, row["levels"], strict=True))
        planned.append(StudyUnit(str(index), None, levels, (), True, center=center))
        runs.append(
            prepared_studies.run(
                {response.id: row["response"]},
                {factor.id: levels[factor.name] for factor in factors},
                block_label=None,
                design_role="center_point" if center else "factorial",
                archived=archived and index == omitted,
            )
        )
    unexecuted = () if archived else (runs.pop(omitted).unit,)
    study = prepared_studies.study([response], runs)
    read, _, _ = study_effects(
        study,
        factors,
        prepared_studies.raw(study),
        EFFECTS_PLAN,
        planned_units=planned,
        unexecuted_units=unexecuted,
    )
    suggestion, numeric = effects_suggestions(
        runs, factors, {}, None, {}, planned_units=planned, model_factor_ids=()
    )
    assert suggestion is not None
    assert (suggestion.model, suggestion.reason) == ("full_quadratic", "supports_full_quadratic")
    assert numeric == set(names)
    (result,) = read.responses
    return result


def test_an_archived_box_behnken_edge_keeps_the_quadratic(prepared_studies):
    result = _surface(prepared_studies, _fixture("F")["inputs"], 0, archived=True)
    assert isinstance(result.fit, EffectsFit)
    assert (result.fit.model, result.fit.residual_df) == ("full_quadratic", 4)
    assert result.exclusions == {"archived": 1}


def test_an_unexecuted_axial_unit_refuses_while_no_other_unit_covers_its_setting(prepared_studies):
    inputs = _fixture("E")["inputs"]
    refused = _surface(prepared_studies, inputs, 4)
    assert refused.refusal is not None
    assert (refused.refusal.reason, refused.refusal.factors) == ("empty_cell", ["A"])
    assert refused.exclusions == {"unexecuted": 1}

    repeated = {**inputs, "units": [*inputs["units"], inputs["units"][4]]}
    result = _surface(prepared_studies, repeated, 4)
    assert isinstance(result.fit, EffectsFit)
    assert (result.fit.model, result.fit.residual_df) == ("full_quadratic", 7)
    assert float(result.fit.factor_coding["A"].half_range) == pytest.approx(1.30)
    assert len(result.fit.design_points) == 14
