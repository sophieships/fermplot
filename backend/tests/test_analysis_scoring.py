"""The analysis harness on hand-made results and runs."""

from __future__ import annotations

import json
import math
from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest
from scipy import stats

from scripts.analysis_scoring.columns import (
    CER,
    DRY_CELL_WEIGHT,
    ETHANOL,
    OUR,
    SAMPLED_VOLUME,
    VOLUME,
)
from scripts.analysis_scoring.corpus import CorpusRun, Readings
from scripts.analysis_scoring.quantities import QUANTITIES
from scripts.analysis_scoring.results import Interval, Measured, Quantity, Refused
from scripts.analysis_scoring.score import main
from scripts.analysis_scoring.scoring import (
    ALL_MODELS,
    RunResult,
    exit_status,
    parse_tolerances,
    render,
    score_rows,
    score_runs,
)
from tests.scientific_closure_fixtures import anaerobic_scoring_run

GROWTH = Quantity("growth", lambda run: None)
CEILING = Quantity("ceiling", lambda run: None, ceiling=0.5)
COVERAGE = Quantity("coverage", lambda run: None, coverage=True)
TOLERANCES = {"growth": {"median": 0.25, "p95": 1.0}}
BAND = {"coverage": {"minimum": 0.9, "maximum": 0.98}}
EVERY_ROW = {"median": 1, "p95": 1}
TRUTH_WINDOW_ROWS = [
    quantity
    for quantity in QUANTITIES
    if quantity.key in {"growth_rate_truth_window", "growth_rate_interval_coverage"}
]


def _results(model, errors, *, refused=0, quantity="growth"):
    """Results whose relative errors are exactly ``errors`` sixteenths."""
    measured = [
        RunResult(quantity, model, f"{model}-{index}", Measured(16.0 + error, 16.0))
        for index, error in enumerate(errors)
    ]
    refusals = [
        RunResult(quantity, model, f"{model}-refused-{index}", Refused("no_exponential_window"))
        for index in range(refused)
    ]
    return measured + refusals


def _intervals(model, covered, missed, *, withheld=0):
    """Coverage results: ``covered`` intervals holding the truth, ``missed`` not, ``withheld`` none."""
    inside = [
        RunResult("coverage", model, f"{model}-in-{index}", Interval(0.9, 1.1, 1.0))
        for index in range(covered)
    ]
    outside = [
        RunResult("coverage", model, f"{model}-out-{index}", Interval(0.9, 1.1, 1.2))
        for index in range(missed)
    ]
    refusals = [
        RunResult(
            "coverage", model, f"{model}-withheld-{index}", Refused("autocorrelated_residuals")
        )
        for index in range(withheld)
    ]
    return inside + outside + refusals


def _rows(results, document=TOLERANCES, quantities=(GROWTH,), minimum_runs=EVERY_ROW):
    tolerances = parse_tolerances({"minimum_runs": minimum_runs, **document}, quantities)
    return {(row.quantity, row.model): row for row in score_rows(results, quantities, tolerances)}


def _coverage(results, minimum_runs=EVERY_ROW):
    return _rows(results, BAND, (COVERAGE,), minimum_runs)


def _run(times, values, mu, window):
    truth = {"signatures": {"mu_max_fit_1_per_h": mu, "exponential_window_h": list(window)}}
    readings = Readings(tuple(times), tuple(values))
    return CorpusRun("run_1", "yeast", truth, {DRY_CELL_WEIGHT: readings})


def _truth_window_rows(run):
    return {result.quantity: result.outcome for result in score_runs([run], TRUTH_WINDOW_ROWS)}


def test_median_and_p95_are_nearest_rank_over_the_row():
    row = _rows(_results("yeast", range(1, 21)))[("growth", "yeast")]

    assert (row.n, row.refused) == (20, 0)
    assert row.median == 10 / 16
    assert row.p95 == 19 / 16
    assert row.maximum == 20 / 16


