import ast
import json
from collections import Counter
from pathlib import Path

import pytest

from scripts.test_audit.mutation.analyze import load_mutants, load_results, pseudo_report
from scripts.test_audit.mutation.plan import ablation_plan, load_line_tests, pseudo_plan, write_plan

pytest_plugins = ["pytester"]

BACKEND = Path(__file__).resolve().parents[1]
PLUGIN = "scripts.test_audit.mutation.plugin"

CALC = """
def add(a, b):
    return a + b


def unchecked(values):
    total = 0
    for value in values:
        total += value
    return total


def spin(n):
    i = 0
    while i < n:
        i += 1
    return i


class Base:
    def size(self):
        return 10


class Child(Base):
    def size(self):
        return super().size() + 1
"""

TESTS = """
import pytest

import calc


@pytest.fixture
def child_size():
    return calc.Child().size()


def test_add():
    assert calc.add(2, 3) == 5


def test_unchecked_runs():
    calc.unchecked([1, 2, 3])


def test_spin():
    assert calc.spin(3) == 3


def test_child_size(child_size):
    assert child_size == 11


@pytest.mark.parametrize("value", [1, 2])
def test_add_twice(value):
    assert calc.add(value, value) == 2 * value


def test_restored():
    assert calc.add(1, 1) == 2
    assert calc.spin(2) == 2
"""

EXTRA = """
import pytest

import calc

calls = []


@pytest.fixture
def breaks_after_first_use():
    calls.append(1)
    if len(calls) > 1:
        raise RuntimeError("setup broke for a reason unrelated to the mutant")


def test_setup_breaks(breaks_after_first_use):
    assert calc.add(2, 3) == 5


def test_skips_on_a_wrong_sum():
    if calc.add(1, 1) != 2:
        pytest.skip("sum is off")


def test_xfails_on_a_wrong_sum():
    if calc.add(1, 1) != 2:
        pytest.xfail("sum is off")
"""

COVERAGE = {
    "add": ["test_add", "test_add_twice[1]", "test_add_twice[2]", "test_restored"],
    "unchecked": ["test_unchecked_runs"],
    "spin": ["test_spin", "test_restored"],
    "Base.size": ["test_child_size"],
    "Child.size": ["test_child_size"],
}


@pytest.fixture
def project(pytester, monkeypatch):
    """A synthetic module, its tests, and a ``line-tests.json`` for them."""
    pytester.makepyfile(calc=CALC, test_calc=TESTS)
    pytester.syspathinsert()
    tests = sorted({f"test_calc.py::{t}" for names in COVERAGE.values() for t in names})
    index = {test: n for n, test in enumerate(tests)}
    lines = {}
    for qualname, node in _functions(ast.parse((pytester.path / "calc.py").read_text())):
        covering = [index[f"test_calc.py::{t}"] for t in COVERAGE[qualname]]
        for line in range(node.body[0].lineno, node.end_lineno + 1):
            lines[str(line)] = covering
    line_tests = pytester.path / "line-tests.json"
    line_tests.write_text(
        json.dumps(
            {
                "tests": [
                    {"id": t, "duration": 0.01 * (n + 1), "core": False}
                    for n, t in enumerate(tests)
                ],
                "lines": {"calc.py": lines},
            }
        )
    )
    monkeypatch.setenv("TEST_AUDIT_RESULTS", str(pytester.path / "results.jsonl"))
    return load_line_tests(line_tests, ["calc.py"])


def _functions(tree, prefix=""):
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            yield prefix + node.name, node
        elif isinstance(node, ast.ClassDef):
            yield from _functions(node, f"{prefix}{node.name}.")


def run(pytester, monkeypatch, plan, *args, subprocess=False):
    plan.timeout = {"factor": 1.0, "floor": 0.5}
    (path,) = write_plan(plan, pytester.path / "plan.json")
    monkeypatch.setenv("TEST_AUDIT_PLAN", str(path))
    runner = pytester.runpytest_subprocess if subprocess else pytester.runpytest
    outcome = runner("-p", PLUGIN, "-p", "no:cacheprovider", *args)
    rows = [json.loads(line) for line in (pytester.path / "results.jsonl").read_text().splitlines()]
    return outcome, rows


def add_mutants_against(project, pytester, tests):
    """A plan that runs every operator mutant of ``add`` against each of ``tests``."""
    plan = ablation_plan(project, {"remove": ["test_calc.py::test_add"], "keep": []}, pytester.path)
    plan.runs = {test: sorted(plan.mutants) for test in tests}
    plan.durations = dict.fromkeys(tests, 0.01)
    return plan


def outcomes(rows):
    return {(row["mutant"] == "baseline", row["outcome"]) for row in rows}


def by_function(rows, mutants, function):
    return Counter(
        row["outcome"]
        for row in rows
        if row["mutant"] != "baseline" and mutants[row["mutant"]]["function"] == function
    )


def test_checked_functions_are_killed_and_an_unchecked_one_is_pseudo_tested(
    project, pytester, monkeypatch
):
    plan = pseudo_plan(project, pytester.path, first=5)

    _, rows = run(pytester, monkeypatch, plan)
    mutants = load_mutants([pytester.path / "mutants.jsonl"])
    report = pseudo_report(mutants, load_results([pytester.path / "results.jsonl"]))

    assert [entry["function"] for entry in report["pseudo_tested"]] == ["unchecked"]
    assert by_function(rows, mutants, "add")["killed"] > 0
    assert report["dropped_tests"] == []


