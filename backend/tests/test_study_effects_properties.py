"""Generated checks against exact projections and changes of units in Effects."""

import math
import os
from statistics import correlation

import numpy as np
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from app.core.response_objective import ResponseObjective
from app.services.effects.fit import EffectsOLS, Scale, StudyEffects, StudyUnit, fit_study_effects
from app.services.effects.fit.optimum import search_optima
from app.services.effects.fit.predictions import limit_verdict
from scripts.effects_reference.designs import box_behnken, plackett_burman
from tests.high_precision_ols import fit_high_precision_ols

pytestmark = pytest.mark.reference

_EXTENDED = os.environ.get("FERMPLOT_PROPERTY_MAX_EXAMPLES")
_generated = settings(
    max_examples=int(_EXTENDED or "25"), deadline=None, derandomize=_EXTENDED is None
)
_FACTORS = ("A", "B", "C")
_POINTS = box_behnken().tolist()


@given(
    responses=st.lists(st.integers(-30, 30), min_size=9, max_size=9),
    exponent=st.integers(-8, 8),
    offset=st.integers(-10, 10),
    order=st.permutations(range(9)),
)
@example(responses=[16, 9, 4, 1, 0, 1, 4, 9, 16], exponent=8, offset=1, order=list(range(9)))
@_generated
def test_rescaled_polynomial_matches_exact_projection(responses, exponent, offset, order):
    x = np.array([[1, a, a**2] for a in range(-4, 5)])
    reference = fit_high_precision_ols(x.tolist(), responses)
    reduced = fit_high_precision_ols(x[:, :2].tolist(), responses)

    scales = np.array([1, 2.0**exponent, 2.0**-exponent])
    y = 2 * np.array(responses, float) + offset
    fit = EffectsOLS((x * scales)[order], y[order], log_scale=False, test_level=0.05)

    assert fit.df == reference.df
    expected = [2 * float(value) for value in reference.beta]
    expected[0] += offset
    np.testing.assert_allclose(fit.beta * scales, expected, rtol=1e-11, atol=1e-12)
    assert fit.leverage == pytest.approx([float(reference.leverage[i]) for i in order], abs=1e-12)
    assert fit.residuals == pytest.approx(
        [2 * float(reference.residuals[i]) for i in order], abs=1e-12
    )
    assert fit.rss == pytest.approx(4 * float(reference.rss), rel=1e-10, abs=1e-12)
    assert fit.sd == pytest.approx(2 * reference.sd, rel=1e-10, abs=1e-12)
    ss, _, _ = fit.nested_test([0, 1], [2])
    assert ss == pytest.approx(4 * float(reduced.rss - reference.rss), rel=1e-10, abs=1e-12)


def _surface(values, scale, *, factors=_FACTORS, steps=(1, 1, 1), centers=(0, 0, 0), ids=range(15)):
    units = []
    for point, value, index in zip(_POINTS, values, ids, strict=True):
        levels = {
            name: str(center + step * x)
            for name, center, step, x in zip(_FACTORS, centers, steps, point, strict=True)
        }
        units.append(StudyUnit(f"u{index:02d}", None, levels, [value], True, center=not any(point)))
    result = fit_study_effects(
        units,
        factors,
        scale,
        test_level=0.05,
        power=0.8,
        model="full_quadratic",
        declared_numeric=factors,
    )
    assert isinstance(result, StudyEffects), result
    return result


