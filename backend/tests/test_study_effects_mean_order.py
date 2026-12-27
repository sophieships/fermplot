"""Limits, ranks and new runs where the binary64 readings and their decimals differ in the mean."""

import math
import random
from decimal import Context, Decimal
from fractions import Fraction
from itertools import permutations, product
from uuid import uuid4

import numpy as np
import pytest

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.services.effects.fit.equipment import check_equipment_setting
from app.services.effects.fit.optimum import ResponseConstraint
from app.services.effects.fit.predictions import fitted_grid, limit_verdict
from app.services.effects.fit.result import Scale
from tests.test_study_effects import WIDE_LIMIT
from tests.test_study_effects_contact import _budget, _fit, _read, _steps

pytestmark = pytest.mark.reference

# The decimals move the second mean by one step and the first by more than one.
MIXED = {"0": (0.1, -0.08, 0.0017), "1": (0.1, -0.08, 0.0017000000000000001)}
CANCELING = {"0": (-1e16,), "1": (0,), "10": (9e16,)}
BELOW = math.nextafter(0.1, 0)
# These four binary64 readings add up to zero. Their decimals do not.
ZERO = (0.1, -0.3, BELOW, BELOW)


def _recorded(value):
    """Return the shortest decimal unless its last digit is finer than one binary64 step."""
    decimal = Decimal(str(value)).normalize()
    exponent = decimal.as_tuple().exponent
    assert isinstance(exponent, int)
    return Fraction(decimal if Decimal(1).scaleb(exponent) >= math.ulp(value) else value)


def _means(readings):
    """Average the binary64 readings and their recorded decimals."""
    represented = sum((Fraction(value) for value in readings), Fraction()) / len(readings)
    recorded = sum((_recorded(value) for value in readings), Fraction()) / len(readings)
    return represented, recorded


def _equipment(predictor, setting, block=None, **limit):
    constraint = AnalysisPlanResponseLimit(response_id=uuid4(), **limit)
    return check_equipment_setting(
        predictor,
        [ResponseConstraint(predictor, constraint)],
        setting,
        half_widths=dict.fromkeys(setting, "0"),
        execution_block=block,
    )["center"]["status"]


def _assert_contact(predictor, setting, means, block=None):
    """A limit on the represented mean fails. Adjacent limits retain their order."""
    value = float(means[0])
    prediction = predictor.predict(setting, block=block)
    assert prediction["estimate"] == value
    for name in ("confidence", "prediction", "one_sided"):
        assert prediction[name] == (value, value)
    below, above = math.nextafter(value, -math.inf), math.nextafter(value, math.inf)
    for side, clear, outside in (("upper", above, below), ("lower", below, above)):
        assert limit_verdict(prediction, **{side: value})["verdict"] == "fail"
        assert limit_verdict(prediction, **{side: clear})["verdict"] == "pass"
        assert limit_verdict(prediction, **{side: outside})["verdict"] == "fail"
        assert _equipment(predictor, setting, block, **{side: value}) == "violation"
        assert _equipment(predictor, setting, block, **{side: clear}) == "pass"


def _crossed(cells, other, **kwargs):
    """Fit A with a second variable, which is a block or factor B."""
    rows = [(levels, y) for levels, y in cells.items() for _ in "12"]
    if other == "block":
        blocks = [block for (_, block), _ in rows]
        fit = _fit([((a,), y) for (a, _), y in rows], blocks=blocks, numeric=("A",), **kwargs)
        return fit, lambda a, block: ({"A": a}, block)
    fit = _fit(rows, numeric=("A", "B"), model=other, **kwargs)
    return fit, lambda a, b: ({"A": a, "B": b}, None)


CROSSINGS = ["block", "main_effects", "two_factor_interactions"]


