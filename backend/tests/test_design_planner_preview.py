"""Reference designs, exact settings, eligibility and reproducible randomization."""

from decimal import Decimal
from fractions import Fraction
from itertools import combinations
from operator import attrgetter
from uuid import UUID

import numpy as np
import pytest
from pydantic import ValidationError

from app.kernel.refusals import Refusal
from app.schemas.design_planner import PlannerFactor, PlannerRequest
from app.services.design_planner.preview import compare_designs

pytestmark = pytest.mark.reference
IDS = [UUID(int=i) for i in range(1, 13)]


def _request(factors, count, **overrides):
    axes = [PlannerFactor(factor_id=i, low="-1", high="1") for i in IDS[:factors]]
    body = dict(factors=axes, count=count, capacity=128, noise=1, effect=1, term=IDS[:1])
    return PlannerRequest.model_validate({**body, **overrides})


def _plans(request):
    return {item.key: item for item in compare_designs(request, "v1").proposals}


def _settings(proposal):
    return np.array([[float(v) for v in run.settings.values()] for run in proposal.runs])


@pytest.mark.parametrize(("runs", "factors"), [(4, 3), (8, 7), (12, 11), (16, 11), (20, 11)])
def test_screen_has_balanced_orthogonal_main_effects(runs, factors):
    x = _settings(_plans(_request(factors, runs))["plackett_burman"])
    assert np.all(x.sum(axis=0) == 0)
    np.testing.assert_array_equal(x.T @ x, runs * np.eye(factors))


@pytest.mark.parametrize("centers", [1, 6])
def test_search_matches_the_orthogonal_screen_with_reserved_centers(centers):
    plans = _plans(_request(11, 20 + centers, centers=centers))
    assert plans["targeted"].efficiency.c_efficiency_lower_bound == 1
    assert plans["d_optimal"].efficiency.d_efficiency_lower_bound == 1
    assert plans["i_optimal"].efficiency.i_efficiency_lower_bound == 1


@pytest.mark.parametrize(("runs", "factors"), [(13, 6), (17, 7), (21, 10), (25, 11)])
def test_definitive_screen_separates_mains_from_second_order_terms(runs, factors):
    x = _settings(_plans(_request(factors, runs, centers=1))["definitive_screening"])
    interactions = np.column_stack([a * b for a, b in combinations(x.T, 2)])
    np.testing.assert_array_equal(x.T @ x, (runs - 3) * np.eye(factors))
    assert np.all(x.T @ np.column_stack((interactions, x**2)) == 0)
    assert np.sum(np.all(x == 0, axis=1)) == 1


def test_all_efficiencies_include_the_extra_settings_of_the_definitive_screen():
    plans = _plans(_request(4, 13, centers=1))
    for item in plans.values():
        bound = item.efficiency
        assert (bound.pool_size, bound.fixed_count, bound.added_count) == (24, 1, 12)
    balanced = plans["plackett_burman"].efficiency
    assert balanced.d_efficiency_lower_bound == balanced.i_efficiency_lower_bound == 1
    screen = plans["definitive_screening"].efficiency
    # The screen has information diag(13, 10, 10, 10, 10). The corners attain each maximum.
    for lower, ratio in [
        (screen.d_efficiency_lower_bound, Fraction(25, 29)),
        (screen.i_efficiency_lower_bound, Fraction(2505, 2921)),
        (screen.c_efficiency_lower_bound, Fraction(5, 6)),
    ]:
        assert lower <= ratio < float(np.nextafter(lower, np.inf))


@pytest.mark.parametrize("count, reference", [(15, "box_behnken"), (18, "face_centered_ccd")])
def test_quadratic_alternatives_improve_precision(count, reference):
    request = _request(
        3, count, centers=3 if count == 15 else 4, model="full_quadratic", term=IDS[:1] * 2
    )
    plans = _plans(request)
    nonzero = np.count_nonzero(_settings(plans[reference]), axis=1)
    assert sorted(nonzero) == ([0] * 3 + [2] * 12 if count == 15 else [0] * 4 + [1] * 6 + [3] * 8)
    for key in [reference, "targeted", "d_optimal", "i_optimal"]:
        item = plans[key]
        assert item.metrics.rank == item.metrics.columns == 10
        assert len(item.runs) == count
        assert item.efficiency.pool_size == 26
    standard = plans[reference].metrics
    assert plans["targeted"].metrics.power >= standard.power - 1e-9
    assert plans["i_optimal"].metrics.mean_prediction_se < standard.mean_prediction_se