@given(
    factors=st.permutations(_FACTORS),
    ids=st.permutations(range(15)),
    steps=st.tuples(*[st.decimals("0.1", "50", places=9)] * 3),
    centers=st.tuples(*[st.decimals("-100", "100", places=9)] * 3),
    target=st.tuples(*[st.integers(-8, 8).map(lambda k: k / 16)] * 3),
    objective=st.sampled_from([ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE]),
)
@_generated
def test_factor_units_and_order_preserve_term_tests_and_interior_stationary_optimum(
    factors, ids, steps, centers, target, objective
):
    sign = -1 if objective == ResponseObjective.MAXIMIZE else 1

    def response(point):
        a, b, c = (x - t for x, t in zip(point, target, strict=True))
        return 5 + sign * (a * a + (a + b) ** 2 + (b - c) ** 2 + c * c)

    values = [response(point) for point in _POINTS]
    values[-1] += 0.25
    values[-2] -= 0.25
    baseline = _surface(values, Scale.RAW)
    changed = _surface(values, Scale.RAW, factors=factors, ids=ids, centers=centers, steps=steps)
    assert changed.residual_sd == pytest.approx(baseline.residual_sd, abs=1e-12)
    terms = {tuple(sorted(term.factors)): term for term in changed.terms}
    for term in baseline.terms:
        other = terms[term.factors]
        assert other.sum_of_squares == pytest.approx(term.sum_of_squares, abs=1e-11)
        assert other.p_value == pytest.approx(term.p_value, abs=1e-11)

    predictor = changed.predictor
    assert predictor is not None
    optimum = search_optima(
        predictor.design,
        predictor.fit,
        predictor.settings,
        model=changed.model,
        objective=objective,
    )[()]
    assert optimum is not None
    assert optimum["prediction"]["estimate"] == pytest.approx(5, abs=1e-11)
    for name, center, step, t in zip(_FACTORS, centers, steps, target, strict=True):
        assert optimum["coded"][name] == pytest.approx(t, abs=1e-11)
        expected = float(center) + float(step) * t
        assert float(optimum["natural"][name]) == pytest.approx(expected, abs=1e-9)


def _quadratic_row(a, b, c):
    return [1, a, b, c, a * b, a * c, b * c, a * a, b * b, c * c]


@given(
    values=st.lists(st.integers(1, 50), min_size=12, max_size=12),
    scale=st.sampled_from([Scale.RAW, Scale.LOG]),
    multiple=st.integers(1, 64).map(lambda k: k / 8),
    shift=st.integers(-100, 100),
    point=st.tuples(*[st.integers(-8, 8).map(lambda k: k / 8)] * 3),
    runs=st.integers(1, 12),
)
@_generated
def test_predictions_transform_with_response_units(values, scale, multiple, shift, point, runs):
    values = [*values, 12, 14, 16]
    analysis = list(map(math.log, values)) if scale is Scale.LOG else values
    reference = fit_high_precision_ols([_quadratic_row(*p) for p in _POINTS], analysis)
    row = _quadratic_row(*point)
    leverage = reference.covariance(row, row)
    estimate = reference.estimate(row)
    if scale is Scale.LOG:
        shift = 0

    def transform(value):
        return multiple * value + shift

    result = _surface(list(map(transform, values)), scale)
    assert result.predictor is not None
    prediction = result.predictor.predict(dict(zip(_FACTORS, point, strict=True)), runs=runs)
    assert prediction["support"]["leverage"] == pytest.approx(leverage, abs=1e-12)

    def reported(value):
        return transform(math.exp(value) if scale is Scale.LOG else value)

    assert prediction["estimate"] == pytest.approx(reported(estimate), rel=1e-10, abs=1e-11)
    center = _quadratic_row(0, 0, 0)
    contrast = np.subtract(row, center)
    variance = (
        leverage + reference.covariance(center, center) - 2 * reference.covariance(row, center)
    )
    difference, se = result.predictor.fit.estimate(contrast)
    factor = 1 if scale is Scale.LOG else multiple
    assert difference == pytest.approx(factor * reference.estimate(contrast.tolist()), abs=1e-11)
    assert se == pytest.approx(factor * reference.sd * math.sqrt(variance), abs=1e-11)

    # R qt(c(0.975, 0.95), df=5). One-sided bounds always apply to one new run.
    for field, critical, variance in (
        ("confidence", 2.570581835636314, leverage),
        ("prediction", 2.570581835636314, leverage + 1 / runs),
        ("one_sided", 2.0150483733330224, leverage + 1),
    ):
        width = critical * reference.sd * math.sqrt(variance)
        expected = (reported(estimate - width), reported(estimate + width))
        assert prediction[field] == pytest.approx(expected, rel=1e-9, abs=1e-9), field


