"""The admitted design fixes the model before missing values are left out."""

from dataclasses import replace
from itertools import product
from uuid import uuid4

import pytest

from app.services.study_effects import StudyUnit
from app.services.study_effects_matrix import RefusalReason
from app.services.study_effects_prepared_design import ActiveFactor
from app.services.study_effects_read import study_effects
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies
from tests.test_study_effects import _refusal, _two_by_two, _unit
from tests.test_study_effects_units import A, B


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

    read = study_effects(study, (A, B), prepared_studies.raw(study), EFFECTS_PLAN)

    complete, incomplete = read.responses
    assert complete.fit is not None and incomplete.fit is not None
    for fit, df in ((complete.fit, 4), (incomplete.fit, 3)):
        assert fit.screening is False
        assert fit.model == "two_factor_interactions"
        assert fit.omitted_interactions == []
        assert fit.residual_df == df
        assert [term.factors for term in fit.terms] == [["A"], ["B"], ["A", "B"]]
    assert [unit.run_ids for unit in incomplete.fit.left_out] == [[runs[0].id]]

    plan = replace(EFFECTS_PLAN, model="main_effects")
    main = study_effects(study, (A, B), prepared_studies.raw(study), plan)

    for result, df, correlations in zip(main.responses, (5, 4), ([], [1 / 6, 1 / 6]), strict=True):
        assert result.fit is not None and result.fit.model == "main_effects"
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

    complete, incomplete = study_effects(
        study, (A, B, c), prepared_studies.raw(study), plan
    ).responses

    assert complete.fit is not None and incomplete.fit is not None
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
        assert [(alias.with_factors, alias.kind) for alias in term.aliases] == [
            (["A"], "partial"),
            (["B"], "partial"),
            (["C"], "partial"),
        ]
        assert [alias.correlation for alias in term.aliases] == pytest.approx([1 / 6] * 3)
    assert complete.fit.screening is False
    assert incomplete.fit.screening is True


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
    (response,) = study_effects(
        study, factors, prepared_studies.raw(study), plan, planned_units=planned
    ).responses

    assert response.fit is not None and response.fit.screening
    ab = next(term for term in response.fit.omitted_interactions if term.factors == ["A", "B"])
    assert [
        (alias.kind, alias.correlation) for alias in ab.aliases if alias.with_factors == ["A", "C"]
    ] == [("full", 1.0)]
