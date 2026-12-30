"""Runs become study units by their design declarations, and only current values feed a fit."""

import math
from itertools import combinations
from uuid import uuid4

import pytest

from app.core.response_objective import ResponseObjective
from app.services.effects.fit import cell_means as study_effects_cell_means
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.model import (
    INDEPENDENT_MODEL_VERSION,
    fit_study_effects,
)
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.effects.retained import read as study_effects_read
from app.services.effects.retained.prepared_design import ActiveFactor, prepare_effects_design
from app.services.effects.retained.read import study_effects
from app.services.experiment_refusals import ExperimentRefused
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies

DOSE = ActiveFactor(uuid4(), "Dose", 1)
A, B = ActiveFactor(uuid4(), "A", 1), ActiveFactor(uuid4(), "B", 1)
BLOCKED = [("1", "1"), ("1", "2"), ("2", "1"), ("2", "2"), ("1", "1")]
VALUES = (10.0, 14.0, 11.0, 15.5, 10.4)


@pytest.fixture
def titer(prepared_studies):
    return prepared_studies.response("Titer")


@pytest.fixture
def blocked(prepared_studies, titer):
    return [
        prepared_studies.run({titer.id: value}, {DOSE.id: dose}, block_label=block)
        for (block, dose), value in zip(BLOCKED, VALUES, strict=True)
    ]


def _entry(prepared_studies, titer, runs, factors=(DOSE,), scale=Scale.RAW):
    study = prepared_studies.study([titer], runs)
    read, _, _ = study_effects(
        study, factors, {titer.id: prepared_studies.scale(scale)}, EFFECTS_PLAN
    )
    (entry,) = read.responses
    return entry


def _fitted(prepared_studies, titer, runs, factors=(DOSE,)):
    entry = _entry(prepared_studies, titer, runs, factors)
    assert entry.outcome == "fitted", entry.refusal or entry.withheld
    return entry


def test_runs_that_are_not_units_are_counted_by_reason_and_never_reach_the_fit(
    prepared_studies, titer, blocked
):
    def stale(**declarations):
        return prepared_studies.run(
            {titer.id: 99.0}, {DOSE.id: "1"}, freshness="stale", **declarations
        )

    outside = [
        stale(membership="reference"),
        stale(archived=True),
        stale(planned=False),
        stale(sample_role="blank"),
        stale(sample_role="unclassified"),
        stale(design_role="validation"),
    ]

    entry = _fitted(prepared_studies, titer, [*outside, *blocked])

    assert entry.exclusions == {
        "reference": 1,
        "archived": 1,
        "unplanned": 1,
        "blank": 1,
        "unclassified": 1,
        "validation": 1,
    }
    fitted = {run_id for unit in entry.fit.units for run_id in unit.run_ids}
    assert fitted == {run.id for run in blocked}


def test_an_independent_design_unit_is_one_unit_with_one_value(prepared_studies, titer, blocked):
    entry = _fitted(prepared_studies, titer, blocked)

    units = {unit.unit_id: (unit.run_ids, unit.value_count) for unit in entry.fit.units}
    assert units == {str(run.unit.id): ([run.id], 1) for run in blocked}


def test_design_units_sharing_a_replicate_group_are_one_unit_of_their_mean(
    prepared_studies, titer, blocked
):
    replicates = [
        prepared_studies.run(
            {titer.id: value}, {DOSE.id: "1"}, replicate_kind="grouped", replicate_group="G"
        ).model_copy(update={"name": name})
        for value, name in ((10.0, "Flask 1a"), (10.8, "Flask 1b"))
    ]

    grouped = _fitted(prepared_studies, titer, [*blocked[:4], *replicates])
    single = _fitted(prepared_studies, titer, blocked)

    (unit,) = [unit for unit in grouped.fit.units if unit.value_count == 2]
    assert (unit.unit_id, unit.unit_name) == min((str(run.unit.id), run.name) for run in replicates)
    assert unit.run_ids == sorted(run.id for run in replicates)
    assert unit.response == pytest.approx(10.4)
    assert grouped.fit.residual_sd == pytest.approx(single.fit.residual_sd)