@pytest.mark.parametrize("solved", [True, False])
@pytest.mark.parametrize("omitted", [False, True])
@pytest.mark.parametrize("values", [MIXED, CANCELING])
def test_one_modeled_factor_has_one_mean_per_level(monkeypatch, values, omitted, solved):
    _budget(monkeypatch, solved)
    others = [("0",), ("1",)] if omitted else [()]
    rows = [((a, *b), y) for a, y in values.items() for b in others for _ in "12"]
    fit = _fit(rows, numeric=("A", "B") if omitted else ("A",), model_factors=("A",))
    assert fit.residual_sum_of_squares == 0
    other = {"B": "0"} if omitted else {}
    for margin in fit.margins:
        means = _means(values[margin.level])
        assert margin.estimate == float(means[0])
        _assert_contact(fit.predictor, {"A": margin.level, **other}, means)
    if not omitted:
        grid = fitted_grid(fit.predictor)
        assert grid is not None
        ends = [fit.margins[0].estimate, fit.margins[-1].estimate]
        assert [grid.estimates[0], grid.estimates[-1]] == ends


@pytest.mark.parametrize("solved", [True, False])
@pytest.mark.parametrize("other", CROSSINGS)
def test_a_variable_without_influence_does_not_change_a_decision(monkeypatch, other, solved):
    _budget(monkeypatch, solved)
    fit, setting = _crossed({(a, b): MIXED[a] for b in "12" for a in "01"}, other)
    assert fit.residual_sum_of_squares == 0
    margins = {margin.level: margin.estimate for margin in fit.margins if margin.factor == "A"}
    for a, b in product("01", "12"):
        levels, block = setting(a, b)
        assert margins[a] == float(_means(MIXED[a])[0])
        _assert_contact(fit.predictor, levels, _means(MIXED[a]), block)


@pytest.mark.parametrize("other", CROSSINGS)
@pytest.mark.parametrize(
    "change",
    [
        lambda x, y, z: (x, y, math.nextafter(z, 1)),
        lambda x, y, z: (x, y + math.ulp(x), z - math.ulp(x)),
        lambda x, y, z: (0.12, -0.1, z),
    ],
    ids=["less than one step", "same represented mean", "same recorded mean"],
)
def test_a_larger_mean_does_not_pass_a_limit_that_a_smaller_one_fails(change, other):
    cells = {(a, "1"): MIXED[a] for a in "01"} | {(a, "2"): change(*MIXED[a]) for a in "01"}
    fit, setting = _crossed(cells, other)
    assert fit.residual_sum_of_squares == 0
    means = {key: _means(readings) for key, readings in cells.items()}
    predictions = {}
    for key in cells:
        levels, block = setting(*key)
        predictions[key] = fit.predictor.predict(levels, block=block)
        _assert_contact(fit.predictor, levels, means[key], block)
    limits = {float(mean) for pair in means.values() for mean in pair}
    for low, high in permutations(cells, 2):
        if means[low][0] <= means[high][0] and means[low][1] <= means[high][1]:
            assert predictions[low]["estimate"] <= predictions[high]["estimate"]
            for limit in limits:
                if limit_verdict(predictions[high], upper=limit)["verdict"] == "pass":
                    assert limit_verdict(predictions[low], upper=limit)["verdict"] == "pass"
                if limit_verdict(predictions[low], lower=limit)["verdict"] == "pass":
                    assert limit_verdict(predictions[high], lower=limit)["verdict"] == "pass"