def test_a_row_passes_at_its_limits_and_breaches_just_past_them():
    results = _results("yeast", range(1, 21))

    at = _rows(results, {"growth": {"median": 10 / 16, "p95": 19 / 16}})
    past = _rows(results, {"growth": {"median": 10 / 16, "p95": 18 / 16}})

    assert at[("growth", "yeast")].passed
    assert not past[("growth", "yeast")].passed
    assert exit_status(list(at.values())) == 0
    assert exit_status(list(past.values())) == 1


def test_one_breaching_model_fails_its_row_and_the_exit_status_but_not_the_other_model():
    rows = _rows(_results("yeast", [0, 1]) + _results("ecoli", [0, 32]))

    assert rows[("growth", "yeast")].passed
    assert not rows[("growth", "ecoli")].passed
    assert rows[("growth", ALL_MODELS)].n == 4
    assert exit_status(list(rows.values())) == 1


def test_a_refused_run_ranks_above_every_measured_error():
    one = _rows(_results("yeast", [0] * 19, refused=1))[("growth", "yeast")]
    two = _rows(_results("yeast", [0] * 18, refused=2))[("growth", "yeast")]

    assert (one.n, one.refused, one.p95, one.maximum) == (20, 1, 0.0, 0.0)
    assert one.passed
    assert two.p95 == float("inf")
    assert two.median == 0.0
    assert not two.passed


def test_a_refused_run_alone_never_passes():
    row = _rows(_results("cho", [], refused=1))[("growth", "cho")]

    assert row.median == float("inf")
    assert row.maximum is None
    assert not row.passed


def test_an_override_applies_to_its_model_and_not_to_the_all_row():
    document = {
        "growth": {
            "median": 0.25,
            "p95": 1.0,
            "overrides": {"cho": {"median": 1.0, "p95": 2.0, "reason": "sparse VCD"}},
        }
    }

    rows = _rows(_results("cho", [8, 8]) + _results("yeast", [8, 8]), document)

    assert rows[("growth", "cho")].passed
    assert not rows[("growth", "yeast")].passed
    assert not rows[("growth", ALL_MODELS)].passed


def test_a_statistic_is_judged_only_on_a_row_with_enough_runs():
    results = _results("yeast", [0] * 9 + [32]) + _results("ecoli", [32] * 4)
    limits = {"median": 5, "p95": 10}

    rows = _rows(results, minimum_runs=limits)

    yeast, ecoli = rows[("growth", "yeast")], rows[("growth", "ecoli")]
    assert yeast.judged == {"median", "p95"}
    assert not yeast.passed
    assert _rows(results, minimum_runs={"median": 5, "p95": 11})[("growth", "yeast")].passed
    assert ecoli.judged == frozenset()
    assert ecoli.passed
    table = render(list(rows.values()), results)
    assert "too few runs" in table
    assert table.endswith("2 of 2 judged rows breach; 1 rows have too few runs to judge")


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ({"minimum_runs": EVERY_ROW}, "no limits for growth"),
        ({"growth": {"median": 0.1, "p95": 0.2}}, "no minimum_runs"),
        (
            {"minimum_runs": {"median": 0, "p95": 1}, "growth": {"median": 0.1, "p95": 0.2}},
            "median must be a positive whole number",
        ),
        (
            {"minimum_runs": EVERY_ROW, "growth": {"median": 0.1, "p95": 0.2}, "yield": {}},
            "unknown keys yield",
        ),
        ({"minimum_runs": EVERY_ROW, "growth": {"median": 0.1}}, "p95 must be a number"),
        (
            {"minimum_runs": EVERY_ROW, "growth": {"median": 0.1, "p95": True}},
            "p95 must be a number",
        ),
        (
            {"minimum_runs": EVERY_ROW, "growth": {"median": 0.1, "p95": 0.2, "reason": " "}},
            "reason must be nonempty text",
        ),
        (
            {"minimum_runs": EVERY_ROW, "growth": {"median": 0.0, "p95": 0.2}},
            "median must be positive",
        ),
        (
            {
                "minimum_runs": EVERY_ROW,
                "growth": {
                    "median": 0.1,
                    "p95": 0.2,
                    "overrides": {"cho": {"median": 1, "p95": 2}},
                },
            },
            "an override needs a reason",
        ),
        (
            {
                "minimum_runs": EVERY_ROW,
                "growth": {
                    "median": 0.1,
                    "p95": 0.2,
                    "overrides": {"cho": {"median": 1, "p95": 2, "reason": "  "}},
                },
            },
            "an override needs a reason",
        ),
    ],
)
def test_a_tolerance_document_is_refused_with_the_reason(document, message):
    with pytest.raises(ValueError, match=message):
        parse_tolerances(document, [GROWTH])


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ({}, "no limits for coverage"),
        ({"coverage": {"minimum": 0.9}}, "maximum must be a number"),
        ({"coverage": {"minimum": 0.9, "maximum": 1.5}}, r"maximum must be a share in \(0, 1\]"),
        ({"coverage": {"minimum": 0.0, "maximum": 0.98}}, "minimum must be a share"),
        ({"coverage": {"minimum": 0.98, "maximum": 0.9}}, "minimum 0.98 is above maximum 0.9"),
        (
            {"coverage": {"minimum": 0.9, "maximum": 0.98, "overrides": {}}},
            "unknown keys overrides",
        ),
    ],
)
def test_a_coverage_band_is_refused_with_the_reason(document, message):
    with pytest.raises(ValueError, match=message):
        parse_tolerances({"minimum_runs": EVERY_ROW, **document}, [COVERAGE])


