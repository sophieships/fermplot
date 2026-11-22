import ast
import json
import re
import textwrap

from scripts.test_audit.mutation.__main__ import main
from scripts.test_audit.mutation.analyze import Results, load_results
from scripts.test_audit.mutation.extreme import Mutant
from scripts.test_audit.mutation.plan import LineTests, Plan, pseudo_plan, split, write_plan

SOURCE = textwrap.dedent("""
    def scale(value, factor):
        return value * factor


    def label(value):
        if value > 10:
            return "large"
        return "small"
""")


def line_tests(tmp_path, coverage, durations, source=SOURCE):
    """Write ``mod.py`` and per-line coverage where ``coverage`` maps a function to its tests."""
    (tmp_path / "mod.py").write_text(source)
    tests = sorted(durations)
    lines = {}
    for node in ast.parse(source).body:
        for line in range(node.body[0].lineno, node.end_lineno + 1):
            lines[line] = tuple(tests.index(t) for t in coverage.get(node.name, []))
    return LineTests(tests, durations, {"mod.py": lines})


def pairs(plan):
    return {(test, mutant) for test, ids in plan.runs.items() for mutant in ids}


def results(rows):
    built = Results()
    for mutant, test, outcome in rows:
        if mutant == "baseline":
            built.baseline.setdefault(test, set()).add(outcome)
        else:
            built.runs.setdefault(mutant, {}).setdefault(test, set()).add(outcome)
    return built


def test_pseudo_plan_runs_each_function_against_its_fastest_covering_tests(tmp_path):
    durations = {"t_slow": 3.0, "t_mid": 2.0, "t_fast": 0.1, "t_label": 0.5}
    coverage = {"scale": ["t_slow", "t_mid", "t_fast"], "label": ["t_label"]}

    plan = pseudo_plan(line_tests(tmp_path, coverage, durations), tmp_path, first=2)

    assert {test for test, _ in pairs(plan)} == {"t_fast", "t_mid", "t_label"}
    assert {plan.mutants[m].function for m in plan.runs["t_fast"]} == {"scale"}
    assert {plan.mutants[m].function for m in plan.runs["t_label"]} == {"label"}


def test_pseudo_round_two_extends_only_functions_whose_variants_all_survived(tmp_path):
    durations = {f"t{n}": float(n) for n in range(1, 6)}
    coverage = {"scale": ["t1", "t2", "t3", "t4"], "label": ["t1", "t5"]}
    tests = line_tests(tmp_path, coverage, durations)
    first = pseudo_plan(tests, tmp_path, first=1)
    rows = [("baseline", "t1", "passed")]
    rows += [
        (m, "t1", "killed" if first.mutants[m].function == "label" else "survived")
        for m in first.runs["t1"]
    ]

    second = pseudo_plan(tests, tmp_path, first=1, survivors=results(rows), cap=2)

    assert {first.mutants[m].function for m in second.mutants} == {"scale"}
    assert set(second.runs) == {"t2", "t3"}


def test_shards_partition_the_runs_and_balance_test_time(tmp_path):
    plan = Plan()
    durations = {f"t{n}": 1.0 for n in range(6)} | {"heavy": 4.0}
    for n in range(30):
        mutant = Mutant(f"m{n:02}", "mod.py", n + 1, "f", "return_none", "body -> return None")
        tests = [f"t{n % 6}"] + (["heavy"] if n < 20 else [])
        plan.add(mutant, tests, durations)

    shards = split(plan, 3)
    costs = [shard.cost() for shard in shards]

    assert len(shards) == 3
    assert set().union(*(pairs(shard) for shard in shards)) == pairs(plan)
    assert sum(len(pairs(shard)) for shard in shards) == len(pairs(plan))
    assert sum("heavy" in shard.runs for shard in shards) > 1
    assert max(costs) <= 1.25 * plan.cost() / 3


