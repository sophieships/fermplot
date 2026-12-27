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
from app.services.design_planner.snapshot import PlanningRow, PlanningSnapshot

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


def _history(settings, blocks, *, lost=(), centers=()):
    rows = tuple(
        PlanningRow(
            unit_id=UUID(int=i + 1),
            values=tuple(map(Decimal, value if isinstance(value, tuple) else (value,))),
            block=block,
            center=i in centers,
            pending=False,
            missing=i in lost,
            result_id=UUID(int=i + 11),
        )
        for i, (value, block) in enumerate(zip(settings, blocks, strict=True))
    )
    return PlanningSnapshot(len(rows), rows, "raw")


@pytest.mark.parametrize(("lost", "df"), [((), 2), ((0,), 1)])
def test_center_only_followup_offers_axial_points_even_without_a_result(lost, df):
    history = _history([(0, 0)], [""], centers=(0,), lost=lost)
    request = _request(2, 4, response_id=IDS[2])
    preview = compare_designs(request, "v1", history)
    plans = {p.key: p for p in preview.proposals}
    axial = plans["surface_points"]
    assert sorted(_settings(axial).tolist()) == [[-1, 0], [0, -1], [0, 1], [1, 0]]
    assert axial.metrics is not None
    assert axial.metrics.rank == 3
    assert axial.metrics.residual_df == df
    assert not {"repeats", "foldover"}.intersection(plans)


def test_ill_conditioned_repeats_do_not_hide_a_precise_followup():
    history = _history(["0.99998", 1, 1], "AAA")
    preview = compare_designs(_request(1, 1, block_label="A"), "v1", history)
    assert preview.baseline is None
    assert any("ill-conditioned" in note for note in preview.warnings)
    plans = {p.key: p for p in preview.proposals}
    repeat = plans["repeats"]
    assert repeat.metrics is repeat.efficiency is None
    assert not repeat.full_rank()
    assert any("ill-conditioned" in note for note in repeat.warnings)
    targeted = plans["targeted"]
    assert targeted.metrics is not None
    assert targeted.metrics.standard_error == pytest.approx(0.5773521947)
    assert targeted.metrics.worst_loss_full_rank
    assert targeted.metrics.worst_loss_estimable is None
    assert targeted.metrics.worst_loss_power is None
    assert targeted.alternative_phase is None
    assert any("loss" in note and "ill-conditioned" in note for note in targeted.warnings)
    assert any("Alternative" in note and "ill-conditioned" in note for note in targeted.warnings)


def _followup(high, prior, count, **overrides):
    axes = [PlannerFactor(factor_id=i, low="0", high=high, step="1") for i in IDS[: len(prior[0])]]
    request = _request(len(axes), count, **overrides).model_copy(update={"factors": axes})
    preview = compare_designs(request, "v1", _history(prior, [""] * len(prior)))
    return next(item for item in preview.proposals if item.key == "targeted")


@pytest.mark.parametrize(
    ("high", "prior", "error"),
    [
        # Two runs give a slope variance of 2 over the squared distance between their codes.
        ("1000", [("999",)], 2**0.5 / 1.998),
        # The line through the original runs almost reaches the corner (0, 20).
        ("20", [("6", "13"), ("13", "5")], 1.1419115721),
    ],
)
def test_saturated_followup_ignores_rounding_that_hides_a_certain_rank_loss(high, prior, error):
    metrics = _followup(high, prior, 1).metrics
    assert metrics.standard_error == pytest.approx(error)
    assert not metrics.worst_loss_full_rank


