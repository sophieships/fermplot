"""One set of marginal means decides the order, contrasts, terms and displayed means of a factor.

Each expected value is an exact average of setting means, on the stored or the recorded readings.
"""

import math
import random
from decimal import Decimal
from fractions import Fraction
from itertools import combinations, permutations

import pytest

from app.core.response_objective import ResponseObjective
from app.services.effects.fit.result import Scale
from tests.test_study_effects import WIDE_LIMIT
from tests.test_study_effects_cancellation import _effects, _fit, _margins
from tests.test_study_effects_contact import _fit as _fit_units

pytestmark = pytest.mark.reference

MAXIMIZE, MINIMIZE = ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE

# The last reading of the second level is higher on both kinds of reading. The one-step rule
# accepts the recorded mean of only one of the two levels.
ONE_SIDED = {
    "one unit": ((1e17 + 100, -8e16, 1.0), (1e17 + 100, -8e16, 2.0)),
    "one step": ((0.1, -0.08, 0.0017), (0.1, -0.08, math.nextafter(0.0017, 1))),
}
# The stored mean of 1e17 + 100 and −1e17 is 48, and the mean of their decimals is 50.
FIFTY = ((0.0, 100.0), (1e17 + 100, -1e17))


def _crossing(table, replicates=2, *, sign=1):
    rows, plots = [], []
    for a, means in enumerate(table):
        for plot in range(replicates):
            rows += [((str(a), str(b)), sign * mean) for b, mean in enumerate(means)]
            plots += [f"{a}-{plot}"] * len(means)
    return rows, plots


def _term(fit, factor):
    return next(term for term in fit.terms if term.factors == (factor,))


def _stored_mean(readings):
    return sum(Fraction(value) for value in readings) / len(readings)


def _between(table, replicates):
    """Return the sum of squares between the levels of A in a balanced crossing."""
    means = [_stored_mean(row) for row in table]
    center = sum(means) / len(means)
    return float(replicates * len(table[0]) * sum((mean - center) ** 2 for mean in means))


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("family", ["pointwise", "control", "tukey", "hsu"])
@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("case", ONE_SIDED)
def test_recorded_decimals_of_one_level_do_not_reverse_a_change(case, sign, family, split):
    table = ONE_SIDED[case]
    change = sign * float(_stored_mean(table[1]) - _stored_mean(table[0]))
    best = MAXIMIZE if sign > 0 else MINIMIZE
    plan = {
        "pointwise": {"objective": best},
        "control": {"objective": best, "controls": {"A": "0"}},
        "tukey": {"objective": best, "response_limit": WIDE_LIMIT},
        "hsu": {"objective": best},
    }[family]
    if family in ("tukey", "hsu"):
        table = (*table, (-1.0, -1.0, -1.0))
    rows, plots = _crossing(table, sign=sign)
    fit = _fit(rows, plots if split else None, bounds={"A": ("1", "0", -0.5, 0.5)}, **plan)

    assert fit.best_levels["A"] == "1"
    effect = _effects(fit, "A")["1", "0"]
    assert effect.estimate == change
    assert effect.resolved
    if family == "hsu":
        assert effect.best_call == "best"
    assert _term(fit, "A").sum_of_squares == pytest.approx(_between(table, 2), rel=1e-12, abs=0)
    margins = _margins(fit, "A")
    assert sign * margins["1"][1] >= sign * margins["0"][1]
    result = fit.equivalence[0].result
    assert result is not None
    assert result.estimate == change
    assert result.verdict == "equivalent"


