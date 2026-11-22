import json

from scripts.test_audit.mutation.__main__ import main
from scripts.test_audit.mutation.analyze import Results, pseudo_report


def results(rows, baselines):
    built = Results()
    for test, outcome in baselines.items():
        built.baseline[test] = {outcome}
    for mutant, test, outcome in rows:
        built.runs.setdefault(mutant, {}).setdefault(test, set()).add(outcome)
    return built


def mutant(mutant_id, function="f", line=1):
    return {
        "id": mutant_id,
        "file": "app/mod.py",
        "line": line,
        "function": function,
        "operator": "return_none",
        "description": mutant_id,
    }


def test_pseudo_report_separates_pseudo_partial_and_tested_functions():
    mutants = {
        "a_none": mutant("a_none", "unchecked", 1),
        "b_true": mutant("b_true", "half", 5),
        "b_false": mutant("b_false", "half", 5),
        "c_none": mutant("c_none", "checked", 9),
        "d_none": mutant("d_none", "broken", 12),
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
    (tmp_path / "mutants.jsonl").write_text(json.dumps(mutant("m1", "unchecked")) + "\n")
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
