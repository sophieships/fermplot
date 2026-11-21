"""The Stryker converter writes the audit's mutant and result rows with the audit's test ids."""

import json

from scripts.test_audit import stryker_results

ROOT = "/repo/frontend"


def _mutant(mutant_id, status, covered=(), killed=None, line=3):
    mutant = {
        "id": mutant_id,
        "mutatorName": "ConditionalExpression",
        "replacement": "true",
        "status": status,
        "coveredBy": list(covered),
        "location": {"start": {"line": line, "column": 7}, "end": {"line": line, "column": 20}},
    }
    if killed is not None:
        mutant["killedBy"] = list(killed)
    return mutant


def _report(*mutants):
    return {
        "schemaVersion": "1.0",
        "projectRoot": ROOT,
        "files": {f"{ROOT}/src/lib/a.ts": {"language": "typescript", "mutants": list(mutants)}},
        "testFiles": {
            "src/lib/__tests__/a.test.ts": {
                "tests": [
                    {"id": "0", "name": "formulaSafe quotes a formula"},
                    {"id": "1", "name": "formulaSafe keeps a number"},
                    {"id": "2", "name": "top level"},
                ]
            }
        },
    }


def _run(tmp_path, report, audit_rows=()):
    in_json = tmp_path / "mutation.json"
    in_json.write_text(json.dumps(report))
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "tests-1.jsonl").write_text("".join(json.dumps(row) + "\n" for row in audit_rows))
    out_dir = tmp_path / "out"
    stryker_results.main([str(in_json), str(out_dir), "--tests-dir", str(tests_dir)])
    mutants = [json.loads(line) for line in (out_dir / "mutants.jsonl").read_text().splitlines()]
    results = [json.loads(line) for line in (out_dir / "results.jsonl").read_text().splitlines()]
    return mutants, results


def _audit_row(test_id):
    return {"id": test_id, "file": test_id.split("::")[0], "units": []}


AUDIT_ROWS = [
    _audit_row("src/lib/__tests__/a.test.ts::formulaSafe > quotes a formula"),
    _audit_row("src/lib/__tests__/a.test.ts::formulaSafe > keeps a number"),
    _audit_row("src/lib/__tests__/a.test.ts::top level"),
]
QUOTES = "src/lib/__tests__/a.test.ts::formulaSafe > quotes a formula"
KEEPS = "src/lib/__tests__/a.test.ts::formulaSafe > keeps a number"
TOP = "src/lib/__tests__/a.test.ts::top level"


def _outcomes(results, mutant_id):
    return {row["test"]: row["outcome"] for row in results if row["mutant"] == mutant_id}


def test_every_killing_test_is_killed_and_other_covering_tests_survived(tmp_path):
    mutants, results = _run(
        tmp_path,
        _report(_mutant("7", "Killed", covered=["0", "1", "2"], killed=["0", "2"])),
        AUDIT_ROWS,
    )

    assert mutants == [
        {
            "id": "src/lib/a.ts#7",
            "file": "src/lib/a.ts",
            "line": 3,
            "function": "",
            "kind": "operator",
            "operator": "ConditionalExpression",
            "description": "ConditionalExpression -> true",
        }
    ]
    assert _outcomes(results, "src/lib/a.ts#7") == {
        QUOTES: "killed",
        KEEPS: "survived",
        TOP: "killed",
    }


def test_every_listed_test_gets_a_passing_baseline_row(tmp_path):
    _, results = _run(tmp_path, _report(), AUDIT_ROWS)

    assert _outcomes(results, "baseline") == {QUOTES: "passed", KEEPS: "passed", TOP: "passed"}


def test_a_timeout_names_its_tests_or_falls_back_to_every_covering_test(tmp_path):
    _, results = _run(
        tmp_path,
        _report(
            _mutant("1", "Timeout", covered=["0", "1"], killed=["1"]),
            _mutant("2", "Timeout", covered=["0", "1"]),
        ),
        AUDIT_ROWS,
    )

    assert _outcomes(results, "src/lib/a.ts#1") == {KEEPS: "timeout"}
    assert _outcomes(results, "src/lib/a.ts#2") == {QUOTES: "timeout", KEEPS: "timeout"}


def test_uncovered_mutants_have_no_results_and_static_mutants_are_left_out(tmp_path):
    mutants, results = _run(
        tmp_path,
        _report(
            _mutant("1", "NoCoverage"),
            _mutant("2", "Ignored"),
            _mutant("3", "Survived", covered=["2"]),
            _mutant("4", "CompileError", covered=["0"]),
        ),
        AUDIT_ROWS,
    )

    assert [mutant["id"] for mutant in mutants] == [
        "src/lib/a.ts#1",
        "src/lib/a.ts#3",
        "src/lib/a.ts#4",
    ]
    assert _outcomes(results, "src/lib/a.ts#1") == {}
    assert _outcomes(results, "src/lib/a.ts#3") == {TOP: "survived"}
    assert _outcomes(results, "src/lib/a.ts#4") == {QUOTES: "error"}


def test_a_name_without_an_audit_match_keeps_the_stryker_form(tmp_path):
    _, results = _run(tmp_path, _report(_mutant("1", "Survived", covered=["0"])), AUDIT_ROWS[1:])

    assert _outcomes(results, "src/lib/a.ts#1") == {
        "src/lib/__tests__/a.test.ts::formulaSafe quotes a formula": "survived"
    }


def test_two_audit_ids_that_join_to_the_same_name_are_not_guessed(tmp_path):
    colliding = [
        _audit_row("src/lib/__tests__/a.test.ts::formulaSafe > keeps a number"),
        _audit_row("src/lib/__tests__/a.test.ts::formulaSafe keeps > a number"),
    ]
    _, results = _run(tmp_path, _report(_mutant("1", "Survived", covered=["1"])), colliding)

    assert _outcomes(results, "src/lib/a.ts#1") == {
        "src/lib/__tests__/a.test.ts::formulaSafe keeps a number": "survived"
    }