@pytest.mark.parametrize("scale", list(Scale))
@pytest.mark.parametrize("model", CROSSINGS[1:])
def test_no_pair_of_settings_or_margins_reverses_an_order(model, scale):
    """Readings a few steps apart separate the two kinds of mean on both axes."""
    rng = random.Random(7)
    last = 0.03 if scale is Scale.LOG else -0.08
    additive = model == "main_effects"
    apart = 0
    for _ in range(25):
        rows = {
            a: tuple(value + rng.randint(-3, 3) * math.ulp(value) for value in (0.1, last, 0.0017))
            for a in (("0", "3") if additive else product(("0", "3"), repeat=2))
        }
        cells = {(a, b): rows[a if additive else (a, b)] for a, b in product(("0", "3"), repeat=2)}
        if additive:
            del cells["0", "3"]
        fit, _ = _crossed(cells, model, scale=scale)
        assert fit.residual_sum_of_squares == 0
        predictor = fit.predictor
        exact, design = predictor.exact, predictor.design
        means = []
        # The codes -1/3 and 0.2 were not tested.
        for a, b in product((-1.0, -1 / 3, 0.2, 1.0), repeat=2):
            prediction = predictor.predict({"A": a, "B": b})
            low, high = prediction["one_sided"]
            assert prediction["estimate"] == low == high
            means.append((exact.marginal(design, {0: a, 1: b}), (low, high)))
            apart += means[-1][0][0] != means[-1][0][1]
        for (one, first), (two, second) in permutations(means, 2):
            if one[0] <= two[0]:
                assert first[0] <= second[0] and first[1] <= second[1]
        for factor in "AB":
            margins = {m.level: m.estimate for m in fit.margins if m.factor == factor}
            for effect in fit.effects:
                if effect.factor == factor and effect.estimate > 0 and scale is Scale.RAW:
                    assert margins[effect.level] >= margins[effect.reference]
    assert apart


@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("incomplete", [False, True])
def test_an_exact_zero_passes_no_limit_of_zero(sign, incomplete):
    cells = {("-1", "0"): ZERO[:2], ("1", "0"): ZERO[2:]} | (
        {("-1", "1"): (1, 1)} if incomplete else {}
    )
    rows = [
        (levels if incomplete else levels[:1], [sign * value for value in y])
        for levels, y in cells.items()
        for _ in "12"
    ]
    fit = _fit(rows, numeric=("A", "B") if incomplete else ("A",))
    assert fit.residual_sum_of_squares == 0
    setting = {"A": "0", **({"B": "0"} if incomplete else {})}
    coded = {"A": 0.0, **({"B": "0"} if incomplete else {})}
    prediction = fit.predictor.predict(coded)
    means = tuple(sign * mean for mean in _means(ZERO))
    assert prediction["estimate"] == means[0] == 0 != means[1]
    assert prediction["one_sided"] == (0, 0)
    for side in ("upper", "lower"):
        assert limit_verdict(prediction, **{side: 0.0})["verdict"] != "pass"
        assert _equipment(fit.predictor, setting, **{side: 0.0}) == "violation"


def test_the_best_level_has_the_largest_displayed_mean():
    once = (0.007233333333333334,)
    cells = {
        ("0", "0"): once,
        ("0", "1"): once,
        ("1", "0"): MIXED["1"],
        ("1", "1"): MIXED["1"],
        ("2", "0"): MIXED["0"],
        ("2", "1"): (0,),
    }
    fit = _fit(
        [(levels, y) for levels, y in cells.items() for _ in "12"],
        model="two_factor_interactions",
        objective=ResponseObjective.MAXIMIZE,
        response_limit=WIDE_LIMIT,
    )
    margins = {margin.level: margin.estimate for margin in fit.margins if margin.factor == "A"}
    assert margins["1"] == math.nextafter(margins["0"], 1)
    assert fit.best_levels["A"] == "1"
    changes = {(e.level, e.reference): e.estimate for e in fit.effects if e.factor == "A"}
    change = _means(MIXED["1"])[0] - Fraction(once[0])
    assert changes["1", "0"] == float(change) > 0


def test_levels_with_the_same_decimal_mean_tie():
    """The tie sets the change. Each level still displays its represented mean."""
    fit = _fit(
        [((a,), y) for a, y in (("a", (0.15,)), ("b", (0.1, 0.2))) for _ in "12"],
        objective=ResponseObjective.MAXIMIZE,
    )
    assert [margin.estimate for margin in fit.margins] == [0.15, 0.15000000000000002]
    assert [(effect.estimate, effect.resolved) for effect in fit.effects] == [(0, False)]
    assert fit.best_levels == {"A": "a"}