@pytest.mark.parametrize("case", ONE_SIDED)
def test_means_of_canceling_readings_in_one_unit_keep_their_order(case):
    """Margins, cells and predictions of a single factor share one mean."""
    rows = [((str(a),), unit) for a, unit in enumerate(ONE_SIDED[case]) for _ in range(2)]
    fit = _fit_units(rows, objective=MAXIMIZE)
    assert fit.best_levels["A"] == "1"
    assert _effects(fit, "A")["1", "0"].estimate > 0
    margins = {level: estimate for level, (_, estimate, _) in _margins(fit, "A").items()}
    assert margins["1"] >= margins["0"]
    assert {cell.levels[0]: cell.estimate for cell in fit.cells} == margins
    for level, estimate in margins.items():
        assert fit.predictor.predict({"A": level})["estimate"] == estimate


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("order", list(permutations(range(4))))
def test_canceling_levels_leave_other_ties_in_place(order, split):
    """The decimals of the last two levels both average 1.3, although their stored means differ."""
    table = [*ONE_SIDED["one unit"], (1.2, 1.4, 1.3), (1.3, 1.3, 1.3)]
    stored = [_stored_mean(row) for row in table]
    assert stored[2] != stored[3]
    rows, plots = _crossing([table[i] for i in order])
    fit = _fit(rows, plots if split else None, objective=MAXIMIZE, response_limit=WIDE_LIMIT)
    assert fit.best_levels["A"] == str(order.index(1))
    for (level, reference), effect in _effects(fit, "A").items():
        i, j = order[int(level)], order[int(reference)]
        tied = {i, j} == {2, 3}
        assert effect.resolved != tied
        assert effect.estimate == (0 if tied else float(stored[i] - stored[j]))


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("replicates", [2, 39, 40, 90])
def test_replication_does_not_decide_whether_a_change_is_rounding(replicates, split):
    rows, plots = _crossing(FIFTY, replicates)
    fit = _fit(rows, plots if split else None, bounds={"A": ("1", "0", -1, 1)}, objective=MINIMIZE)
    assert fit.residual_sum_of_squares == 0
    assert fit.best_levels["A"] == "1"
    (effect,) = _effects(fit, "A").values()
    assert (effect.estimate, effect.resolved) == (-2, True)
    assert [estimate for _, estimate, _ in _margins(fit, "A").values()] == [50, 48]
    term = _term(fit, "A")
    assert term.sum_of_squares == pytest.approx(4 * replicates, rel=1e-12)
    assert (term.f_statistic, term.p_value, term.resolved) == (math.inf, 0, True)
    result = fit.equivalence[0].result
    assert result is not None
    # The recorded change of 0 can only withhold equivalence.
    assert (result.estimate, result.p_value) == (-2, 0.5)
    assert result.verdict == "not_shown_equivalent"


TIES = {
    # The decimals move each mean by at most one step, and then the means are equal.
    "large means": (((1e17 + 100, 0.0), (1e17, 100.0)), "not_shown_equivalent"),
    # The stored mean of the first level is about 10⁻¹⁷ and its decimals add up to 0.
    "means near zero": (((0.1, 0.2, -0.3), (0.0, 0.0, 0.0)), "equivalent"),
}


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("replicates", [2, 66])
@pytest.mark.parametrize("case", TIES)
def test_a_term_without_error_is_zero_when_its_levels_tie(case, replicates, split):
    table, verdict = TIES[case]
    stored = float(_stored_mean(table[1]) - _stored_mean(table[0]))
    assert stored
    rows, plots = _crossing(table, replicates)
    fit = _fit(rows, plots if split else None, bounds={"A": ("1", "0", -1, 1)}, objective=MAXIMIZE)
    assert fit.best_levels["A"] == "0"
    (effect,) = _effects(fit, "A").values()
    assert (effect.estimate, effect.resolved) == (0, False)
    term = _term(fit, "A")
    assert (term.sum_of_squares, term.f_statistic, term.p_value) == (0, 0, 1)
    assert not term.resolved
    result = fit.equivalence[0].result
    assert result is not None
    # Equivalence uses the stored change, which a tie does not replace.
    assert result.estimate == stored
    assert result.verdict == verdict
    if case == "means near zero":
        assert _margins(fit, "A")["1"] == (0, 0, 0)


def _kinds(value, log_scale):
    """Return a reading as stored and as recorded, for decimals that binary64 resolves."""
    kinds = Decimal(value), Decimal(str(value))
    return [Fraction(kind.ln() if log_scale else kind) for kind in kinds]