@pytest.mark.parametrize(
    ("covered", "passed"),
    [(89, False), (90, True), (95, True), (98, True), (99, False), (100, False)],
)
def test_coverage_passes_from_90_to_98_percent_of_the_intervals_inclusive(covered, passed):
    row = _coverage(_intervals("yeast", covered, 100 - covered))[("coverage", ALL_MODELS)]

    assert (row.n, row.refused, row.covered, row.coverage) == (100, 0, covered, covered / 100)
    assert row.judged == {"coverage"}
    assert row.passed is passed


def test_a_run_without_an_interval_is_refused_and_left_out_of_the_maximum():
    results = _intervals("cho", 49, 1, withheld=2)

    row = _coverage(results)[("coverage", ALL_MODELS)]

    assert (row.n, row.refused, row.covered, row.coverage) == (52, 2, 49, 0.98)
    assert row.passed
    assert "coverage  cho  cho-withheld-0  autocorrelated_residuals" in render([row], results)


@pytest.mark.parametrize(("covered", "withheld"), [(49, 6), (0, 30)])
def test_withheld_intervals_count_against_the_minimum(covered, withheld):
    results = _intervals("cho", covered, 0 if covered == 0 else 1, withheld=withheld)

    row = _coverage(results)[("coverage", ALL_MODELS)]

    assert (row.refused, row.judged, row.passed) == (withheld, {"coverage"}, False)


def test_coverage_is_judged_on_a_row_with_the_p95_minimum_of_runs():
    minimum_runs = {"median": 5, "p95": 20}

    short = _coverage(_intervals("yeast", 18, 0, withheld=1), minimum_runs)
    enough = _coverage(_intervals("yeast", 20, 0), minimum_runs)

    too_few, judged = short[("coverage", ALL_MODELS)], enough[("coverage", ALL_MODELS)]
    assert (too_few.n, too_few.judged, too_few.passed) == (19, frozenset(), True)
    assert (judged.covered, judged.judged, judged.passed) == (20, {"coverage"}, False)
    assert render(list(short.values()), []).endswith(
        "all 0 judged rows pass; 1 rows have too few runs to judge"
    )


