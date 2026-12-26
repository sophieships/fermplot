"""Independent R references for inverse sizing and the scope of a finite search."""

from collections import Counter
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.schemas.design_adoption import PlannerHistory
from app.schemas.design_sizing import SizingRequest
from app.services.design_planner.sizing import size_design, sizing_selection

pytestmark = pytest.mark.reference

IDS = [UUID(int=i) for i in range(1, 12)]
DETECT = {"kind": "detection", "change": 2}
WIDTH = {"kind": "precision", "half_width": 1}
EQUIVALENCE = {"kind": "equivalence", "margin": 1, "true_difference": 0}
PILOT = {"assumption": "independent_transferable_gaussian", "sd": 0.9, "df": 6, "confidence": 0.8}


def _size(k=2, **changes):
    body = {
        "factors": [{"factor_id": f, "low": "-1", "high": "1"} for f in IDS[:k]],
        "model": "two_factor_interactions",
        "term": IDS[:1],
        "capacity": 128,
        "reserve": 0,
        "analysis_scale": "raw",
        "noise": [1],
        "target": 0.8,
        "goal": DETECT,
    }
    return size_design(SizingRequest.model_validate({**body, **changes}))


@pytest.mark.parametrize(
    ("goal", "sd", "target", "count", "before", "achieved", "loss_before", "loss_achieved"),
    [
        (DETECT, 1, 0.8, 12, 0.7991115960, 0.8572901105, 0.7991115960, 0.8362677907),
        (DETECT, 1.25, 0.8, 16, 0.7990055165, 0.8354472022, 0.7990055165, 0.8234253774),
        (WIDTH, 1, 0.9, 25, 0.8802368508, 0.9122168308, 0.8699945469, 0.9033403243),
        (WIDTH, 1.25, 0.9, 35, 0.8741160110, 0.9037017458, 0.8666610204, 0.9037017458),
        (EQUIVALENCE, 1, 0.8, 36, 0.7864640589, 0.8032171376, 0.7864640589, 0.8000330079),
        (EQUIVALENCE, 1.25, 0.8, 56, 0.7995962510, 0.8095223750, 0.7995962510, 0.8082393469),
    ],
)
def test_four_cell_boundaries(
    goal, sd, target, count, before, achieved, loss_before, loss_achieved
):
    result = _size(noise=[sd], goal=goal, target=target)
    intact = result.intact.first_found
    protected = result.any_one_loss.first_found
    assert intact.count == count
    assert protected.count == count + 1
    assert intact.metrics[0].probability == pytest.approx(achieved, abs=1e-9)
    assert intact.metrics[0].worst_loss_probability == pytest.approx(loss_before, abs=1e-9)
    assert protected.metrics[0].worst_loss_probability == pytest.approx(loss_achieved, abs=1e-9)
    prior = _size(noise=[sd], goal=goal, target=before - 1e-6, capacity=count - 1)
    assert prior.intact.first_found.count == count - 1
    assert prior.intact.first_found.metrics[0].probability == pytest.approx(before, abs=1e-9)


def test_extreme_detection_signal_does_not_hide_the_first_qualifying_sheet():
    read = _size(noise=[1e-9], goal={"kind": "detection", "change": 10})
    assert read.intact.first_found.count == 5
    assert read.any_one_loss.first_found.count == 8
    assert read.any_one_loss.first_found.metrics[0].worst_loss_probability == 1.0


@pytest.mark.parametrize("difference", [-0.25, 0.25])
def test_two_one_sided_tests_use_the_declared_alternative(difference):
    read = _size(goal={**EQUIVALENCE, "true_difference": difference})
    assert read.intact.first_found.count == 47
    assert read.intact.first_found.metrics[0].probability == pytest.approx(0.806386808304)
    assert read.any_one_loss.first_found.count == 48


def test_declared_and_pilot_scenarios_qualify_on_one_replicated_sheet():
    read = _size(pilot=PILOT, capacity=21, reserve=4)
    assert [s.sd for s in read.scenarios] == pytest.approx([1, 0.9, 1.258179758184])
    assert read.intact.first_found.count == 16
    sheet = read.any_one_loss.first_found
    assert sheet.count == 17 and sheet.remaining_capacity == 0
    assert (sheet.pure_error_df, sheet.lack_of_fit_df) == (13, 0)
    counts = Counter(tuple(row.settings.values()) for row in sheet.runs)
    assert counts == {("-1", "-1"): 5, ("-1", "1"): 4, ("1", "-1"): 4, ("1", "1"): 4}
    assert [item.worst_loss_probability for item in sheet.metrics] == pytest.approx(
        [0.9499698272614, 0.9793928669325, 0.8185479879458]
    )
    assert _size(pilot=PILOT, capacity=20, reserve=4).any_one_loss.first_found is None


def test_difference_of_differences_needs_four_times_the_product_coefficient():
    result = _size(term=IDS[1::-1], goal={"kind": "detection", "change": 4})
    assert result.contrast == "difference_of_differences"
    assert result.intact.first_found.count == 12
    assert result.intact.first_found.metrics[0].standard_error == pytest.approx(1.154700538379)
    assert result.any_one_loss.first_found.metrics[0].worst_loss_probability == pytest.approx(
        0.8362677907
    )