@pytest.mark.parametrize("second", [{"block_label": "2"}, {"dose": "2"}], ids=["block", "level"])
def test_a_replicate_group_that_disagrees_refuses_naming_the_group(
    prepared_studies, titer, blocked, second
):
    def member(dose="1", **declarations):
        return prepared_studies.run(
            {titer.id: 10.0},
            {DOSE.id: dose},
            replicate_kind="grouped",
            replicate_group="Flask 7",
            **declarations,
        )

    entry = _entry(prepared_studies, titer, [*blocked, member(), member(**second)])

    assert entry.outcome == "refused"
    assert (entry.refusal.reason, entry.refusal.replicate_group) == (
        "replicate_group_inconsistent",
        "Flask 7",
    )
    assert entry.inputs_digest is None


@pytest.mark.parametrize("kind", ["unspecified", "grouped"])
def test_a_unit_without_a_declared_replicate_structure_refuses_the_fit(
    prepared_studies, titer, blocked, kind
):
    undeclared = prepared_studies.run(
        {titer.id: 12.0}, {DOSE.id: "2"}, replicate_kind=kind
    ).model_copy(update={"name": "Flask 9"})

    entry = _entry(prepared_studies, titer, [*blocked, undeclared])

    assert entry.outcome == "refused"
    assert (entry.refusal.reason, entry.refusal.unit_id, entry.refusal.unit_name) == (
        "undeclared_replicates",
        str(undeclared.unit.id),
        "Flask 9",
    )
    assert entry.inputs_digest is not None


def test_levels_are_planned_values_of_the_active_factors_with_numbers_normalised(
    prepared_studies, titer
):
    retired = uuid4()
    runs = [
        prepared_studies.run(
            {titer.id: value},
            {DOSE.id: dose, retired: str(index)},
            block_label=block,
            recorded={DOSE.id: "7"},
        )
        for index, ((block, _), dose, value) in enumerate(
            zip(BLOCKED, ["1.0", "2", "1", "2.000", "1.00"], VALUES, strict=True)
        )
    ]

    entry = _fitted(prepared_studies, titer, runs)

    assert entry.fit.factors == ["Dose"]
    assert [(cell.levels, cell.units) for cell in entry.fit.cells] == [(["1"], 3), (["2"], 2)]


def test_a_unit_missing_a_planned_level_is_left_out(prepared_studies, titer, blocked):
    missing = prepared_studies.run({titer.id: 12.0}, {}, block_label="2")

    entry = _fitted(prepared_studies, titer, [*blocked, missing])

    assert entry.exclusions == {"levels_missing": 1}
    assert len(entry.fit.units) == len(blocked)


def _square(prepared_studies, titer, *extra):
    corners = [("1", "1"), ("1", "3"), ("3", "1"), ("3", "3")] * 2
    values = (4.0, 6.1, 5.2, 9.0, 4.3, 5.8, 5.1, 9.4)
    return [
        prepared_studies.run({titer.id: value}, {A.id: a, B.id: b})
        for (a, b), value in zip(corners, values, strict=True)
    ] + [
        prepared_studies.run({titer.id: 6.0}, {A.id: a, B.id: b}, design_role=role)
        for a, b, role in extra
    ]


def test_a_centre_point_on_the_grid_is_an_ordinary_cell(prepared_studies, titer):
    runs = _square(prepared_studies, titer, ("3", "3", "center_point"))

    entry = _fitted(prepared_studies, titer, runs, (A, B))

    assert entry.exclusions == {}
    assert next(cell.units for cell in entry.fit.cells if cell.levels == ["3", "3"]) == 3


def test_a_centre_point_off_the_grid_is_left_out(prepared_studies, titer):
    runs = _square(prepared_studies, titer, ("2", "2", "center_point"))

    entry = _fitted(prepared_studies, titer, runs, (A, B))

    assert entry.exclusions == {"centre_point_off_grid": 1}
    assert len(entry.fit.units) == 8


def test_a_factorial_unit_off_the_grid_stays_in_even_when_its_levels_are_confounded(
    prepared_studies, titer
):
    runs = _square(prepared_studies, titer, ("2", "2", "factorial"))

    entry = _entry(prepared_studies, titer, runs, (A, B))

    assert (entry.outcome, entry.refusal.reason, entry.refusal.factors) == (
        "refused",
        "rank_deficient",
        ["B"],
    )


