"""Fixed mixed contrasts checked against independent R model matrices and QR refits.

Base R reference for the four 12-run / deleted / midpoint cases (sigma = sqrt(0.5),
contrast_size = 2 for C - A difference of X slopes):

    d <- expand.grid(rep=1:2, x=c(-1,1), g=factor(c("A","B","C")))
    X <- model.matrix(~g*x, d)
    w <- X[12,] - X[10,] - X[4,] + X[2,]
    mid <- (X[12,] + X[10,])/2
    for (M in list(X, X[-12,], X[1:10,], rbind(X[1:10,], mid))) {
      r <- qr(M)$rank; df <- nrow(M) - r; se <- power <- NA
      if (qr(rbind(M, w))$rank == r) {
        keep <- qr(M)$pivot[seq_len(r)]
        se <- sqrt(0.5 * drop(crossprod(w[keep], solve(crossprod(M[,keep]), w[keep]))))
        if (r == ncol(M)) power <- pf(qf(.95,1,df), 1, df, (2/se)^2, lower.tail=FALSE)
      }
      print(c(rank=r, df=df, se=se, power=power))
    }
"""

from collections import Counter
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.kernel.refusals import Refusal
from app.schemas.design_planner import PlannerRequest
from app.services.design_planner.preview import compare_designs
from app.services.design_planner.snapshot import PlanningSnapshot

pytestmark = pytest.mark.reference
X, Y, Z, W, LABEL = [UUID(int=i) for i in range(1, 6)]


def _request(axes=(X,), levels=("A", "B", "C"), pair=("C", "A"), **changes):
    body = {
        "factors": [{"factor_id": axis, "low": "-1", "high": "1"} for axis in axes],
        "categorical": {"factor_id": LABEL, "levels": levels, "pair": pair},
        "term": [LABEL, X],
        "model": "two_factor_interactions",
        "noise": 0.7071067811865476,
        "contrast_size": 2,
        "capacity": 128,
        "count": 12,
    }
    return PlannerRequest.model_validate({**body, **changes})


def _sheet(**changes):
    [sheet] = compare_designs(_request(**changes), "v1").proposals
    return sheet


def _loss(metrics, label, x="1"):
    return next(item for item in metrics.losses if item.settings == {LABEL: label, X: x})


def test_two_labels_use_the_single_interaction_test_in_effects():
    preview = compare_designs(_request(levels=("A", "C"), count=8), "v1")
    [sheet] = preview.proposals
    assert sheet.mixed is not None
    assert sheet.mixed.columns == 4
    assert sheet.mixed.intact.target_pointwise_power is not None
    assert not any("pair of slopes" in warning for warning in preview.warnings)


def test_named_comparisons_survive_independently_of_rank():
    metrics = _sheet().mixed
    assert (metrics.columns, metrics.intact.rank, metrics.intact.residual_df) == (6, 6, 6)
    assert metrics.intact.standard_errors[0] == pytest.approx(1)
    assert metrics.intact.target_pointwise_power == pytest.approx(0.391060672014, abs=1e-9)
    assert len(metrics.losses) == 6
    loss = _loss(metrics, "C")
    assert loss.replicates == 2
    single = loss.one_run
    assert (single.rank, single.residual_df) == (6, 5)
    assert single.standard_errors[0] == pytest.approx(1.11803398875)
    assert single.target_pointwise_power == pytest.approx(0.307127170774, abs=1e-9)
    assert all(se is not None for se in single.standard_errors)
    cell = loss.all_runs
    assert (cell.rank, cell.residual_df) == (5, 5)
    assert not cell.target_estimable
    assert cell.target_pointwise_power is None
    assert loss.support_after_all_runs_lost == "not_estimable"
    errors = {
        (tuple(item.term), tuple(item.levels), item.at.get(X)): error
        for item, error in zip(metrics.comparisons, cell.standard_errors, strict=True)
    }
    assert errors[(X, LABEL), ("B", "A"), None] == pytest.approx(1)
    assert errors[(X, LABEL), ("C", "A"), None] is None
    assert errors[(LABEL,), ("C", "A"), "low"] == pytest.approx(0.707106781187)
    assert errors[(LABEL,), ("C", "A"), "high"] is None
    assert errors[(LABEL,), ("C", "B"), None] is None
    assert errors[(X,), (), None] is None
    assert errors[(X,), ("C",), None] is None
    assert errors[(X,), ("B",), None] == pytest.approx(0.707106781187)
    unaffected = _loss(metrics, "B").all_runs
    assert unaffected.target_estimable and unaffected.rank == 5
    assert unaffected.standard_errors[0] == pytest.approx(1)
    assert unaffected.target_pointwise_power is None