def test_selected_product_uses_the_requested_coefficient_and_the_same_coding_after_loss():
    body = _request(
        2,
        6,
        centers=2,
        noise=2,
        effect=2,
        model="two_factor_interactions",
        interaction_factor_ids=IDS[:2],
        term=IDS[:2][::-1],
    )
    result = _plans(body)["full_factorial"].metrics
    assert (result.rank, result.residual_df) == (4, 2)
    assert result.standard_error == pytest.approx(1)
    assert result.power == pytest.approx(0.218307075625)
    assert result.worst_loss_full_rank and result.worst_loss_estimable
    assert result.worst_loss_power == pytest.approx(0.072988894593)
    assert result.center_prediction_se == pytest.approx(0.816496580928)


def test_order_seed_preserves_sheets_and_exact_metrics_even_with_spaced_centers():
    body = _request(3, 10, centers=2, placement="spaced")
    original = compare_designs(body, "v1")
    assert original == compare_designs(body, "v1")
    shuffled = compare_designs(body.model_copy(update={"seed": 721}), "v1")
    assert original.digest != shuffled.digest
    assert original.digest != compare_designs(body, "v2").digest
    order = attrgetter("standard_order")
    for first, second in zip(original.proposals, shuffled.proposals, strict=True):
        assert [i for i, run in enumerate(second.runs) if run.center] == [2, 7]
        assert first.runs != second.runs
        assert sorted(first.runs, key=order) == sorted(second.runs, key=order)
        assert first.metrics == second.metrics
        assert first.efficiency == second.efficiency


@pytest.mark.parametrize("count", [5, 6])
def test_reserved_centers_do_not_replace_a_second_treatment_value(count):
    plans = _plans(_request(3, count, centers=2))
    for key in ("targeted", "d_optimal", "i_optimal"):
        item = plans[key]
        assert item.metrics.rank == 4
        for identity in IDS[:3]:
            assert {r.settings[identity] for r in item.runs if not r.center} == {"-1", "1"}


def test_odd_grid_scores_the_exact_stored_decimals_even_at_a_large_origin():
    axis = PlannerFactor(
        factor_id=IDS[0], low="10000000000000000.1", high="10000000000000000.4", step="0.1"
    )
    request = _request(1, 5, model="full_quadratic", term=IDS[:1] * 2).model_copy(
        update={"factors": [axis]}
    )
    plans = _plans(request)
    for item in plans.values():
        values = [Decimal(r.settings[IDS[0]]) for r in item.runs]
        codes = np.array(
            [float((v - Decimal("10000000000000000.25")) / Decimal("0.15")) for v in values]
        )
        assert set(np.round(codes * 3, 10)) <= {-3, -1, 1, 3}
        x = np.column_stack((np.ones(5), codes, codes**2))
        assert item.metrics.standard_error == pytest.approx(np.linalg.inv(x.T @ x)[2, 2] ** 0.5)
        assert item.efficiency.pool_size == 4


def test_between_step_center_and_unstorable_half_step_are_unavailable():
    for high, step in [("3", "1"), ("0.000000000000000003", None)]:
        axis = PlannerFactor(factor_id=IDS[0], low="0", high=high, step=step)
        body = _request(1, 5, centers=1).model_copy(update={"factors": [axis]})
        with pytest.raises(Refusal, match="center"):
            compare_designs(body, "v1")