def test_the_read_marks_cells_without_fitted_units(prepared_studies, titer):
    c = ActiveFactor(uuid4(), "C", 1)
    runs = [
        prepared_studies.run({titer.id: value}, {A.id: a, B.id: b, c.id: level})
        for a, b, level in (("1", "1", "1"), ("1", "2", "2"), ("2", "1", "2"), ("2", "2", "1"))
        for value in (4.0, 6.0)
    ]

    fit = _fitted(prepared_studies, titer, runs, (A, B, c)).fit

    assert fit.screening
    assert {tuple(cell.levels) for cell in fit.cells if not cell.run} == {
        ("1", "1", "2"),
        ("1", "2", "1"),
        ("2", "1", "1"),
        ("2", "2", "2"),
    }


def test_the_block_is_the_design_units_block_label(prepared_studies, titer, blocked):
    entry = _fitted(prepared_studies, titer, blocked)

    block = next(effect for effect in entry.fit.effects if effect.factor is None)
    assert (block.level, block.reference) == ("2", "1")


@pytest.mark.reference
@pytest.mark.reference
def test_unrepresentable_ratio_between_nonreference_blocks_refuses_the_fit(prepared_studies, titer):
    runs = [
        prepared_studies.run({titer.id: value}, {DOSE.id: dose}, block_label=block)
        for block, value in (("0", 1), ("1", 1e-160), ("2", 1e160))
        for dose in ("0", "1")
    ]
    entry = _entry(prepared_studies, titer, runs, scale=Scale.LOG)
    assert (entry.refusal.reason, entry.refusal.unit_id) == ("non_finite_response", None)


def test_confirmation_sizes_count_current_values_in_each_nonempty_unit(
    prepared_studies, titer, blocked
):
    confirmations = [
        prepared_studies.run(
            {titer.id: value},
            {DOSE.id: "1"},
            design_role="validation",
            replicate_kind="grouped",
            replicate_group=name,
        )
        for name, value in (("A", 9), ("A", 11), ("A", None), ("B", 12), ("B", None), ("C", None))
    ]
    [group] = _fitted(prepared_studies, titer, [*blocked, *confirmations]).fit.confirmations
    assert (group.m, group.units, group.observed_runs_per_unit) == (3, 2, (1, 2))
    assert group.mean == 11


@pytest.mark.parametrize(("freshness", "value"), [("stale", 10.0), ("current", None)])
def test_current_zero_keeps_its_verdict_when_another_block_has_no_current_value(
    prepared_studies, titer, freshness, value
):
    fitted = [
        prepared_studies.run({titer.id: y}, {DOSE.id: dose}, block_label=block)
        for (block, dose), y in zip(BLOCKED, (-0.1, 4.0, 10.0, 14.0, 0.1), strict=True)
    ]
    zero = prepared_studies.run(
        {titer.id: 0.0}, {DOSE.id: "1"}, block_label="1", design_role="validation"
    )
    other = prepared_studies.run(
        {titer.id: value},
        {DOSE.id: "1"},
        block_label="2",
        design_role="validation",
        freshness=freshness,
    )

    groups = _fitted(prepared_studies, titer, [*fitted, zero, other]).fit.confirmations
    group, pending = sorted(groups, key=lambda item: item.block or "")

    assert group.inside is True
    assert group.block == "1"
    assert group.prediction.estimate == pytest.approx(0.0)
    assert (group.m, group.units, group.mean) == (1, 1, 0.0)
    assert group.observed_runs_per_unit == (1, 1)
    assert [(run.run_id, run.value) for run in group.runs] == [(zero.id, 0.0)]
    assert (pending.block, pending.m, pending.reason) == ("2", 0, "no_current_values")
    assert pending.inside is None
    assert pending.observed_runs_per_unit is None
    assert [(run.run_id, run.value) for run in pending.runs] == [(other.id, None)]


def test_a_unit_whose_current_outcome_has_no_value_is_left_out(prepared_studies, titer, blocked):
    absent = prepared_studies.run({titer.id: None}, {DOSE.id: "2"}, block_label="1")

    entry = _fitted(prepared_studies, titer, [*blocked, absent])

    (left,) = entry.fit.left_out
    assert (left.unit_id, left.unit_name, left.run_ids, left.reason) == (
        str(absent.unit.id),
        absent.name,
        [absent.id],
        "missing_response",
    )


@pytest.mark.parametrize("freshness", ["stale", "uncomputed", "unavailable"])
def test_one_value_that_is_not_current_withholds_the_fit(
    prepared_studies, titer, blocked, freshness
):
    late = prepared_studies.run({titer.id: 12.0}, {DOSE.id: "2"}, freshness=freshness)

    entry = _entry(prepared_studies, titer, [*blocked, late])

    assert (entry.outcome, entry.withheld, entry.fit) == ("withheld", "responses_not_current", None)
    assert entry.inputs_digest is not None


