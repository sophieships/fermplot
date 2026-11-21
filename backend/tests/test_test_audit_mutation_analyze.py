import json

import pytest

from scripts.test_audit.mutation.__main__ import main
from scripts.test_audit.mutation.analyze import Results, ablation_report, pseudo_report


def results(rows, baselines):
    built = Results()
    for test, outcome in baselines.items():
        built.baseline[test] = {outcome}
    for mutant, test, outcome in rows:
        built.runs.setdefault(mutant, {}).setdefault(test, set()).add(outcome)
    return built


def planned_from(rows):
    planned = {}
    for mutant_id, test, _ in rows:
        planned.setdefault(test, set()).add(mutant_id)
    return planned


def mutant(mutant_id, function="f", kind="operator", line=1):
    return {
        "id": mutant_id,
        "file": "app/mod.py",
        "line": line,
        "function": function,
        "kind": kind,
        "operator": "x",
        "description": mutant_id,
    }


def test_ablation_adds_back_the_cheapest_tests_that_alone_kill_some_mutant():
    rows = [
        ("m1", "r1", "killed"),
        ("m2", "r2", "killed"),
        ("m2", "k1", "killed"),
        ("m3", "r1", "killed"),
        ("m3", "r3", "timeout"),
        ("m4", "r4", "killed"),
        ("m4", "r5", "killed"),
        ("m5", "r6", "survived"),
    ]
    baselines = {t: "passed" for t in ("r1", "r2", "r3", "r4", "r5", "r6", "k1")}
    durations = {"r1": 1.0, "r2": 1.0, "r3": 0.6, "r4": 9.0, "r5": 0.1, "r6": 1.0, "k1": 1.0}
    mutants = {m: mutant(m) for m in ("m1", "m2", "m3", "m4", "m5")}

    remove = ["r1", "r2", "r3", "r4", "r5", "r6"]
    built = results(rows, baselines)

    report = ablation_report(mutants, built, remove, ["k1"], durations, planned_from(rows))

    assert sorted(entry["id"] for entry in report["add_back"]) == ["r1", "r5"]
    assert report["removable"] == ["r2", "r3", "r4", "r6"]
    assert {entry["id"] for entry in report["lost_mutants"]} == {"m1", "m3", "m4"}
    unique = {entry["id"]: entry["unique_kills"] for entry in report["tests"]}
    assert unique["r1"] == 1
    assert unique["k1"] == 0


def test_a_test_with_a_failing_baseline_is_dropped_and_proves_nothing():
    rows = [("m1", "r1", "killed"), ("m1", "r2", "survived")]
    baselines = {"r1": "failed", "r2": "passed"}

    built = results(rows, baselines)

    report = ablation_report({"m1": mutant("m1")}, built, ["r1", "r2"], [], {}, planned_from(rows))

    assert report["dropped_tests"] == ["r1"]
    assert report["lost_mutants"] == []
    assert report["add_back"] == []
    assert report["removable"] == ["r2"]


def test_a_candidate_is_removable_only_when_each_planned_mutant_is_killed_or_run_through():
    rows = [
        ("m1", "keeper", "killed"),
        ("m2", "complete", "survived"),
        ("m3", "complete", "survived"),
        ("m2", "errored", "error"),
        ("m3", "errored", "survived"),
        ("m1", "kept_error", "error"),
        ("m2", "kept_error", "survived"),
        ("m3", "kept_error", "survived"),
        ("m2", "partial", "survived"),
        ("m2", "unplanned", "survived"),
    ]
    tests = ("keeper", "complete", "errored", "kept_error", "partial", "idle", "unplanned")
    built = results(rows, {t: "passed" for t in tests})
    mutants = {m: mutant(m) for m in ("m1", "m2", "m3")}
    remove = [*tests[1:], "absent", "covered"]
    planned = {test: {"m1", "m2", "m3"} for test in remove if test not in ("covered", "unplanned")}
    planned["covered"] = {"m1"}

    report = ablation_report(mutants, built, remove, ["keeper"], {}, planned)

    assert report["removable"] == ["complete", "covered", "kept_error"]
    assert {e["id"]: e["reason"] for e in report["unverified"]} == {
        "absent": "not run",
        "errored": "a mutant run ended in error",
        "idle": "2 planned mutant runs have no result",
        "partial": "1 planned mutant runs have no result",
        "unplanned": "no planned mutant",
    }