@pytest.mark.parametrize("high", [10**3, 10**6, 10**8, 10**10, 10**13])
@pytest.mark.parametrize(
    ("gaps", "additions", "centers", "block", "retained"),
    [
        # Two copies of one setting need the new run for a slope.
        ((1, 1), "L", 0, None, False),
        ((1, 1), "LL", 0, None, True),
        ((1, 1), "L", 1, None, True),
        # Losing either run of a new block leaves its shift confounded with the slope.
        ((1, 1), "LH", 0, "B", False),
        # Neighboring settings still separate the slope from the mean, however imprecisely.
        ((0, 1), "L", 0, None, True),
        ((0, 1), "LH", 0, "B", True),
    ],
)
def test_followup_far_from_clustered_runs_at_any_spacing(
    high, gaps, additions, centers, block, retained
):
    prior = [high - gap for gap in gaps]
    sheet = _followup(
        str(high),
        [(str(value),) for value in prior],
        len(additions) + centers,
        centers=centers,
        block_label=block,
    )
    chosen = [int(value) for run in sheet.runs for value in run.settings.values()]
    ends = {"L": 0, "H": high}
    assert sorted(chosen) == sorted([ends[end] for end in additions] + [high // 2] * centers)
    # A slope variance is the inverse sum of squared codes about each block mean.
    groups = [prior, chosen] if block else [prior + chosen]
    squares = sum(
        (Fraction(2 * value, high) - Fraction(2 * sum(group), high * len(group))) ** 2
        for group in groups
        for value in group
    )
    assert sheet.metrics.standard_error == pytest.approx(float(squares) ** -0.5)
    assert sheet.metrics.worst_loss_full_rank is retained


@pytest.mark.parametrize(
    ("high", "prior", "error"),
    [
        # Whole-number settings whose six original runs barely support five slopes.
        (
            640,
            [
                (0, 0, 0, 0, 0),
                (0, 0, 0, 0, 1),
                (0, 0, 0, 1, 640),
                (0, 0, 1, 640, 0),
                (0, 1, 640, 0, 0),
                (1, 640, 0, 0, 0),
            ],
            0.6125,
        ),
        (45 * 10**13, [(45 * 10**13 - 1,), (45 * 10**13,)], (3 / 8) ** 0.5),
        # Many repeats raise the rank cutoff for the whole design.
        (10**13, [(10**13 - 1,), *[(10**13,)] * 53], (55 / 216) ** 0.5),
    ],
)
def test_one_added_run_is_chosen_for_precision_as_every_choice_shares_its_loss(high, prior, error):
    settings = [tuple(map(str, values)) for values in prior]
    metrics = _followup(str(high), settings, 1).metrics
    assert metrics.standard_error == pytest.approx(error, rel=1e-3)


@pytest.mark.parametrize(
    ("high", "prior"),
    [
        (12 * 10**6, [(0, 0), (0, 1), (1, 12 * 10**6)]),
        (19 * 10**13, [(19 * 10**13 - 1,), (19 * 10**13,)]),
    ],
)
def test_blocked_followup_keeps_a_precise_pair_whose_losses_only_just_retain_rank(high, prior):
    sheet = _followup(str(high), [tuple(map(str, row)) for row in prior], 2, block_label="B")
    assert sorted(int(run.settings[IDS[0]]) for run in sheet.runs) == [0, high]
    assert sheet.metrics.standard_error == pytest.approx(0.5**0.5)
    assert sheet.metrics.worst_loss_full_rank


def test_followup_capacity_includes_prior_commitments_and_reserve():
    request = _request(1, 2, capacity=4, reserve=1)
    with pytest.raises(Refusal, match="capacity"):
        compare_designs(request, "v1", _history([-1, 1], "AA"))


@pytest.mark.parametrize("blocks", ["AABBBBBB", "BBBBAABB"])
def test_duplicate_repairs_use_the_requested_prediction_block_and_information(blocks):
    history = _history([-1, 1] * 3 + [1, 1], blocks, lost=(6, 7))
    request = _request(1, 2, block_label="B", response_id=IDS[2])
    preview = compare_designs(request, "v1", history)
    assert preview.baseline is not None
    assert preview.baseline.mean_prediction_se == pytest.approx(0.596998149579)
    repair = next(p for p in preview.proposals if p.key == "repair")
    assert [run.settings for run in repair.runs] == [{IDS[0]: "1"}, {IDS[0]: "1"}]
    assert repair.shared_settings == 1
    assert repair.metrics is not None
    assert repair.metrics.mean_prediction_se == pytest.approx(0.514244958800)
    assert repair.efficiency is not None
    assert repair.efficiency.i_efficiency_lower_bound == pytest.approx(0.733333333333)


def test_midpoint_treatment_repair_enters_the_common_pool_and_needs_a_non_center_run():
    history = _history([-1, 1, -1, 1, 0], "AAAAA", lost=(4,))
    request = _request(1, 1, response_id=IDS[2], block_label="A")
    preview = compare_designs(request, "v1", history)
    for item in preview.proposals:
        assert item.efficiency is not None
        assert item.efficiency.pool_size == 3
    repair = next(p for p in preview.proposals if p.key == "repair")
    assert repair.runs[0].settings == {IDS[0]: "0"}
    assert not repair.runs[0].center
    assert repair.efficiency is not None
    assert repair.efficiency.c_efficiency_lower_bound == pytest.approx(0.8)
    reserved = compare_designs(request.model_copy(update={"centers": 1}), "v1", history)
    assert "repair" not in {p.key for p in reserved.proposals}
    assert any("non-center" in note for note in reserved.warnings)
    for item in reserved.proposals:
        assert item.runs[0].center
        assert item.metrics is not None
        assert item.metrics.residual_df == 3
        assert item.efficiency is None


def test_missing_centers_require_enough_reserved_runs_at_the_original_midpoint():
    history = _history([-1, 1, -1, 1, 0, 0], "AAAAAA", lost=(4, 5), centers=(4, 5))
    request = _request(1, 2, response_id=IDS[2], block_label="A")
    for centers in (0, 1):
        preview = compare_designs(request.model_copy(update={"centers": centers}), "v1", history)
        assert "repair" not in {p.key for p in preview.proposals}
        assert any("center count of at least 2" in note for note in preview.warnings)
    reserved = request.model_copy(update={"centers": 2})
    preview = compare_designs(reserved, "v1", history)
    repair = next(p for p in preview.proposals if p.key == "repair")
    assert [(run.settings[IDS[0]], run.center) for run in repair.runs] == [("0", True)] * 2
    assert repair.metrics is not None
    assert repair.metrics.residual_df == 4
    axis = PlannerFactor(factor_id=IDS[0], low="-1", high="3")
    shifted = compare_designs(request.model_copy(update={"factors": [axis]}), "v1", history)
    assert "repair" not in {p.key for p in shifted.proposals}
    assert any("midpoint" in note for note in shifted.warnings)


def test_new_block_alternative_uses_the_lexically_first_contributing_label():
    history = _history([-1, 1, -1, 1], ["Week 2", "Week 2", "Week 10", "Week 10"])
    preview = compare_designs(_request(1, 1, block_label="Week 11"), "v1", history)
    assert {item.alternative_label for item in preview.proposals} == {"Same block as Week 10"}


def test_loss_of_only_new_block_observation_preserves_the_target_but_loses_rank():
    history = _history([-1, 1, -1, 1], "AAAA")
    preview = compare_designs(_request(1, 1, response_id=IDS[2], block_label="B"), "v1", history)
    assert preview.baseline is not None
    assert preview.baseline.estimable
    assert preview.baseline.center_prediction_se is None
    for item in preview.proposals:
        assert item.metrics is not None
        assert item.metrics.worst_loss_estimable
        assert not item.metrics.worst_loss_full_rank
        assert item.metrics.worst_loss_power is None
        assert item.alternative_phase is not None
        assert item.alternative_phase.worst_loss_power == preview.baseline.power


def test_new_execution_block_cannot_cover_an_unobserved_prior_block():
    history = _history([-1, 1, -1, 1], "AABB", lost=(2, 3))
    request = _request(1, 2, response_id=IDS[2], block_label="C")
    preview = compare_designs(request, "v1", history)
    assert all(item.metrics is None for item in preview.proposals)
    restored = compare_designs(request.model_copy(update={"block_label": "B"}), "v1", history)
    repair = next(item for item in restored.proposals if item.key == "repair")
    assert repair.metrics is not None
    assert repair.metrics.rank == 3
    assert repair.metrics.residual_df == 1
    assert repair.alternative_phase is None


def test_off_grid_loss_is_never_rounded_to_a_new_step():
    history = _history([-1, 1, "0.000000000000000001"], "AAA", lost=(2,))
    request = _request(1, 1, response_id=IDS[2], block_label="A")
    request = request.model_copy(
        update={"factors": [PlannerFactor(factor_id=IDS[0], low="-1", high="1", step="1")]}
    )
    preview = compare_designs(request, "v1", history)
    assert preview.missing_settings == [{IDS[0]: "0.000000000000000001"}]
    assert "repair" not in {proposal.key for proposal in preview.proposals}
    for item in preview.proposals:
        assert item.efficiency is not None
        assert item.efficiency.pool_size == 2
        assert item.runs[0].settings[IDS[0]] in {"-1", "1"}
