"""The admitted design fixes the model before missing values are left out."""

from dataclasses import replace
from itertools import product
from uuid import uuid4

import pytest

from app.schemas.study_effects import EffectsFit
from app.schemas.study_effects_screening import EffectsScreeningFit
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.matrix import Refusal, RefusalReason
from app.services.effects.fit.model import (
    fit_study_effects,
)
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from scripts.effects_reference.designs import plackett_burman
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies
from tests.test_study_effects import _refusal, _two_by_two, _unit
from tests.test_study_effects_units import A, B


@pytest.fixture
def lenth_example_iv():
    # Lenth (1989), Example IV, Tables 2–3. StAT completes the five-factor
    # fraction whose main and two-factor terms span the published contrasts.
    # https://stat.cmu.edu/technometrics/80-89/VOL-31-04/v3104469.pdf
    factors = ("S", "t", "A", "T", "StAT")
    yields = [
        0.08,
        0.04,
        0.53,
        0.43,
        0.31,
        0.09,
        0.12,
        0.36,
        0.79,
        0.68,
        0.73,
        0.08,
        0.77,
        0.38,
        0.49,
        0.23,
    ]
    units = []
    for index, value in enumerate(yields):
        levels = [str(1 + ((index >> bit) & 1)) for bit in range(4)]
        levels.append(str(2 - index.bit_count() % 2))
        units.append(_unit(str(index), dict(zip(factors, levels, strict=True)), value))
    return units, factors


def test_lenth_example_iv_matches_the_published_contrasts_and_margins(lenth_example_iv):
    units, factors = lenth_example_iv
    fit = fit_study_effects(
        units,
        factors,
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="two_factor_interactions",
        declared_numeric=("S", "A"),
    )

    assert isinstance(fit, EffectsScreeningFit)
    assert {item.term: item.effect for item in fit.effects} == pytest.approx(
        {
            "S": -0.191,
            "t": -0.021,
            "A": -0.076,
            "T": 0.274,
            "StAT": 0.019,
            "S × t": -0.001,
            "S × A": 0.034,
            "S × T": -0.161,
            "S × StAT": 0.124,
            "t × A": -0.066,
            "t × T": -0.251,
            "t × StAT": -0.006,
            "A × T": -0.026,
            "A × StAT": -0.101,
            "T × StAT": 0.149,
        },
        abs=0.0005,
    )
    assert round(fit.pse, 3) == 0.114
    assert round(fit.me, 2) == 0.29
    assert round(fit.sme, 2) == 0.60


@pytest.mark.parametrize(
    ("extra_unit", "expected"),
    [
        (False, Refusal(RefusalReason.INTERACTION_NOT_ESTIMABLE, factors=("T", "StAT"))),
        (True, Refusal(RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM)),
    ],
    ids=["planned_saturated", "planned_residual_df"],
)
def test_losing_a_run_preserves_the_original_interaction_refusal(
    lenth_example_iv, extra_unit, expected
):
    units, factors = lenth_example_iv
    units[3] = replace(units[3], responses=(None,))
    if extra_unit:
        units.append(replace(units[0], unit_id="duplicate"))

    refusal = fit_study_effects(
        units,
        factors,
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="two_factor_interactions",
        declared_numeric=("S", "A"),
    )

    assert refusal == expected


@pytest.mark.parametrize("effect_count", [3, 6, 7], ids=["too_few", "blocked", "nonorthogonal"])
def test_ineligible_saturated_models_keep_the_refusal(effect_count):
    factors = tuple("ABCDEFG"[:effect_count])
    units = [
        _unit(
            str(index),
            {name: str((index & column).bit_count() % 2) for column, name in enumerate(factors, 1)},
            float(index),
            block=str(index.bit_count() % 2) if effect_count == 6 else None,
        )
        for index in range(4 if effect_count == 3 else 8)
    ]
    if effect_count == 7:
        units[7] = replace(units[7], responses=(None,))
        units.append(_unit("replacement", {**units[0].levels, "A": "1"}, 0.0))

    refusal = fit_study_effects(
        units, factors, Scale.RAW, test_level=0.05, power=0.8, model="main_effects"
    )

    assert refusal == Refusal(RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM)