def test_box_behnken_curvature_uses_exact_midpoints_and_counts_centers_as_losses():
    factors = [
        {"factor_id": i, "low": "9007199254740992", "high": "9007199254740994", "step": "1"}
        for i in IDS[:3]
    ]
    read = _size(factors=factors, model="full_quadratic", term=IDS[:1] * 2, placement="spaced")
    sheet = read.intact.first_found
    assert sheet.layout.family == "box_behnken"
    assert (sheet.count, sheet.pure_error_df, sheet.lack_of_fit_df) == (15, 2, 3)
    assert [i for i, row in enumerate(sheet.runs) if row.center] == [2, 7, 12]
    assert all(set(sheet.runs[i].settings.values()) == {"9007199254740993"} for i in [2, 7, 12])
    assert sheet.metrics[0].probability == pytest.approx(0.86277544)
    assert sheet.metrics[0].worst_loss_probability == pytest.approx(0.73667658)
    assert read.any_one_loss.first_found.count == 16


def test_capacity_and_missing_layout_are_distinct_from_failure_in_the_catalog():
    result = _size(
        model="full_quadratic",
        term=IDS[:1] * 2,
        noise=[2],
        goal={**DETECT, "change": 3},
        target=0.4,
        capacity=12,
        reserve=2,
    )
    sheet = result.intact.first_found
    assert sheet.layout.family == "face_centered_ccd"
    assert sheet.metrics[0].probability == pytest.approx(0.417109733869)
    assert sheet.metrics[0].worst_loss_probability == pytest.approx(0.274659434597)
    assert [(r.first, r.last, r.status) for r in result.intact.ranges] == [
        (1, 6, "insufficient_df"),
        (7, 7, "no_layout"),
        (8, 9, "below_target"),
        (10, 10, "qualified"),
    ]
    assert result.any_one_loss.first_found is None


@pytest.mark.parametrize(
    ("high", "reason"), [("3", "midpoint_unavailable"), ("1", "two_levels_only")]
)
def test_no_quadratic_claim_on_a_grid_without_midpoints(high, reason):
    factors = [{"factor_id": IDS[0], "low": "0", "high": high, "step": "1"}]
    result = _size(factors=factors, model="full_quadratic")
    assert result.intact.first_found is result.any_one_loss.first_found is None
    assert result.intact.ranges[-1].status == reason


def test_unresolved_and_unexamined_counts_are_never_reported_as_exclusions():
    read = _size(capacity=500, target=0.8572901105)
    assert read.intact.first_found.count == 13
    assert [(r.first, r.last, r.status) for r in read.intact.ranges[-3:]] == [
        (12, 12, "unresolved"),
        (13, 13, "qualified"),
        (14, 500, "after_first_found"),
    ]
    capped = _size(goal={**DETECT, "change": 0.001}, capacity=130).intact
    assert capped.first_found is None
    assert capped.ranges[-1].model_dump() == {
        "first": 129,
        "last": 130,
        "status": "limit_exhausted",
    }


def test_repeating_a_screen_must_restore_rank_after_each_loss():
    result = _size(11, model="main_effects")
    assert result.intact.first_found.layout.family == "plackett_burman"
    assert result.intact.first_found.loss_status == "rank_loss"
    assert result.intact.first_found.metrics[0].worst_loss_probability is None
    assert result.any_one_loss.first_found.count == 24


@pytest.mark.parametrize(
    "patch",
    [
        {"categorical": {"factor_id": IDS[2], "levels": ["A", "B"]}},
        {"noise": []},
        {"noise": [0]},
        {"noise": [True]},
        {"target": 1},
        {"pilot": {**PILOT, "confidence": 1}},
        {"pilot": {**PILOT, "df": 2.5}},
        {"pilot": {**PILOT, "assumption": "dependent"}},
        {"goal": {"kind": "equivalence", "margin": 1}},
        {"goal": {**EQUIVALENCE, "true_difference": 1}},
        {"goal": {**WIDTH, "change": 2}},
        {"capacity": 8, "reserve": 8},
    ],
)
def test_invalid_assumptions_are_rejected(patch):
    with pytest.raises(ValidationError):
        _size(**patch)


@pytest.mark.parametrize("version", [1, 2])
def test_history_reads_the_version_and_scores_used_at_adoption(version):
    selection = sizing_selection(_size(), "any_one_loss")
    assert selection is not None
    decision = selection.model_dump(mode="json")
    decision["algorithm_version"] = version
    record = {
        **decision,
        "record_revision": "2",
        "created_at": "2026-12-01T00:00:00Z",
        "actor": "Scientist",
        "actor_principal_id": UUID(int=20),
        "reason": "Qualified",
        "preview_digest": "a" * 64,
        "prior_revision_id": UUID(int=21),
        "revision_id": UUID(int=22),
        "prior_captures": {},
        "factor_labels": {},
        "response_labels": {},
        "response_unit_symbol": None,
        "added_unit_ids": [],
    }
    page = PlannerHistory.model_validate({"designs": [record], "total": 1, "limit": 1, "offset": 0})
    [saved] = page.model_dump(mode="json")["designs"]
    assert {key: saved[key] for key in decision} == decision