def test_a_study_with_no_current_value_is_withheld(prepared_studies, titer):
    runs = [
        prepared_studies.run({titer.id: None}, {DOSE.id: dose}, block_label=block)
        for block, dose in BLOCKED
    ]

    assert _entry(prepared_studies, titer, runs).withheld == "no_current_values"


def test_a_study_with_no_active_factor_refuses(prepared_studies, titer, blocked):
    assert _entry(prepared_studies, titer, blocked, ()).refusal.reason == "no_factors"


def test_f_is_null_when_the_residual_is_exactly_zero(prepared_studies, titer):
    runs = [
        prepared_studies.run({titer.id: 3.0}, {DOSE.id: dose}, block_label=None)
        for dose in ("1", "1", "2", "2")
    ]

    entry = _fitted(prepared_studies, titer, runs)

    assert entry.fit.residual_sum_of_squares == 0
    assert [term.f_statistic for term in entry.fit.terms] == [None]
    assert entry.model_dump(mode="json")["fit"]["terms"][0]["f_statistic"] is None


@pytest.fixture
def outlier_read(prepared_studies, titer):
    def read(value, spread=0.0):
        runs = [
            prepared_studies.run({titer.id: response}, {DOSE.id: dose}, block_label=None)
            for dose, response in zip(
                ("1", "1", "2", "2", "1"), (10.0, 10.0 + spread, 20.0, 20.0, value), strict=True
            )
        ]
        entry = _fitted(prepared_studies, titer, runs)
        return entry.model_dump(mode="json")["fit"]["outlier_test"], runs[-1].name

    return read


@pytest.mark.parametrize("value", [10.0001, 10.01, 11.0])
def test_the_outlier_test_is_unavailable_when_removing_a_unit_leaves_an_exact_fit(
    outlier_read, value
):
    test, _ = outlier_read(value)

    assert test == {"kind": "unavailable", "reason": "exact_fit_without_one_unit"}


def test_a_small_leave_one_out_residual_respects_the_zero_variance_floor(outlier_read):
    below_floor, _ = outlier_read(11.0, 1e-10)
    assert below_floor == {"kind": "unavailable", "reason": "exact_fit_without_one_unit"}

    test, run_name = outlier_read(11.0, 1e-6)
    assert test["unit_name"] == run_name
    assert test["studentized_residual"] == pytest.approx(1.632993e6, rel=1e-4)
    assert 0 < test["p_value"] < test["adjusted_p_value"]
    assert test["flagged"]


def test_each_selected_response_gets_its_own_entry_beside_the_active_count(prepared_studies):
    titer, acetate = prepared_studies.response("Titer"), prepared_studies.response("Acetate")
    runs = [
        prepared_studies.run(
            {titer.id: value, acetate.id: value / 10}, {DOSE.id: dose}, block_label=block
        )
        for (block, dose), value in zip(BLOCKED, VALUES, strict=True)
    ]
    study = prepared_studies.study([titer, acetate], runs)

    read, _, _ = study_effects(study, (DOSE,), prepared_studies.raw(study), EFFECTS_PLAN)

    assert (read.record_revision, read.context_revision, read.active_responses) == ("3", "2", 2)
    assert [(entry.label, entry.scale, entry.outcome) for entry in read.responses] == [
        ("Titer", "raw", "fitted"),
        ("Acetate", "raw", "fitted"),
    ]
    assert read.responses[0].inputs_digest != read.responses[1].inputs_digest


def test_a_fittable_twenty_factor_grid_is_refused_before_the_first_prediction(
    prepared_studies, titer, monkeypatch
):
    factors = [ActiveFactor(uuid4(), f"Factor {index}", 1) for index in range(20)]
    corners = [(), (), *((i,) for i in range(20)), *combinations(range(20), 2)]
    runs = [
        prepared_studies.run(
            {titer.id: 10.0},
            {factor.id: "1" if i in corner else "0" for i, factor in enumerate(factors)},
        )
        for corner in corners
    ]

    def unexpected_prediction(*_):
        pytest.fail("the oversized grid reached its first prediction")

    monkeypatch.setattr(EffectsOLS, "marginal_interval", unexpected_prediction)
    study = prepared_studies.study([titer], runs)
    with pytest.raises(ExperimentRefused) as refused:
        study_effects(study, factors, prepared_studies.raw(study), EFFECTS_PLAN)

    assert (refused.value.status, refused.value.code) == (413, "prepared_payload_too_large")