def test_cli_ablation_counts_planned_runs_without_a_result(tmp_path):
    (tmp_path / "mutants.jsonl").write_text(json.dumps(mutant("m1")) + "\n")
    (tmp_path / "candidates.json").write_text(json.dumps({"remove": ["r1"], "keep": []}))
    (tmp_path / "plan.json").write_text(
        json.dumps({"runs": [{"test": "r1", "duration": 1.0, "mutants": ["m1", "m2"]}]})
    )
    (tmp_path / "results.jsonl").write_text(
        '{"mutant":"baseline","test":"r1","outcome":"passed"}\n'
        '{"mutant":"m1","test":"r1","outcome":"survived"}\n'
    )
    common = ["analyze", "ablation", "--mutants", str(tmp_path / "mutants.jsonl")]
    common += ["--results", str(tmp_path / "results.jsonl")]
    common += ["--candidates", str(tmp_path / "candidates.json")]

    main([*common, "--plan", str(tmp_path / "plan.json"), "--out", str(tmp_path / "a.json")])

    report = json.loads((tmp_path / "a.json").read_text())
    assert report["removable"] == []
    assert [e["id"] for e in report["unverified"]] == ["r1"]
    with pytest.raises(SystemExit):
        main([*common, "--out", str(tmp_path / "b.json")])


def test_pseudo_report_separates_pseudo_partial_and_tested_functions():
    mutants = {
        "a_none": mutant("a_none", "unchecked", "extreme", 1),
        "b_true": mutant("b_true", "half", "extreme", 5),
        "b_false": mutant("b_false", "half", "extreme", 5),
        "c_none": mutant("c_none", "checked", "extreme", 9),
        "d_none": mutant("d_none", "broken", "extreme", 12),
    }
    rows = [
        ("a_none", "t1", "survived"),
        ("a_none", "t2", "survived"),
        ("b_true", "t1", "survived"),
        ("b_false", "t1", "killed"),
        ("c_none", "t2", "timeout"),
        ("d_none", "t1", "error"),
        ("a_none", "flaky", "killed"),
    ]
    baselines = {"t1": "passed", "t2": "passed", "flaky": "failed"}

    report = pseudo_report(mutants, results(rows, baselines))

    assert [(e["function"], e["tests"]) for e in report["pseudo_tested"]] == [
        ("unchecked", ["t1", "t2"])
    ]
    assert [(e["function"], e["surviving"]) for e in report["partially_tested"]] == [
        ("half", ["b_true"])
    ]
    assert report["tested"] == 1
    assert [e["function"] for e in report["not_applied"]] == ["broken"]
    assert report["dropped_tests"] == ["flaky"]


def test_cli_writes_json_and_markdown(tmp_path):
    (tmp_path / "mutants.jsonl").write_text(json.dumps(mutant("m1", "unchecked", "extreme")) + "\n")
    (tmp_path / "results.jsonl").write_text(
        '{"mutant":"baseline","test":"t1","outcome":"passed"}\n'
        '{"mutant":"m1","test":"t1","outcome":"survived"}\n'
    )

    status = main(
        [
            "analyze",
            "pseudo",
            "--mutants",
            str(tmp_path / "mutants.jsonl"),
            "--results",
            str(tmp_path / "results.jsonl"),
            "--out",
            str(tmp_path / "pseudo.json"),
        ]
    )

    report = json.loads((tmp_path / "pseudo.json").read_text())
    assert status == 0
    assert report["pseudo_tested"][0]["function"] == "unchecked"
    assert "unchecked" in (tmp_path / "pseudo.md").read_text()
