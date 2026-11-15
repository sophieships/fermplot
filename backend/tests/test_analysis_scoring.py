"""Scoring arithmetic of the analysis harness on hand-made results."""

from __future__ import annotations

import pytest

from scripts.analysis_scoring.corpus import CorpusRun
from scripts.analysis_scoring.quantities import Measured, Quantity, Refused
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

GROWTH = Quantity("growth", lambda run: None)
CEILING = Quantity("ceiling", lambda run: None, ceiling=0.5)
TOLERANCES = {"growth": {"median": 0.25, "p95": 1.0}}
EVERY_ROW = {"median": 1, "p95": 1}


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


def _rows(results, document=TOLERANCES, quantities=(GROWTH,), minimum_runs=EVERY_ROW):
    tolerances = parse_tolerances(
        {"minimum_runs": minimum_runs, **document},
        [q.key for q in quantities if q.ceiling is None],
    )
    return {(row.quantity, row.model): row for row in score_rows(results, quantities, tolerances)}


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
        parse_tolerances(document, ["growth"])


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