def test_only_the_all_row_of_coverage_is_judged():
    results = _intervals("yeast", 0, 30) + _intervals("cho", 30, 0)

    rows = _coverage(results)

    yeast, cho, every = (rows[("coverage", model)] for model in ("yeast", "cho", ALL_MODELS))
    assert (yeast.covered, yeast.judged, yeast.passed) == (0, frozenset(), True)
    assert (cho.covered, cho.judged, cho.passed) == (30, frozenset(), True)
    assert (every.coverage, every.judged, every.passed) == (0.5, {"coverage"}, False)
    table = render(list(rows.values()), results)
    cells = {
        line.split()[1]: line.split()[2:]
        for line in table.splitlines()
        if line.startswith("coverage")
    }
    assert cells["yeast"] == ["30", "0", "0", "0.00%", "-", "-"]
    assert cells[ALL_MODELS] == ["60", "0", "30", "50.00%", "90%", "to", "98%", "FAIL"]
    assert table.endswith("1 of 1 judged rows breach")


def test_the_interval_is_the_95_percent_interval_of_the_truth_window_rate():
    times = [float(hour) for hour in range(10)]
    values = [math.exp(0.3 * hour) * (1.01 if hour % 2 == 0 else 0.99) for hour in range(10)]
    fit = stats.linregress(times, np.log(values))

    near = _truth_window_rows(_run(times, values, 0.3, (0.0, 9.0)))
    far = _truth_window_rows(_run(times, values, 0.31, (0.0, 9.0)))

    rate, interval = near["growth_rate_truth_window"], near["growth_rate_interval_coverage"]
    assert (interval.low + interval.high) / 2 == pytest.approx(rate.value)
    assert (interval.high - interval.low) / 2 == pytest.approx(stats.t.ppf(0.975, 8) * fit.stderr)
    assert interval.covers
    assert not far["growth_rate_interval_coverage"].covers


def test_a_withheld_or_refused_rate_is_a_coverage_refusal_with_the_products_reason():
    times = [hour / 2 for hour in range(20)]
    curved = [math.exp(0.3 * hour + 0.02 * hour * hour) for hour in times]

    withheld = _truth_window_rows(_run(times, curved, 0.3, (0.0, 9.5)))
    short = _truth_window_rows(_run(times, curved, 0.3, (0.0, 0.5)))

    assert isinstance(withheld["growth_rate_truth_window"], Measured)
    assert withheld["growth_rate_interval_coverage"] == Refused("autocorrelated_residuals")
    assert short == {
        "growth_rate_truth_window": Refused("insufficient_rate_observations"),
        "growth_rate_interval_coverage": Refused("insufficient_rate_observations"),
    }


def test_net_formation_scores_inventory_change_plus_withdrawals_against_the_ledger():
    quantity = next(q for q in QUANTITIES if q.key == "net_formation")
    channels = {
        DRY_CELL_WEIGHT: Readings((0.0, 1.0), (2.0, 4.0)),
        VOLUME: Readings((0.0, 0.5, 1.0), (2.0, 1.75, 1.5)),
        SAMPLED_VOLUME: Readings((0.0, 0.5, 1.0), (0.0, 0.25, 0.5)),
    }
    truth = {
        "events": [{"event_type": "inoculation", "time_hours": 0.0}],
        "balance": {"species_ledger": {"biomass": {"formed_g": 5.5, "consumed_g": 2.0}}},
    }
    correct = CorpusRun("correct", "hand", truth, channels)
    wrong = replace(
        correct,
        name="wrong",
        channels={**channels, DRY_CELL_WEIGHT: Readings((0.0, 1.0), (2.0, 5.0))},
    )
    missing_volume = replace(
        correct, name="missing", channels={DRY_CELL_WEIGHT: channels[DRY_CELL_WEIGHT]}
    )
    limits = {quantity.key: {"median": 0.05, "p95": 0.12}}
    measured, inaccurate, refused = score_runs([correct, wrong, missing_volume], [quantity])

    assert measured.outcome == Measured(3.5, 3.5)
    assert inaccurate.outcome == Measured(5.25, 3.5)
    assert refused.outcome == Refused("no_volume_channel")
    assert _rows([measured], limits, (quantity,))[(quantity.key, ALL_MODELS)].passed
    assert not _rows([inaccurate], limits, (quantity,))[(quantity.key, ALL_MODELS)].passed