@pytest.mark.parametrize(
    ("levels", "pair"),
    [(("C", "A", "B"), ("C", "A")), (("01", "10", "1"), ("01", "1"))],
)
def test_one_real_center_restores_rank_with_hidden_extrapolation(levels, pair):
    sheet = _sheet(levels=levels, pair=pair, count=13, centers=1)
    [center] = [run for run in sheet.runs if run.center]
    assert center.settings == {X: "0", LABEL: pair[0]}
    metrics = sheet.mixed
    loss = _loss(metrics, pair[0])
    assert loss.support_after_all_runs_lost == "hidden_extrapolation"
    cell = loss.all_runs
    assert (cell.rank, cell.residual_df) == (6, 5)
    assert cell.target_estimable and cell.standard_errors[0] == pytest.approx(1.870828693387)
    assert cell.target_pointwise_power == pytest.approx(0.141586978146, abs=1e-9)
    assert [(p.level, p.codes[X], p.weight) for p in metrics.target_points] == [
        (pair[0], -1, -1),
        (pair[0], 1, 1),
        (pair[1], -1, 1),
        (pair[1], 1, -1),
    ]
    assert cell.target_support == ["tested", "hidden_extrapolation", "tested", "tested"]


def test_extreme_signal_power_is_available_after_one_loss():
    metrics = _sheet(contrast_size=10, noise=1e-9).mixed
    assert metrics.intact.target_pointwise_power == 1
    assert _loss(metrics, "C").one_run.target_pointwise_power == 1


def test_changed_treatment_reference_and_order_keep_named_errors():
    metrics = _sheet(levels=["10", "01", "1"], pair=["01", "1"]).mixed
    loss = _loss(metrics, "01")
    assert metrics.intact.standard_errors[0] == pytest.approx(1)
    assert loss.one_run.standard_errors[0] == pytest.approx(1.11803398875)
    assert not loss.all_runs.target_estimable
    assert _loss(metrics, "10").all_runs.standard_errors[0] == pytest.approx(1)


def test_equal_weight_change_and_named_category_difference_after_uneven_loss():
    change = _sheet(term=[X], pair=None).mixed
    assert change.intact.standard_errors[0] == pytest.approx(0.408248290464)
    assert _loss(change, "C").one_run.standard_errors[0] == pytest.approx(0.440958551844)
    category = _sheet(term=[LABEL]).mixed
    assert category.intact.standard_errors[0] == pytest.approx(0.5)
    single = _loss(category, "C").one_run
    assert single.standard_errors[0] == pytest.approx(0.559016994375)
    assert single.target_pointwise_power == pytest.approx(0.813388999528, abs=1e-9)


def test_additive_model_keeps_the_pair_despite_a_missing_endpoint():
    metrics = _sheet(term=[LABEL], model="main_effects").mixed
    loss = _loss(metrics, "C")
    assert metrics.intact.standard_errors[0] == pytest.approx(0.5)
    assert loss.one_run.standard_errors[0] == pytest.approx(0.544862367943)
    assert loss.all_runs.standard_errors[0] == pytest.approx(0.661437827766)
    assert loss.all_runs.rank == 4
    assert loss.support_after_all_runs_lost == "hidden_extrapolation"


def test_shared_curvature_and_loss_of_replicated_centers_on_one_axis():
    sheet = _sheet(count=18, centers=6, term=[X, X], model="full_quadratic", pair=None, noise=1)
    m = sheet.mixed
    assert (m.columns, m.intact.rank, m.intact.residual_df) == (7, 7, 11)
    assert m.intact.standard_errors[0] == pytest.approx(0.5)
    loss = _loss(m, "C", "0")
    assert loss.one_run.standard_errors[0] == pytest.approx(0.53708615553)
    assert loss.all_runs.standard_errors[0] == pytest.approx(0.612372435696)
    assert loss.all_runs.target_pointwise_power == pytest.approx(0.827376349344, abs=1e-9)


@pytest.mark.parametrize(
    ("term", "se", "after_loss"),
    [([X, X], 0.5, 0.516397779494), ([Y, X], 1.154700538379, 1.264911064067)],
)
def test_crossed_face_centers_separate_squares_and_numeric_interaction(term, se, after_loss):
    sheet = _sheet(axes=(X, Y), count=24, term=term, model="full_quadratic", pair=None, noise=1)
    m = sheet.mixed
    assert (m.columns, m.intact.rank, m.intact.residual_df) == (12, 12, 12)
    assert m.intact.standard_errors[0] == pytest.approx(se)
    corner = next(item for item in m.losses if item.settings == {X: "-1", Y: "-1", LABEL: "A"})
    assert corner.one_run == corner.all_runs
    assert corner.all_runs.standard_errors[0] == pytest.approx(after_loss)