@pytest.mark.parametrize("blocks", [("1",), ("9",)], ids=["fitted block", "unknown block"])
def test_unrelated_training_readings_do_not_change_the_mean_of_new_runs(blocks):
    for other in ((1, 1), (1, 2), (ZERO, ZERO)):
        readings = [("a", y) for y in other] + [("b", 0)] * 2
        (group,) = _read(readings, [ZERO], blocks=blocks)[0].confirmations
        assert group.mean == 0
        assert group.inside is (True if blocks == ("1",) else None)


@pytest.mark.parametrize(
    "fitted,new,mean,inside",
    [
        (0.15, (0.1, 0.2), 0.15000000000000002, False),
        ((0.1, 0.2), (0.2, 0.1), 0.15000000000000002, True),
        (49, (1e17 + 100, -1e17), 48, False),
        ((0.02, 0.1), (0.02000000000000001, 0.1), 0.06000000000000001, False),
    ],
)
def test_confirmation_uses_the_displayed_mean(fitted, new, mean, inside):
    readings = [("a", 5)] * 2 + [("b", fitted)] * 2
    (group,) = _read(readings, [new])[0].confirmations
    assert group.mean == mean
    assert group.inside is inside


def test_a_grouped_mean_cannot_span_an_unrelated_interval():
    readings = [("a", 55)] * 2 + [("b", 48.99), ("b", 49.01)]
    (group,) = _read(readings, [(1e17 + 100, -1e17)])[0].confirmations
    assert group.mean == 48 < group.prediction.interval[0]
    assert group.inside is False


@pytest.mark.parametrize("scale", list(Scale))
def test_an_untested_mean_uses_the_represented_readings(scale):
    """Extrapolation multiplies the difference between the two kinds of reading."""
    context = Context(prec=60)
    values = ("1e-323", "1e-300") if scale is Scale.LOG else ("0.7", "0.9")
    predictor = _fit(
        [((a,), [y]) for a, y in zip("01", values, strict=True) for _ in "12"],
        scale=scale,
        numeric=("A",),
    ).predictor
    distances = set()
    for code in (-1.0, -0.9, -0.5, 0.0, 0.7, 1.0) if scale is Scale.LOG else range(20, 60):
        weight = (Fraction(code) + 1) / 2

        def surface(low, high, weight=weight):
            if scale is Scale.RAW:
                return float(Fraction(low) + (Fraction(high) - Fraction(low)) * weight)
            share = Decimal(weight.numerator) / weight.denominator
            change = context.subtract(high.ln(context), low.ln(context))
            return float(context.exp(context.fma(change, share, low.ln(context))))

        represented = surface(*(Decimal(float(value)) for value in values))
        recorded = surface(*map(Decimal, values))
        prediction = predictor.predict({"A": float(code)})
        assert prediction["estimate"] == represented
        assert prediction["one_sided"] == (represented, represented)
        distances.add(_steps(represented, recorded))
    assert max(distances) > 1


def test_an_enclosure_contains_the_reported_mean_between_tested_settings():
    values = {"-1": (0.1, -0.3), "0": (BELOW, BELOW), "1": (0.3, -0.2, -0.1)}
    predictor = _fit(
        [((a,), y) for a, y in values.items() for _ in "12"],
        numeric=("A",),
        model="full_quadratic",
    ).predictor
    design, exact = predictor.design, predictor.exact
    codes = np.linspace(-1, 1, 41).tolist()
    for low, high in ((-1.0, 1.0), (-0.5, 0.25), (0.9, 1.0), (1.0, 1.0)):
        squares = low * low, high * high
        floor = 0.0 if low <= 0 <= high else min(squares)
        bounds = np.array([(1, 1), (low, high), (floor, max(squares))], dtype=float)
        first, last = exact.enclosure(bounds)
        for code in [low, high, *(code for code in codes if low <= code <= high)]:
            means = exact.marginal(design, {0: code})
            assert first <= exact.rounded(means[0]) <= last