@pytest.mark.parametrize(
    ("units", "expected"),
    [
        pytest.param(
            _two_by_two(lambda a, b, i: None if (a, b) == ("a2", "b2") else 1.0 + i),
            (RefusalReason.EMPTY_CELL, ("A", "B"), ("a2", "b2")),
            id="empty pair",
        ),
        pytest.param(
            [
                *_two_by_two(lambda a, b, i: 1.0, replicates=1),
                _unit("missing", {"A": "a1", "B": "b1"}, None),
            ],
            (RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM, (), ()),
            id="lost residual degrees of freedom",
        ),
        pytest.param(
            [
                *_two_by_two(
                    lambda a, b, i: 3.0 + i, block=lambda a, b: "1" if a[-1] == b[-1] else "2"
                ),
                _unit("missing", {"A": "a1", "B": "b1"}, None, block="2"),
            ],
            (RefusalReason.RANK_DEFICIENT, ("A", "B"), ()),
            id="lost rank",
        ),
    ],
)
def test_missing_values_can_refuse_the_full_model(units, expected):
    refusal = _refusal(units)

    assert (refusal.reason, refusal.factors, refusal.levels) == expected


def test_responses_with_different_missing_values_use_the_same_model(prepared_studies):
    titer, acetate = prepared_studies.response("Titer"), prepared_studies.response("Acetate")
    corners = [("1", "1"), ("1", "2"), ("2", "1"), ("2", "2")]
    runs = [
        prepared_studies.run(
            {titer.id: index + 1.0, acetate.id: None if index == 0 else index / 10},
            {A.id: a, B.id: b},
        )
        for index, (a, b) in enumerate(corners * 2)
    ]
    study = prepared_studies.study([titer, acetate], runs)

    read, _, _ = study_effects(study, (A, B), prepared_studies.raw(study), EFFECTS_PLAN)

    complete, incomplete = read.responses
    assert isinstance(complete.fit, EffectsFit) and isinstance(incomplete.fit, EffectsFit)
    for fit, df in ((complete.fit, 4), (incomplete.fit, 3)):
        assert fit.screening is False
        assert fit.model == "two_factor_interactions"
        assert fit.omitted_interactions == []
        assert fit.residual_df == df
        assert [term.factors for term in fit.terms] == [["A"], ["B"], ["A", "B"]]
    assert [unit.run_ids for unit in incomplete.fit.left_out] == [[runs[0].id]]

    plan = replace(EFFECTS_PLAN, model="main_effects")
    main, _, _ = study_effects(study, (A, B), prepared_studies.raw(study), plan)

    for result, df, correlations in zip(main.responses, (5, 4), ([], [1 / 6, 1 / 6]), strict=True):
        assert isinstance(result.fit, EffectsFit) and result.fit.model == "main_effects"
        assert result.fit.residual_df == df
        assert [term.factors for term in result.fit.terms] == [["A"], ["B"]]
        (omitted,) = result.fit.omitted_interactions
        assert omitted.factors == ["A", "B"]
        assert [alias.correlation for alias in omitted.aliases] == pytest.approx(correlations)


def test_one_lost_factorial_run_changes_only_its_responses_aliases(prepared_studies):
    titer, acetate = prepared_studies.response("Titer"), prepared_studies.response("Acetate")
    c = ActiveFactor(uuid4(), "C", 1)
    runs = [
        prepared_studies.run(
            {titer.id: index + 1.0, acetate.id: index + 1.0 if index else None},
            {A.id: a, B.id: b, c.id: level},
        )
        for index, (a, b, level) in enumerate(product(("1", "2"), repeat=3))
    ]
    study = prepared_studies.study([titer, acetate], runs)
    plan = replace(EFFECTS_PLAN, model="main_effects")

    read, _, _ = study_effects(study, (A, B, c), prepared_studies.raw(study), plan)
    complete, incomplete = read.responses

    assert isinstance(complete.fit, EffectsFit) and isinstance(incomplete.fit, EffectsFit)
    assert len(complete.fit.units) == 8
    assert [unit.run_ids for unit in incomplete.fit.left_out] == [[runs[0].id]]
    assert [(term.factors, term.aliases) for term in complete.fit.omitted_interactions] == [
        (["A", "B"], []),
        (["A", "C"], []),
        (["B", "C"], []),
    ]
    assert [term.factors for term in incomplete.fit.omitted_interactions] == [
        ["A", "B"],
        ["A", "C"],
        ["B", "C"],
    ]
    for term in incomplete.fit.omitted_interactions:
        assert term.planned is not None and term.planned.aliases == []
        assert [(alias.with_factors, alias.kind) for alias in term.aliases] == [
            (["A"], "partial"),
            (["B"], "partial"),
            (["C"], "partial"),
        ]
        assert [alias.correlation for alias in term.aliases] == pytest.approx([1 / 6] * 3)
    assert complete.fit.screening is False
    assert incomplete.fit.screening is True