@given(
    scale=st.sampled_from([Scale.RAW, Scale.LOG]),
    noise=st.integers(1, 128).map(lambda k: k / 128),
)
@_generated
def test_strict_limits_at_adjacent_floats(scale, noise):
    transform = math.exp if scale is Scale.LOG else float
    result = _surface(list(map(transform, [0] * 12 + [-noise, 0, noise])), scale)
    assert result.predictor is not None
    prediction = result.predictor.predict(dict.fromkeys(_FACTORS, 0.0))
    low, high = prediction["prediction"]
    below, above = math.nextafter(low, -math.inf), math.nextafter(high, math.inf)
    assert limit_verdict(prediction, lower=below, upper=above)["verdict"] == "pass"
    assert limit_verdict(prediction, lower=low, upper=above)["verdict"] == "unknown"
    assert limit_verdict(prediction, lower=below, upper=high)["verdict"] == "unknown"
    low, high = prediction["one_sided"]
    assert limit_verdict(prediction, lower=low)["verdict"] == "unknown"
    assert limit_verdict(prediction, upper=high)["verdict"] == "unknown"
    assert limit_verdict(prediction, lower=math.nextafter(low, -math.inf))["verdict"] == "pass"
    assert limit_verdict(prediction, upper=math.nextafter(high, math.inf))["verdict"] == "pass"


@given(
    missing=st.sampled_from([(3, 10), (0, 5), (2, 8), (1, 9)]),
    order=st.permutations(range(8)),
    pair=st.sampled_from([(0, 1), (1, 2), (2, 3), (0, 4), (3, 7)]),
    delta=st.sampled_from([1.5, -2.0]),
)
@example(missing=(3, 10), order=list(range(8)), pair=(1, 2), delta=1.5)
@_generated
def test_lost_runs_change_the_projection_of_an_omitted_interaction(missing, order, pair, delta):
    points = plackett_burman(12)[:, :8]
    names = tuple(f"X{i + 1}" for i in range(8))
    keep = [i for i in range(12) if i not in missing]
    interaction = points[:, pair[0]] * points[:, pair[1]]
    x = [[1, *row] for row in points[keep].tolist()]
    projection = fit_high_precision_ols(x, interaction[keep].tolist())

    def fit(change):
        units = [
            StudyUnit(
                str(i),
                None,
                dict(zip(names, map(str, row), strict=True)),
                [None if i in missing else float(10 + i / 2 + change * interaction[i])],
                True,
            )
            for i, row in enumerate(points)
        ]
        result = fit_study_effects(
            units,
            [names[i] for i in order],
            Scale.RAW,
            test_level=0.05,
            power=0.8,
            model="main_effects",
            declared_numeric=names,
        )
        assert isinstance(result, StudyEffects), result
        return result

    before, after = fit(0), fit(delta)
    effects = {effect.factor: effect.estimate for effect in before.effects}
    shifts = {effect.factor: effect.estimate - effects[effect.factor] for effect in after.effects}
    assert shifts == pytest.approx(
        {
            name: 2 * delta * float(coefficient)
            for name, coefficient in zip(names, projection.beta[1:], strict=True)
        },
        abs=1e-11,
    )
    omitted = next(
        item
        for item in before.omitted_interactions
        if set(item.factors) == {names[i] for i in pair}
    )
    correlations = {
        a.with_factors[0]: a.correlation for a in omitted.aliases if len(a.with_factors) == 1
    }
    for j, name in enumerate(names):
        expected = correlation(points[keep, j].tolist(), interaction[keep].tolist())
        assert correlations.get(name, 0) == pytest.approx(expected, abs=1e-12)