def test_canceling_settings_and_margins_keep_their_represented_means():
    """The decimals of level 0 cancel to zero, far from the binary64 sums."""
    cells = {
        ("0", "1"): (0.3, -0.2, -0.1),
        ("0", "2"): (0.6, -0.4, -0.2),
        ("1", "1"): (1, 1, 1),
        ("1", "2"): (2, 2, 2),
    }
    fit, setting = _crossed(cells, "two_factor_interactions")
    means = {key: _means(readings) for key, readings in cells.items()}
    assert means["0", "1"][1] == means["0", "2"][1] == 0
    for key, pair in means.items():
        _assert_contact(fit.predictor, setting(*key)[0], pair)
    margin = next(m.estimate for m in fit.margins if (m.factor, m.level) == ("A", "0"))
    assert margin == float((means["0", "1"][0] + means["0", "2"][0]) / 2) != 0


def test_a_real_block_effect_keeps_its_own_values():
    shifted = {a: (0.1 + 4 * math.ulp(0.1), *y[1:]) for a, y in MIXED.items()}
    fit, setting = _crossed(
        {(a, b): cells[a] for b, cells in (("1", MIXED), ("2", shifted)) for a in "01"}, "block"
    )
    assert fit.residual_sum_of_squares == 0
    for a in "01":
        first, second = (fit.predictor.predict({"A": a}, block=block) for block in "12")
        assert second["one_sided"][0] > first["one_sided"][1]
        assert limit_verdict(first, upper=second["estimate"])["verdict"] == "pass"
        assert limit_verdict(second, lower=first["estimate"])["verdict"] == "pass"


@pytest.mark.parametrize("solved", [True, False])
def test_an_omitted_factor_keeps_the_block_average_equal_to_the_margin(monkeypatch, solved):
    _budget(monkeypatch, solved)
    cells = list(product((2.0**52, -(2.0**52), 1.3), "01", "01", (0, 0.7)))
    rows = [((a, b), [block + int(a) + change]) for block, a, b, change in cells]
    fit = _fit(rows, blocks=[str(cell[0]) for cell in cells], model_factors=("A",))
    assert fit.residual_sd > 0
    assert [margin.estimate for margin in fit.margins if margin.factor == "A"] == [0.8, 1.8]
    predictor = fit.predictor
    assert [predictor.predict({"A": a, "B": "0"})["estimate"] for a in "01"] == [0.8, 1.8]


@pytest.mark.parametrize(
    "first,expected",
    [
        (0, ("could_be_best", "could_be_best")),
        (30, ("best", "not_best")),
        (-30, ("not_best", "could_be_best")),
    ],
)
def test_coincident_rows_cannot_separate_equal_predictions(first, expected):
    rows = [
        ((a,), [(first if a == "0" else 0) + noise])
        for a in ("0", "2.99999999999999999", "3")
        for noise in (-1, 1)
    ]
    fit = _fit(rows, numeric=("A",), objective=ResponseObjective.MAXIMIZE)
    calls = {effect.level: effect.best_call for effect in fit.effects}
    assert calls["0"] == expected[0]
    assert calls["3"] == calls["2.99999999999999999"] == expected[1]


def test_a_second_logarithm_cannot_erase_a_representable_prediction():
    rows = [
        ((a,), [value])
        for a, value in (("-1", 2.1e-322), ("0", 2.1e-322), ("1", 6.356196148154219e-307))
        for _ in "12"
    ]
    fit = _fit(rows, numeric=("A",), model="full_quadratic", scale=Scale.LOG)
    assert fit.predictor.predict({"A": -0.5})["estimate"] == 5e-324
    grid = fitted_grid(fit.predictor)
    assert grid is not None and grid.estimates[6] == 5e-324