@pytest.mark.reference
def test_plackett_burman_projection_detects_confounding_despite_zero_pairwise_r(prepared_studies):
    factors = tuple(ActiveFactor(uuid4(), f"X{i}", 1, "numeric") for i in range(1, 9))
    titer, acetate = prepared_studies.response("Titer"), prepared_studies.response("Acetate")
    runs = [
        prepared_studies.run(
            {titer.id: float(i), acetate.id: None if i in (4, 11) else float(i)},
            {factor.id: str(level) for factor, level in zip(factors, row, strict=True)},
        )
        for i, row in enumerate(plackett_burman(12)[:, :8], start=1)
    ]
    study = prepared_studies.study([titer, acetate], runs)
    plan = replace(EFFECTS_PLAN, model="main_effects")
    read, _, _ = study_effects(study, factors, prepared_studies.raw(study), plan)
    complete, incomplete = (response.fit for response in read.responses)

    assert isinstance(complete, EffectsFit) and isinstance(incomplete, EffectsFit)
    assert len(complete.units) == 12 and len(incomplete.units) == 10
    assert (
        sum(
            p.exactly_confounded
            for term in incomplete.omitted_interactions
            for p in term.projections
        )
        == 14
    )
    term = next(t for t in incomplete.omitted_interactions if t.factors == ["X2", "X3"])
    assert term.planned is not None
    original = next(t for t in complete.omitted_interactions if t.factors == ["X2", "X3"])
    assert term.planned.aliases == original.aliases
    assert term.planned.projections == original.projections
    assert not term.planned.projections[0].exactly_confounded
    assert term.projections[0].exactly_confounded
    x3 = next(shift for shift in term.projections[0].shifts if shift.factor == "X3")
    assert x3.correlation == 0
    assert x3.coefficient == pytest.approx(-1 / 3)