def test_fitted_responses_share_one_cell_budget(prepared_studies, monkeypatch):
    titer, acetate = prepared_studies.response("Titer"), prepared_studies.response("Acetate")
    runs = [
        prepared_studies.run({titer.id: value, acetate.id: value / 10}, {DOSE.id: dose})
        for dose, value in (("1", 8.0), ("1", 12.0), ("2", 12.0), ("2", 16.0))
    ]
    study = prepared_studies.study([titer, acetate], runs)
    cell_mean = study_effects_cell_means.CellMean
    predicted = []

    def record_prediction(*args):
        cell = cell_mean(*args)
        predicted.append(cell.levels)
        return cell

    monkeypatch.setattr(study_effects_cell_means, "CellMean", record_prediction)
    monkeypatch.setattr(study_effects_read, "PREPARED_BYTES", 270)
    with pytest.raises(ExperimentRefused) as refused:
        study_effects(study, (DOSE,), prepared_studies.raw(study), EFFECTS_PLAN)

    assert (refused.value.status, refused.value.code) == (413, "prepared_payload_too_large")
    assert predicted == [("1",), ("2",)]


def test_a_small_grid_reports_cell_and_effect_intervals(prepared_studies, titer):
    runs = [
        prepared_studies.run({titer.id: value}, {DOSE.id: dose})
        for dose, value in (("1", 8.0), ("1", 12.0), ("2", 12.0), ("2", 16.0))
    ]
    fit = _fitted(prepared_studies, titer, runs).fit
    t_critical = 4.3026527297
    cell_half_width = t_critical * 2
    effect_half_width = t_critical * math.sqrt(8)

    assert (fit.test_level, fit.power) == (0.05, 0.80)
    assert [(cell.levels, cell.units, cell.run) for cell in fit.cells] == [
        (["1"], 2, True),
        (["2"], 2, True),
    ]
    for cell, mean in zip(fit.cells, (10.0, 14.0), strict=True):
        assert (cell.estimate, cell.low, cell.high) == pytest.approx(
            (mean, mean - cell_half_width, mean + cell_half_width)
        )
    (effect,) = fit.effects
    assert (effect.estimate, effect.low, effect.high) == pytest.approx(
        (4.0, 4.0 - effect_half_width, 4.0 + effect_half_width)
    )
    assert effect.resolution_threshold == pytest.approx(effect_half_width)


def test_an_incomplete_cohort_is_refused(prepared_studies, titer, blocked):
    study = prepared_studies.study([titer], blocked, cohort_complete=False)
    raw = prepared_studies.raw(study)
    with pytest.raises(ExperimentRefused) as refused:
        study_effects(study, (DOSE,), raw, EFFECTS_PLAN)

    assert refused.value.code == "prepared_cohort_incomplete"


def _digest(prepared_studies, titer, runs, factors=(DOSE,)):
    return _entry(prepared_studies, titer, runs, factors).inputs_digest


def test_the_digest_ignores_run_order(prepared_studies, titer, blocked):
    assert _digest(prepared_studies, titer, blocked) == _digest(
        prepared_studies, titer, blocked[::-1]
    )


def _relevelled(run):
    (condition,) = run.unit.conditions
    unit = run.unit.model_copy(
        update={
            "conditions": [condition.model_copy(update={"value_numeric": "3"})],
        }
    )
    return run.model_copy(update={"unit": unit})


def _recomputed(run):
    (cell,) = run.cells
    return run.model_copy(
        update={"cells": [cell.model_copy(update={"analysis_result_id": uuid4()})]}
    )


@pytest.mark.parametrize("change", [_relevelled, _recomputed], ids=["level", "result"])
def test_the_digest_names_each_units_levels_and_results(prepared_studies, titer, blocked, change):
    changed = [change(blocked[0]), *blocked[1:]]

    assert _digest(prepared_studies, titer, changed) != _digest(prepared_studies, titer, blocked)