def test_endpoint_only_quadratic_cannot_estimate_curvature():
    axis = PlannerFactor(factor_id=IDS[0], low="0", high="2", step="1")
    body = _request(1, 5, model="full_quadratic", term=IDS[:1] * 2).model_copy(
        update={"factors": [axis]}
    )
    item = _plans(body)["targeted"]
    assert item.metrics.rank == 2
    assert item.metrics.confounded_terms == ["Intercept", "X1²"]
    assert not item.metrics.estimable and item.metrics.power is None
    assert item.efficiency is None and item.warnings
    assert any("full model" in w for w in compare_designs(body, "v1").warnings)
    assert not any(row.center for row in item.runs)
    revised = _plans(body.model_copy(update={"centers": 1}))["targeted"]
    assert revised.metrics.estimable and not revised.metrics.worst_loss_full_rank
    assert revised.metrics.worst_loss_power is None


@pytest.mark.parametrize(
    "low,high,step",
    [("0", "0", "1"), ("0", "3", "2"), ("0", "3", "0"), ("NaN", "1", None), ("0", "1", "1e-19")],
)
def test_invalid_grid_is_rejected(low, high, step):
    with pytest.raises(ValidationError):
        PlannerFactor(factor_id=IDS[0], low=low, high=high, step=step)


@pytest.mark.parametrize(
    "patch",
    [
        {"term": IDS[:2]},
        {"term": IDS[4:5]},
        {"interaction_factor_ids": IDS[:2]},
        {"model": "two_factor_interactions", "term": IDS[:1] * 2},
        {"model": "two_factor_interactions", "interaction_factor_ids": IDS[:2], "term": IDS[1:3]},
        {"model": "full_quadratic", "interaction_factor_ids": IDS[:2]},
        {"model": "two_factor_interactions", "interaction_factor_ids": IDS[:1] * 2},
    ],
)
def test_only_terms_in_the_requested_model_are_accepted(patch):
    with pytest.raises(ValidationError):
        _request(3, 8, **patch)


def test_fine_odd_grid_skips_unreliable_exchanges_and_keeps_full_rank():
    factors = [PlannerFactor(factor_id=i, low="0", high="10000001", step="1") for i in IDS[:2]]
    body = _request(2, 7, model="full_quadratic", term=IDS[:1] * 2).model_copy(
        update={"factors": factors}
    )
    with np.errstate(invalid="raise", divide="raise"):
        proposals = _plans(body)
    for key in ("targeted", "d_optimal", "i_optimal"):
        assert proposals[key].metrics.rank == 6
        assert proposals[key].metrics.power is not None


def test_model_width_depends_on_the_selected_interaction_family():
    with pytest.raises(ValidationError):
        _request(1, 8, model="two_factor_interactions")
    with pytest.raises(ValidationError):
        _request(7, 12, model="two_factor_interactions")
    body = _request(
        7, 12, model="two_factor_interactions", interaction_factor_ids=IDS[4:6], term=IDS[5:3:-1]
    )
    target = _plans(body)["targeted"]
    assert target.metrics.rank == target.metrics.columns == 9
    assert target.metrics.estimable and target.metrics.power is not None


def test_large_pool_withholds_bounds_without_losing_the_comparison():
    axes = [PlannerFactor(factor_id=i, low="0", high="3", step="1") for i in IDS[:6]]
    request = _request(6, 32, model="full_quadratic").model_copy(update={"factors": axes})
    for item in _plans(request).values():
        assert item.metrics.rank == 28
        assert item.efficiency is None


def test_large_quadratic_search_approaches_the_precision_of_longer_full_exchanges():
    axes = [PlannerFactor(factor_id=i, low="0", high="3", step="1") for i in IDS[:5]]
    request = _request(5, 128, model="full_quadratic").model_copy(update={"factors": axes})
    plans = _plans(request)
    x = (_settings(plans["d_optimal"]) - 1.5) / 1.5
    products = [a * b for a, b in combinations(x.T, 2)]
    matrix = np.column_stack((np.ones(128), x, *products, x**2))
    # Full exchanges with 10× the budget reached log det 86.8664 and SEs 0.40011 and 0.09096.
    logdet = np.linalg.slogdet(matrix.T @ matrix)[1]
    assert np.exp((logdet - 86.8664) / 21) >= 0.99
    assert plans["i_optimal"].metrics.mean_prediction_se <= 0.4041
    assert plans["targeted"].metrics.standard_error <= 0.09186