def test_real_labels_and_exact_midpoints_survive_ordering_and_spacing():
    axes = [
        {"factor_id": i, "low": "9007199254740992", "high": "9007199254740994", "step": "1"}
        for i in (X, Y, Z)
    ]
    body = _request(factors=axes, count=47, centers=5, placement="spaced", model="full_quadratic")
    preview = compare_designs(body, "v1")
    shuffled = compare_designs(body.model_copy(update={"seed": 3}), "v1")
    assert compare_designs(body, "v1") == preview
    assert shuffled.digest != preview.digest != compare_designs(body, "v2").digest
    assert len(preview.proposals) == 2
    for a, b in zip(preview.proposals, shuffled.proposals, strict=True):
        assert a.mixed is not None
        assert a.mixed.intact.rank == a.mixed.columns == 18
        assert a.runs != b.runs and a.mixed == b.mixed
        assert [i for i, r in enumerate(a.runs) if r.center] == [4, 14, 23, 32, 42]
        assert Counter(r.settings[LABEL] for r in a.runs if r.center) == {"A": 2, "B": 2, "C": 1}
        assert {r.settings[LABEL] for r in a.runs if not r.center} == {"A", "B", "C"}
        for run in a.runs:
            assert run.center == all(run.settings[i] == "9007199254740993" for i in (X, Y, Z))


def test_selected_interaction_includes_every_category_column():
    m = _sheet(axes=(X, Y), interaction_factor_ids=[X, LABEL]).mixed
    assert (m.columns, m.intact.rank) == (7, 7)
    assert m.intact.standard_errors[0] == pytest.approx(1)
    assert all(y.term != [Y, LABEL] for y in m.comparisons)


def test_catalog_requires_a_complete_crossing_and_permits_a_saturated_fit():
    assert not compare_designs(_request(count=5), "v1").proposals
    saturated = _sheet(count=6).mixed.intact
    assert saturated.target_estimable and saturated.residual_df == 0
    assert saturated.target_pointwise_power is None
    with pytest.raises(Refusal, match="center"):
        _sheet(model="full_quadratic")
    with pytest.raises(Refusal, match="center"):
        _sheet(centers=1, factors=[{"factor_id": X, "low": "1", "high": "4", "step": "1"}])


@pytest.mark.parametrize(
    ("mixed", "sizes"),
    [
        (False, {}),
        (False, {"effect": None}),
        (False, {"contrast_size": 2}),
        (False, {"effect": 1, "contrast_size": 2}),
        (True, {}),
        (True, {"contrast_size": None}),
        (True, {"effect": 1}),
        (True, {"effect": 1, "contrast_size": 2}),
    ],
)
def test_numeric_target_requires_the_size_for_its_design(mixed, sizes):
    request = _request(term=[X], pair=None, model="main_effects")
    body = request.model_dump(exclude={"contrast_size"})
    if not mixed:
        del body["categorical"]
    with pytest.raises(ValidationError, match="contrast_size" if mixed else "effect"):
        PlannerRequest.model_validate({**body, **sizes})


@pytest.mark.parametrize(
    "change",
    [
        {"response_id": W, "analysis_scale": "raw"},
        {"noise": 1e-101},
        {"contrast_size": 1e-101},
        {"contrast_size": 1e101},
        {"block_label": "A"},
        {"pair": None},
        {"pair": ["A", "A"]},
        {"pair": ["A", "Z"]},
        {"term": [X]},
        {"term": [LABEL, LABEL], "model": "full_quadratic"},
        {"term": [W]},
        {"levels": ["A", "A", "C"]},
        {"levels": [1, "B", "C"]},
        {"levels": list("ABCDEFG")},
        {"axes": (X, LABEL)},
        {"axes": ()},
        {"axes": (X, Y, Z, W, UUID(int=9))},
        {"axes": (X, Y), "interaction_factor_ids": [X, Y]},
    ],
)
def test_mixed_target_and_catalog_limits_are_closed(change):
    with pytest.raises(ValidationError):
        _request(**change)


def test_mixed_preview_refuses_existing_commitments():
    with pytest.raises(Refusal, match="initial design"):
        compare_designs(_request(), "v1", PlanningSnapshot(existing_count=1))
