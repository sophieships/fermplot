"""Convert a Stryker ``mutation.json`` into the audit's ``mutants.jsonl`` and ``results.jsonl``.

Every test gets a ``baseline`` row: ``passed`` unless the per-test coverage recorded another
state for it. A mutant's killing tests (``killedBy``, complete when Stryker ran with
``disableBail``) get ``killed`` and its other covering tests ``survived``. For a ``Timeout``
mutant the tests Stryker names get ``timeout``; when it names none, which test hung is
unknown, and crediting every covering test would let a test that ignored the mutant stand in
for the one that caught it, so the covering tests get ``error``, which counts as neither.
A ``CompileError`` or ``RuntimeError`` mutant gives its covering tests ``error``.
``NoCoverage`` mutants appear in ``mutants.jsonl`` with no result rows; ``Ignored`` (static)
and ``Pending`` mutants are left out. Stryker does not report the enclosing function, so
``function`` is empty.

Stryker names a Vitest 4 test by its describe chain joined with spaces, which cannot be
split back. With ``--tests-dir`` (the per-test coverage JSONL directory) each name is matched
to the ``<file>::<a > b > name>`` ids recorded there. A name that matches several ids credits
every one of them, so an ambiguous kill keeps tests rather than losing one; an unmatched name
becomes ``<file>::<stryker name>`` and is counted on stderr.

Run as ``python -m scripts.test_audit.stryker_results IN_JSON OUT_DIR [--tests-dir DIR]``.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

_DESCRIPTION_LIMIT = 80


@dataclass
class Conversion:
    """Rows to write and what could not be mapped exactly."""

    mutants: list[dict[str, Any]] = field(default_factory=list)
    results: list[dict[str, str]] = field(default_factory=list)
    statuses: Counter[str] = field(default_factory=Counter)
    unmatched_tests: list[str] = field(default_factory=list)


@dataclass
class AuditTests:
    """The per-test coverage ids by ``(file, space-joined name)``, and each id's state."""

    ids: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    states: dict[str, str] = field(default_factory=dict)


def audit_test_ids(tests_dir: Path) -> AuditTests:
    """Read the per-test coverage ids and states recorded in ``tests_dir``."""
    known = AuditTests()
    for path in sorted(tests_dir.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            test_id = record["id"]
            file, _, name = test_id.partition("::")
            matches = known.ids.setdefault((file, " ".join(name.split(" > "))), [])
            if test_id not in matches:
                matches.append(test_id)
            if known.states.get(test_id, "pass") == "pass":
                known.states[test_id] = record.get("state", "pass")
    return known


def _relative(path: str, project_root: str | None) -> str:
    posix = PurePosixPath(path.replace("\\", "/"))
    if project_root and posix.is_absolute():
        return str(posix.relative_to(PurePosixPath(project_root.replace("\\", "/"))))
    return str(posix)


def _test_ids(
    report: dict[str, Any], known: AuditTests, conversion: Conversion
) -> dict[str, list[str]]:
    root = report.get("projectRoot")
    by_stryker_id: dict[str, list[str]] = {}
    for path, test_file in (report.get("testFiles") or {}).items():
        file = _relative(path, root)
        for test in test_file.get("tests", []):
            name = test["name"]
            matched = known.ids.get((file, name))
            if not matched:
                matched = [f"{file}::{name}"]
                conversion.unmatched_tests.extend(matched)
            by_stryker_id.setdefault(test["id"], [])
            by_stryker_id[test["id"]].extend(
                t for t in matched if t not in by_stryker_id[test["id"]]
            )
    return by_stryker_id


def _mutant_row(file: str, mutant: dict[str, Any]) -> dict[str, Any]:
    operator = mutant["mutatorName"]
    replacement = mutant.get("replacement")
    description = f"{operator} -> {replacement}" if replacement is not None else operator
    return {
        "id": f"{file}#{mutant['id']}",
        "file": file,
        "line": mutant["location"]["start"]["line"],
        "function": "",
        "kind": "operator",
        "operator": operator,
        "description": description[:_DESCRIPTION_LIMIT],
    }


def _outcomes(mutant: dict[str, Any], tests: dict[str, list[str]]) -> dict[str, str]:
    status = mutant["status"]
    covered = [i for t in mutant.get("coveredBy") or [] for i in tests.get(t, [])]
    named = [i for t in mutant.get("killedBy") or [] for i in tests.get(t, [])]
    if status == "Killed":
        outcomes = dict.fromkeys(covered, "survived")
        outcomes.update(dict.fromkeys(named, "killed"))
        return outcomes
    if status == "Survived":
        return dict.fromkeys(covered, "survived")
    if status == "Timeout":
        return dict.fromkeys(named, "timeout") if named else dict.fromkeys(covered, "error")
    if status in {"CompileError", "RuntimeError"}:
        return dict.fromkeys(covered, "error")
    return {}


def convert(report: dict[str, Any], known: AuditTests) -> Conversion:
    """Build the mutant and result rows for one Stryker report."""
    conversion = Conversion()
    tests = _test_ids(report, known, conversion)
    conversion.results.extend(
        {
            "mutant": "baseline",
            "test": test_id,
            "outcome": "passed" if known.states.get(test_id, "pass") == "pass" else "failed",
        }
        for test_id in dict.fromkeys(i for ids in tests.values() for i in ids)
    )
    root = report.get("projectRoot")
    for path, source in report["files"].items():
        file = _relative(path, root)
        for mutant in source["mutants"]:
            conversion.statuses[mutant["status"]] += 1
            if mutant["status"] in {"Ignored", "Pending"}:
                continue
            row = _mutant_row(file, mutant)
            conversion.mutants.append(row)
            conversion.results.extend(
                {"mutant": row["id"], "test": test_id, "outcome": outcome}
                for test_id, outcome in _outcomes(mutant, tests).items()
            )
    return conversion


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            json.dump(row, handle)
            handle.write("\n")


def summary(conversion: Conversion) -> str:
    """Count mutants by status and those killed by more than one test."""
    killers: defaultdict[str, int] = defaultdict(int)
    for row in conversion.results:
        if row["outcome"] in {"killed", "timeout"}:
            killers[row["mutant"]] += 1
    statuses = ", ".join(f"{name} {count}" for name, count in sorted(conversion.statuses.items()))
    return (
        f"mutants: {sum(conversion.statuses.values())} ({statuses}); "
        f"written {len(conversion.mutants)}; "
        f"killed by more than one test: {sum(count > 1 for count in killers.values())}; "
        f"unmatched test names: {len(conversion.unmatched_tests)}"
    )


def main(argv: list[str] | None = None) -> int:
    """Read the report, write both JSONL files and print a summary."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("in_json", type=Path)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--tests-dir", type=Path)
    args = parser.parse_args(argv)

    report = json.loads(args.in_json.read_text(encoding="utf-8"))
    known = audit_test_ids(args.tests_dir) if args.tests_dir else AuditTests()
    conversion = convert(report, known)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    _write_jsonl(args.out_dir / "mutants.jsonl", conversion.mutants)
    _write_jsonl(args.out_dir / "results.jsonl", conversion.results)
    print(summary(conversion))
    if conversion.unmatched_tests:
        print(
            f"{len(conversion.unmatched_tests)} Stryker test names kept their space-joined form",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