@pytest.mark.reference
@pytest.mark.parametrize("numeric", [(), ("A", "B", "C")], ids=["categories", "numbers"])
def test_omitting_a_corner_confounds_a_centered_interaction_with_both_main_effects(numeric):
    units = [
        _unit(
            str(i),
            {"A": str(a), "B": str(b), "C": str(c)},
            None if a == b == 1 else a * b,
        )
        for i, (a, b, c) in enumerate(list(product((-1, 1), repeat=3)) * 2)
    ]
    fit = fit_study_effects(
        units,
        ("A", "B", "C"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="main_effects",
        declared_numeric=numeric,
    )

    assert isinstance(fit, StudyEffects)
    ab = fit.omitted_interactions[0]
    assert ab.planned is not None
    assert ab.planned.projections[0].shifts == []
    assert not ab.planned.projections[0].exactly_confounded
    (projection,) = ab.projections
    assert projection.exactly_confounded
    # On the three remaining A,B pairs, AB = −1 − A − B.
    assert {s.factor: s.coefficient for s in projection.shifts} == pytest.approx(
        {None: -1, "A": -1, "B": -1}
    )
    assert {e.factor: e.estimate for e in fit.effects} == pytest.approx({"A": -2, "B": -2, "C": 0})


@pytest.mark.reference
def test_multilevel_categorical_projection_uses_equal_weight_over_planned_levels():
    units = [
        _unit(f"{a}-{b}", {"A": a, "B": str(b)}, None if a == "c" and b == 1 else code * b)
        for a, code in (("a", -1), ("b", -1), ("c", 2))
        for b in (-1, 1)
    ]
    fit = fit_study_effects(
        units,
        ("A", "B"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="main_effects",
        declared_numeric=("B",),
    )

    assert isinstance(fit, StudyEffects)
    (ab,) = fit.omitted_interactions
    assert ab.planned is not None
    assert all(not p.shifts for p in ab.planned.projections)
    projection = next(p for p in ab.projections if p.levels == ["c", None])
    assert projection.exactly_confounded
    assert {(s.factor, s.level): s.coefficient for s in projection.shifts} == pytest.approx(
        {(None, None): -1, ("A", "b"): 0, ("A", "c"): -1, ("B", None): -1}
    )
    assert next(e.estimate for e in fit.effects if e.level == "c" and e.reference == "a") == (
        pytest.approx(-3)
    )


@pytest.mark.reference
def test_categorical_projection_separates_an_aliased_block_from_the_main_effects():
    units = _two_by_two(lambda a, b, i: float(i), block=lambda a, b: "2" if a[-1] == b[-1] else "1")
    fit = fit_study_effects(
        units, ("A", "B"), Scale.RAW, test_level=0.05, power=0.80, model="main_effects"
    )

    assert isinstance(fit, StudyEffects)
    (term,) = fit.omitted_interactions
    assert term.aliases == []
    (projection,) = term.projections
    assert projection.levels == ["a2", "b2"]
    assert projection.exactly_confounded
    assert {(s.factor, s.level): s.coefficient for s in projection.shifts} == pytest.approx(
        {(None, None): -1, (None, "2"): 2}
    )


@pytest.mark.reference
def test_saturated_screening_uses_signed_columns_for_planned_and_contributing_units():
    factors = tuple("ABCDEFG")
    units = [
        _unit(
            str(i),
            {name: str((i & j).bit_count() % 2) for j, name in enumerate(factors, 1)},
            float(i),
        )
        for i in range(8)
    ]
    units.append(_unit("missing", {name: "1" for name in factors}, None))
    fit = fit_study_effects(
        units, factors, Scale.RAW, test_level=0.05, power=0.8, model="main_effects"
    )

    assert isinstance(fit, EffectsScreeningFit)
    assert (fit.fitted_units, fit.planned_units) == (8, 9)
    term = fit.omitted_interactions[0]
    assert term.planned is not None and not term.planned.projections[0].exactly_confounded
    assert term.projections[0].exactly_confounded
    (shift,) = term.projections[0].shifts
    assert shift.factor == "C" and shift.coefficient == pytest.approx(-1)


def test_composite_aliases_keep_the_factorial_center_when_an_axial_unit_has_no_run(
    prepared_studies,
):
    factors = (
        replace(A, kind="numeric"),
        replace(B, kind="numeric"),
        ActiveFactor(uuid4(), "C", 1, "numeric"),
    )
    titer = prepared_studies.response("Titer")
    planned, runs = [], []
    axial = [(0,) * axis + (sign,) + (0,) * (2 - axis) for axis in range(3) for sign in (-2, 2)]
    for index, (a, b, c) in enumerate([*product((-1, 1), repeat=3), *axial, (0, 0, 0)]):
        levels = dict(zip((factor.name for factor in factors), map(str, (a, b, c)), strict=True))
        planned.append(StudyUnit(str(index), None, levels, (), True, center=(a, b, c) == (0, 0, 0)))
        if (a, b, c) != (2, 0, 0) and (a == 0 or b == c):
            runs.append(
                prepared_studies.run(
                    {titer.id: float(index)},
                    {factor.id: levels[factor.name] for factor in factors},
                    design_role="center_point" if (a, b, c) == (0, 0, 0) else "factorial",
                )
            )
    study = prepared_studies.study([titer], runs)
    plan = replace(EFFECTS_PLAN, model="main_effects")
    read, _, _ = study_effects(
        study, factors, prepared_studies.raw(study), plan, planned_units=planned
    )
    (response,) = read.responses

    assert isinstance(response.fit, EffectsFit) and response.fit.screening
    ab = next(term for term in response.fit.omitted_interactions if term.factors == ["A", "B"])
    assert [
        (alias.kind, alias.correlation) for alias in ab.aliases if alias.with_factors == ["A", "C"]
    ] == [("full", 1.0)]