def test_the_digest_names_the_factor_versions(prepared_studies, titer, blocked):
    revised = ActiveFactor(DOSE.id, DOSE.name, DOSE.version + 1)

    assert _digest(prepared_studies, titer, blocked, (revised,)) != _digest(
        prepared_studies, titer, blocked
    )


def test_the_digest_names_the_model_version(prepared_studies, titer, blocked, monkeypatch):
    before = _digest(prepared_studies, titer, blocked)
    monkeypatch.setattr(
        study_effects_read, "INDEPENDENT_MODEL_VERSION", INDEPENDENT_MODEL_VERSION + 1
    )

    assert _digest(prepared_studies, titer, blocked) != before


def test_a_log_response_is_fitted_on_logs_and_its_effects_are_ratios(
    prepared_studies, titer, blocked
):
    entry = _entry(prepared_studies, titer, blocked, scale=Scale.LOG)

    assert (entry.outcome, entry.scale, entry.fit.scale) == ("fitted", "log", "log")
    expected = fit_study_effects(
        [
            StudyUnit(str(run.unit.id), block, {"Dose": dose}, [value], True)
            for run, (block, dose), value in zip(blocked, BLOCKED, VALUES, strict=True)
        ],
        ("Dose",),
        Scale.LOG,
        test_level=0.05,
        power=0.80,
    )
    (dose,) = [effect for effect in entry.fit.effects if effect.factor == "Dose"]
    assert isinstance(expected, StudyEffects)
    (pure,) = [effect for effect in expected.effects if effect.factor == "Dose"]
    assert (dose.estimate, dose.low, dose.high) == (pure.estimate, pure.low, pure.high)
    logs = {unit.run_ids[0]: unit.response for unit in entry.fit.units}
    assert logs == {run.id: math.log(value) for run, value in zip(blocked, VALUES, strict=True)}
    assert entry.inputs_digest != _digest(prepared_studies, titer, blocked)


def test_a_log_response_with_a_non_positive_value_is_refused(prepared_studies, titer, blocked):
    zero = prepared_studies.run({titer.id: 0.0}, {DOSE.id: "1"}, block_label="2").model_copy(
        update={"name": "Flask 0"}
    )

    entry = _entry(prepared_studies, titer, [*blocked, zero], scale=Scale.LOG)

    assert (entry.outcome, entry.refusal.reason) == ("refused", "non_positive_response")
    assert (entry.refusal.unit_id, entry.refusal.unit_name) == (str(zero.unit.id), "Flask 0")


@pytest.mark.parametrize(
    ("declarations", "split"),
    [
        ({}, True),
        ({"archived": True}, True),
        ({"design_role": "validation"}, False),
        ({"sample_role": "blank"}, False),
        ({"archived": True, "design_role": "validation"}, False),
    ],
    ids=["executed", "archived", "validation", "blank", "archived validation"],
)
def test_a_whole_plot_label_counts_only_on_a_unit_of_the_design(
    prepared_studies, titer, blocked, declarations, split
):
    labeled = prepared_studies.run(
        {titer.id: 10.0}, {DOSE.id: "1"}, whole_plot_label="P1", **declarations
    )
    assert not prepare_effects_design(blocked, [DOSE], {}, None, {}).split_plot
    assert prepare_effects_design([*blocked, labeled], [DOSE], {}, None, {}).split_plot is split


@pytest.mark.parametrize(
    ("objective", "kind", "label", "available"),
    [
        ("maximize", "numeric", None, True),
        ("descriptive", "numeric", None, False),
        ("maximize", "categorical", None, False),
        ("maximize", "numeric", "P", False),
    ],
    ids=["numeric", "no objective", "categorical", "split plot"],
)
def test_equipment_needs_an_objective_and_an_independent_numeric_fit(
    prepared_studies, titer, objective, kind, label, available
):
    titer = titer.model_copy(update={"objective": ResponseObjective(objective)})
    factor = ActiveFactor(uuid4(), "Dose", 1, kind)
    runs = [
        prepared_studies.run(
            {titer.id: value},
            {factor.id: dose},
            whole_plot_label=label and f"{label}{index}",
        )
        for index, (dose, value) in enumerate((("1", 4.0), ("1", 6.0), ("2", 7.0), ("2", 9.0)))
    ]
    study = prepared_studies.study([titer], runs)
    read, _, _ = study_effects(
        study, (factor,), {titer.id: prepared_studies.scale(Scale.RAW)}, EFFECTS_PLAN
    )
    assert (titer.id in read.equipment) is available