def _sign(difference, log_scale):
    # Decimal logarithms have 28 digits here.
    return 0 if abs(difference) < (1e-24 if log_scale else 1e-60) else math.copysign(1, difference)


@pytest.mark.parametrize("log_scale", [False, True])
@pytest.mark.parametrize("seed", range(24))
def test_every_reported_order_comes_from_the_stored_or_the_recorded_readings(seed, log_scale):
    rng = random.Random(seed)
    pools = [(0.1, 0.2, 0.3, 0.7, 1.4), (0.1, 0.0017, 0.08, 0.02), (1.2, 1.4, 1.3, 1.1)]
    pool = rng.choice(pools)
    shared = [rng.choice(pool) for _ in range(3)]
    table = []
    for _ in range(rng.choice((2, 3, 4))):
        row = shared.copy()
        column = rng.randrange(3)
        row[column] = rng.choice((math.nextafter(row[column], 9), rng.choice(pool)))
        if not log_scale and seed % 2:
            row[0] = -row[0]
        table.append(rng.sample(row, 3))
    stored, recorded = (
        [sum(_kinds(value, log_scale)[kind] for value in row) / 3 for row in table]
        for kind in (0, 1)
    )
    scale = Scale.LOG if log_scale else Scale.RAW
    plan = {"objective": MAXIMIZE, "response_limit": WIDE_LIMIT, "scale": scale}
    decisions = []
    for replicates in (2, 45):
        rows, plots = _crossing(table, replicates)
        fit = _fit(rows, plots if seed % 3 else None, **plan)
        margins = _margins(fit, "A")
        signs = {}
        for (a, b), effect in _effects(fit, "A").items():
            i, j = int(a), int(b)
            changes = [_sign(kind[i] - kind[j], log_scale) for kind in (stored, recorded)]
            change = effect.estimate - (1 if log_scale else 0)
            if effect.resolved and change:
                assert math.copysign(1, change) in changes
            elif not effect.resolved:
                assert 0 in changes
            if changes[0] == changes[1]:
                assert changes[0] * (margins[a][1] - margins[b][1]) >= 0
            signs[a, b] = effect.resolved, change > 0
        assert len(signs) == len(list(combinations(table, 2)))
        assert _term(fit, "A").resolved == any(resolved for resolved, _ in signs.values())
        decisions.append((fit.best_levels["A"], signs))
    assert decisions[0] == decisions[1]


@pytest.mark.parametrize("limits", [False, True])
@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("best", ["01", "02"])
@pytest.mark.parametrize("solved", [False, True])
def test_the_ranking_agrees_with_the_direct_contrast_of_two_close_levels(
    solved, best, sign, limits
):
    """One reading step separates two levels, which are both exactly −9 from the first level."""
    other = {"01": "02", "02": "01"}[best]
    near = math.nextafter(1.0, 2.0)
    assert near - 10 == 1.0 - 10
    readings = {best: 1.0, other: near}
    if solved:
        rows = [((level,), readings.get(level, 10.0)) for level in ("00", "01", "02")] * 2
        plan = {"model": "main_effects"}
    else:
        # The omitted setting leaves no average of settings to use instead of the solution.
        codes = ("-1", "0.20000000000000018", "1")
        rows = [
            ((f"{a:02}", code), readings.get(f"{a:02}", 10.0))
            for a in range(19)
            for code in codes
            if (a, code) != (18, codes[1])
        ] * 2
        plan = {"numeric": ("B",)}
    fit = _fit(
        [(levels, sign * reading) for levels, reading in rows],
        objective=MINIMIZE if sign > 0 else MAXIMIZE,
        response_limit=WIDE_LIMIT if limits else None,
        **plan,
    )
    assert fit.best_levels["A"] == best
    effects = _effects(fit, "A")
    direct = effects.get((best, other)) or effects[other, best]
    lead = 1 if direct.level == best else -1
    assert direct.estimate == pytest.approx(-sign * lead * math.ulp(1.0), rel=1e-12)
    assert direct.resolved
    if not limits:
        assert [e.level for e in effects.values() if e.best_call == "best"] == [best]