def test_growth_on_amounts_interval_covers_only_the_near_dilution_corrected_truth():
    quantity = next(q for q in QUANTITIES if q.key == "growth_rate_on_amounts_interval_coverage")
    times = (0.0, 0.5, 1.0, 1.5, 2.0)
    residuals = (0.01, -0.02, 0.02, -0.02, 0.01)
    values = [math.exp(0.3 * time + error) for time, error in zip(times, residuals, strict=True)]
    volume = Readings(times, tuple(math.exp(0.05 * time) for time in times))
    correct = _run(times, values, 0.3, (0.0, 2.0))
    wrong = _run(times, values, 0.45, (0.0, 2.0))
    near = replace(correct, channels={**correct.channels, VOLUME: volume})
    far = replace(wrong, channels={**wrong.channels, VOLUME: volume})

    covered, missed, refused = score_runs([near, far, correct], [quantity])

    interval = covered.outcome
    assert isinstance(interval, Interval)
    assert interval.truth == pytest.approx(0.35)
    assert interval.low == pytest.approx(0.30652, abs=1e-5)
    assert interval.high == pytest.approx(0.39348, abs=1e-5)
    assert interval.covers
    assert isinstance(missed.outcome, Interval)
    assert not missed.outcome.covers
    assert refused.outcome == Refused("no_volume_channel")


def test_a_bound_row_fails_on_one_value_above_its_ceiling_and_ignores_refusals():
    below = [RunResult("ceiling", "yeast", f"r{i}", Measured(0.25 + i / 16)) for i in range(4)]
    above = [RunResult("ceiling", "yeast", "high", Measured(0.75))]
    refused = [RunResult("ceiling", "yeast", "none", Refused("no_shared_interval"))]

    passing = _rows(below + refused, {}, (CEILING,))[("ceiling", "yeast")]
    failing = _rows(below + above, {}, (CEILING,))[("ceiling", "yeast")]
    empty = _rows(refused, {}, (CEILING,))[("ceiling", "yeast")]

    assert (passing.passed, passing.refused, passing.maximum) == (True, 1, 0.4375)
    assert not failing.passed
    assert not empty.passed


def test_a_truth_that_cannot_scale_an_error_names_the_run():
    results = [RunResult("growth", "yeast", "run_7", Measured(0.3, 0.0))]

    with pytest.raises(ValueError, match="run_7: growth"):
        _rows(results)


def test_runs_without_anything_to_score_are_left_out_and_a_non_finite_value_is_refused():
    run = CorpusRun("run_1", "yeast", {}, {})
    infinite = Quantity("infinite", lambda run: Measured(float("inf"), 0.2))

    results = score_runs([run], [GROWTH, infinite])

    assert [(result.quantity, result.outcome) for result in results] == [
        ("infinite", Refused("non_finite_value"))
    ]


def test_the_table_shows_a_refused_rank_and_lists_each_refused_run_with_its_reason():
    results = _results("cho", [0], refused=1)
    rows = list(_rows(results).values())

    table = render(rows, results)

    assert "refused" in table.splitlines()[1]
    assert "growth  cho  cho-refused-0  no_exponential_window" in table
    assert table.endswith("2 of 2 judged rows breach")


def test_an_unreadable_corpus_exits_with_status_two(tmp_path, capsys):
    assert main([str(tmp_path)]) == 2
    assert "holds no *.truth.json files" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("truth", "message"),
    [("{", "run_1.truth.json: Expecting"), ("{}", "run_1.truth.json: no 'model_key'")],
)
def test_an_unreadable_truth_exits_with_status_two_naming_the_file(
    tmp_path, capsys, truth, message
):
    (tmp_path / "run_1.csv").write_text("Time (h)\n0\n")
    (tmp_path / "run_1.truth.json").write_text(truth)

    assert main([str(tmp_path)]) == 2
    assert message in capsys.readouterr().err