def test_operator_runs_end_killed_timed_out_or_survived_and_restore_the_code(
    project, pytester, monkeypatch
):
    candidates = {
        "remove": ["test_calc.py::test_spin", "test_calc.py::test_add"],
        "keep": ["test_calc.py::test_restored", "test_calc.py::test_child_size"],
    }
    plan = ablation_plan(project, candidates, pytester.path, per_line=5)

    _, rows = run(pytester, monkeypatch, plan)
    mutants = load_mutants([pytester.path / "mutants.jsonl"])
    baselines = {row["test"]: row["outcome"] for row in rows if row["mutant"] == "baseline"}

    assert by_function(rows, mutants, "spin")["timeout"] > 0
    assert by_function(rows, mutants, "spin")["killed"] > 0
    assert set(baselines.values()) == {"passed"}
    assert "test_calc.py::test_restored" in baselines
    assert "error" not in Counter(row["outcome"] for row in rows)


def test_a_method_using_super_mutates_during_fixtures_and_the_call(project, pytester, monkeypatch):
    plan = ablation_plan(
        project,
        {"remove": ["test_calc.py::test_child_size"], "keep": []},
        pytester.path,
        per_line=5,
    )

    _, rows = run(pytester, monkeypatch, plan)
    mutants = load_mutants([pytester.path / "mutants.jsonl"])
    child = by_function(rows, mutants, "Child.size")

    assert child["killed"] == sum(child.values()) > 0
    assert "survived" not in Counter(row["outcome"] for row in rows)


def test_a_setup_failure_while_a_mutant_runs_is_an_error_not_a_kill(project, pytester, monkeypatch):
    pytester.makepyfile(test_extra=EXTRA)
    plan = add_mutants_against(project, pytester, ["test_extra.py::test_setup_breaks"])

    _, rows = run(pytester, monkeypatch, plan)

    assert outcomes(rows) == {(True, "passed"), (False, "error")}


def test_a_skip_or_xfail_while_a_mutant_runs_is_an_error_not_a_survival(
    project, pytester, monkeypatch
):
    pytester.makepyfile(test_extra=EXTRA)
    tests = [
        "test_extra.py::test_skips_on_a_wrong_sum",
        "test_extra.py::test_xfails_on_a_wrong_sum",
    ]
    plan = add_mutants_against(project, pytester, tests)

    _, rows = run(pytester, monkeypatch, plan)

    assert {row["test"] for row in rows} == set(tests)
    assert outcomes(rows) == {(True, "passed"), (False, "error")}


def test_a_deadline_passing_between_setup_and_call_does_not_end_the_session(
    project, pytester, monkeypatch
):
    pytester.makepyfile(
        test_gap="""
import pytest

import calc


@pytest.fixture
def total():
    return calc.add(2, 3)


def test_total(total):
    assert total == 5
"""
    )
    pytester.makeconftest(
        """
import time


def pytest_runtest_logreport(report):
    if report.when == "setup" and "baseline" not in report.nodeid:
        time.sleep(1.2)
"""
    )
    test = "test_gap.py::test_total"
    plan = add_mutants_against(project, pytester, [test])

    outcome, rows = run(pytester, monkeypatch, plan, test)

    assert outcome.ret != pytest.ExitCode.INTERNAL_ERROR
    assert len(rows) == len(plan.runs[test]) + 1


def test_bracketed_node_ids_select_only_the_planned_parameter(project, pytester, monkeypatch):
    plan = pseudo_plan(project, pytester.path, first=5)
    plan.runs = {
        test: ids for test, ids in plan.runs.items() if test == "test_calc.py::test_add_twice[1]"
    }

    _, rows = run(pytester, monkeypatch, plan, "test_calc.py::test_add_twice[1]")

    assert {row["test"] for row in rows} == {"test_calc.py::test_add_twice[1]"}
    assert len(rows) == len(plan.runs["test_calc.py::test_add_twice[1]"]) + 1


def test_a_node_id_whose_parameter_holds_a_double_colon_still_runs(project, pytester, monkeypatch):
    pytester.makepyfile(
        test_ids="""
import pytest

import calc


@pytest.mark.parametrize("spec", ["metric::last"])
def test_spec(spec):
    assert calc.add(1, 1) == 2
"""
    )
    test = "test_ids.py::test_spec[metric::last]"
    plan = add_mutants_against(project, pytester, [test])

    _, rows = run(pytester, monkeypatch, plan, test)

    assert {row["test"] for row in rows} == {test}
    assert len(rows) == len(plan.runs[test]) + 1


def test_runs_under_xdist_write_every_row_once(project, pytester, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(BACKEND))
    plan = pseudo_plan(project, pytester.path, first=5)

    outcome, rows = run(pytester, monkeypatch, plan, "-n", "2", subprocess=True)
    pairs = Counter((row["mutant"], row["test"]) for row in rows)
    expected = sum(len(ids) + 1 for ids in plan.runs.values())

    assert outcome.ret in (0, 1)
    assert len(pairs) == expected
    assert max(pairs.values()) == 1