def test_written_shards_carry_their_mutants_and_pytest_arguments(tmp_path):
    durations = {"tests/test_a.py::test_x[1]": 1.0, "tests/test_a.py::test_y": 1.0}
    coverage = {"scale": list(durations), "label": list(durations)}
    plan = pseudo_plan(line_tests(tmp_path, coverage, durations), tmp_path)

    written = write_plan(plan, tmp_path / "out" / "plan.json", shards=2)

    loaded = [json.loads(path.read_text()) for path in written]
    args = {line for path in written for line in path.with_suffix(".args").read_text().split()}
    referenced = {m for part in loaded for run in part["runs"] for m in run["mutants"]}
    mutants = {row["id"] for part in loaded for row in part["mutants"]}
    assert len(written) == 2
    assert args == {"tests/test_a.py::test_x", "tests/test_a.py::test_y"}
    assert referenced == mutants == set(plan.mutants)


def test_cli_plans_from_line_tests_json(tmp_path, monkeypatch, capsys):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "mod.py").write_text(SOURCE)
    covered = {str(line): [0] for line in range(1, SOURCE.count("\n") + 1)}
    (tmp_path / "line-tests.json").write_text(
        json.dumps(
            {
                "tests": [{"id": "tests/test_mod.py::test_scale", "duration": 0.2}],
                "lines": {"app/mod.py": covered, "scripts/other.py": {"1": [0]}},
            }
        )
    )
    monkeypatch.chdir(tmp_path)

    status = main(["plan", "pseudo", "--line-tests", "line-tests.json", "--out", "plan.json"])

    plan = json.loads((tmp_path / "plan.json").read_text())
    assert status == 0
    assert {m["file"] for m in plan["mutants"]} == {"app/mod.py"}
    assert [run["test"] for run in plan["runs"]] == ["tests/test_mod.py::test_scale"]
    assert "plan.json" in capsys.readouterr().out


def test_a_plan_never_mutates_the_test_database_runner(tmp_path, monkeypatch):
    (tmp_path / "app" / "db").mkdir(parents=True)
    for name in ("app/mod.py", "app/db/test_database.py"):
        (tmp_path / name).write_text(SOURCE)
    covered = {str(line): [0] for line in range(1, SOURCE.count("\n") + 1)}
    (tmp_path / "line-tests.json").write_text(
        json.dumps(
            {
                "tests": [{"id": "tests/test_mod.py::test_scale", "duration": 0.2}],
                "lines": {"app/mod.py": covered, "app/db/test_database.py": covered},
            }
        )
    )
    monkeypatch.chdir(tmp_path)

    assert main(["plan", "pseudo", "--line-tests", "line-tests.json", "--out", "plan.json"]) == 0
    plan = json.loads((tmp_path / "plan.json").read_text())
    assert {m["file"] for m in plan["mutants"]} == {"app/mod.py"}


def test_cli_sharded_total_counts_every_shards_baselines(tmp_path, monkeypatch, capsys):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "mod.py").write_text(SOURCE)
    covered = {str(line): [0] for line in range(1, SOURCE.count("\n") + 1)}
    test = "tests/test_mod.py::test_heavy"
    (tmp_path / "line-tests.json").write_text(
        json.dumps(
            {
                "tests": [{"id": test, "duration": 6.0}],
                "lines": {"app/mod.py": covered},
            }
        )
    )
    monkeypatch.chdir(tmp_path)

    main(
        ["plan", "pseudo", "--line-tests", "line-tests.json"]
        + ["--shards", "3", "--out", "plan.json"]
    )

    numbers = [
        [float(n) for n in re.findall(r"(\d+(?:\.\d+)?) (?:mutant runs|baselines|s)\b", line)]
        for line in capsys.readouterr().out.splitlines()
    ]
    total, *shards = numbers
    assert len(shards) > 1
    assert total == [sum(column) for column in zip(*shards, strict=True)]


def test_results_from_shards_and_rounds_merge(tmp_path):
    (tmp_path / "a.jsonl").write_text(
        '{"mutant":"baseline","test":"t1","outcome":"passed"}\n'
        '{"mutant":"m1","test":"t1","outcome":"survived"}\n'
    )
    (tmp_path / "b.jsonl").write_text(
        '{"mutant":"baseline","test":"t1","outcome":"failed"}\n'
        '{"mutant":"baseline","test":"t2","outcome":"passed"}\n'
        '{"mutant":"m1","test":"t2","outcome":"timeout"}\n'
    )

    merged = load_results([tmp_path / "a.jsonl", tmp_path / "b.jsonl"])

    assert merged.valid() == {"t2"}
    assert merged.dropped() == ["t1"]
    assert merged.killers("m1", merged.valid()) == {"t2"}