def _closure_rows(run):
    rows = [quantity for quantity in QUANTITIES if quantity.key.endswith("_closure")]
    return {result.quantity: result.outcome for result in score_runs([run], rows)}


def test_closure_rows_score_truth_for_the_pools_the_spec_reads():
    scored = _closure_rows(anaerobic_scoring_run())

    assert scored.keys() == {"carbon_closure", "electron_closure"}
    assert scored["carbon_closure"].value == pytest.approx(5.9 / 6.0, abs=5e-7)
    assert scored["electron_closure"].value == pytest.approx(23.7 / 24.0, abs=5e-7)
    assert scored["carbon_closure"].truth == pytest.approx(5.9 / 6.0)
    assert scored["electron_closure"].truth == pytest.approx(23.7 / 24.0)


def test_closure_rows_count_an_assayed_pool_under_its_product_alias():
    run = anaerobic_scoring_run()
    truth = deepcopy(run.truth)
    ledger = truth["balance"]["element_closure"]
    for element in ("carbon", "electrons"):
        pools = ledger[element]["pools"]
        pools["other_protein"] = pools.pop("product")
        pools["product"] = pools.pop("ethanol")
    run = replace(
        run,
        model_key="yeast_ethanol",
        truth=truth,
        channels={**run.channels, "Product Concentration (g/L)": run.channels[ETHANOL]},
    )

    scored = _closure_rows(run)

    assert scored["carbon_closure"].truth == pytest.approx(5.9 / 6.0)
    assert scored["electron_closure"].truth == pytest.approx(23.7 / 24.0)


def test_a_run_with_no_off_gas_columns_is_refused_as_a_partial_closure():
    run = anaerobic_scoring_run()
    channels = {
        column: readings for column, readings in run.channels.items() if column not in {CER, OUR}
    }
    scored = _closure_rows(replace(run, channels=channels))

    assert scored == {
        "carbon_closure": Refused("partial_coverage"),
        "electron_closure": Refused("partial_coverage"),
    }


def test_review_grades_scope_units_and_refusals_apart_from_simulated_truth():
    from scripts.analysis_scoring.review import Answer, Reference, grade

    expected = Answer(
        contributors={"r1", "r2", "r3"},
        exclusions={},
        basis="independent_unit",
        unit="g/L",
        count=2,
        value=7.5,
    )
    key = Reference(expected=expected, window="supplied", truth=10)
    result = grade(key, expected)
    assert result.errors == []
    assert result.truth_relative_error == 0.25
    for field, wrong in (("unit", "mg/L"), ("contributors", {"r1", "r3"}), ("value", 9.0)):
        assert grade(key, expected.model_copy(update={field: wrong})).errors == [field]
    for reason in ("responses_not_current", "undeclared_replicates"):
        refusal = Answer(
            contributors=set(),
            exclusions={"r3": reason},
            basis="independent_unit",
            unit=None,
            count=0,
            refusal=reason,
        )
        blocked = Reference(expected=refusal, window="none")
        assert not grade(blocked, refusal).errors
        assert "refusal" in grade(blocked, expected).errors


def test_review_rejects_zero_truth_but_grades_zero_answers(tmp_path, monkeypatch, capsys):
    from scripts.analysis_scoring.review import main as review

    key, answers = tmp_path / "key.json", tmp_path / "answers.json"
    expected = {
        "contributors": ["r1"],
        "exclusions": {},
        "basis": "run",
        "unit": "g/L",
        "count": 1,
        "value": 0,
    }
    task = {"expected": expected, "window": "none", "truth": 0}
    monkeypatch.setattr("sys.argv", ["review", str(key), str(answers)])
    key.write_text(json.dumps({"A": task}))
    with pytest.raises(SystemExit) as error:
        review()
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert "key.json" in message and "nonzero truth" in message

    task["truth"] = 2
    key.write_text(json.dumps({"A": task}))
    answers.write_text(json.dumps({"A": expected}))
    assert review() == 0
    assert json.loads(capsys.readouterr().out)["A"]["truth_relative_error"] == 1
