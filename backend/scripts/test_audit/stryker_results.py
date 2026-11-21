"""Convert a Stryker ``mutation.json`` into the audit's ``mutants.jsonl`` and ``results.jsonl``.

Every test the report lists passed Stryker's dry run and gets a ``baseline``/``passed`` row.
A mutant's killing tests (``killedBy``, complete when Stryker ran with ``disableBail``) get
``killed`` and its other covering tests ``survived``. For a ``Timeout`` mutant the tests
Stryker names get ``timeout``; when it names none, every covering test gets ``timeout``,
because the run stopped and which test hung is unknown, and a false kill only keeps a test.
A ``CompileError`` or ``RuntimeError`` mutant gives its covering tests ``error``.
``NoCoverage`` mutants appear in ``mutants.jsonl`` with no result rows; ``Ignored`` (static)
and ``Pending`` mutants are left out. Stryker does not report the enclosing function, so
``function`` is empty.

Stryker names a Vitest 4 test by its describe chain joined with spaces, which cannot be
split back. With ``--tests-dir`` (the per-test coverage JSONL directory) each name is matched
to the ``<file>::<a > b > name>`` id recorded there; an unmatched or ambiguous name becomes
``<file>::<stryker name>`` and is counted on stderr.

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


def audit_test_ids(tests_dir: Path) -> dict[tuple[str, str], str | None]:
    """Map ``(file, space-joined name)`` to the recorded test id, ``None`` when two ids collide."""
    ids: dict[tuple[str, str], str | None] = {}
    for path in sorted(tests_dir.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            test_id = json.loads(line)["id"]
            file, _, name = test_id.partition("::")
            key = (file, " ".join(name.split(" > ")))
            ids[key] = test_id if ids.get(key, test_id) == test_id else None
    return ids


def _relative(path: str, project_root: str | None) -> str:
    posix = PurePosixPath(path.replace("\\", "/"))
    if project_root and posix.is_absolute():
        return str(posix.relative_to(PurePosixPath(project_root.replace("\\", "/"))))
    return str(posix)


def _test_ids(
    report: dict[str, Any], known: dict[tuple[str, str], str | None], conversion: Conversion
) -> dict[str, str]:
    root = report.get("projectRoot")
    by_stryker_id: dict[str, str] = {}
    for path, test_file in (report.get("testFiles") or {}).items():
        file = _relative(path, root)
        for test in test_file.get("tests", []):
            name = test["name"]
            matched = known.get((file, name))
            if matched is None:
                matched = f"{file}::{name}"
                conversion.unmatched_tests.append(matched)
            by_stryker_id[test["id"]] = matched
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


def _outcomes(mutant: dict[str, Any], tests: dict[str, str]) -> dict[str, str]:
    status = mutant["status"]
    covered = [tests[t] for t in mutant.get("coveredBy") or [] if t in tests]
    named = [tests[t] for t in mutant.get("killedBy") or [] if t in tests]
    if status == "Killed":
        outcomes = dict.fromkeys(covered, "survived")
        outcomes.update(dict.fromkeys(named, "killed"))
        return outcomes
    if status == "Survived":
        return dict.fromkeys(covered, "survived")
    if status == "Timeout":
        return dict.fromkeys(named or covered, "timeout")
    if status in {"CompileError", "RuntimeError"}:
        return dict.fromkeys(covered, "error")
    return {}


def convert(report: dict[str, Any], known: dict[tuple[str, str], str | None]) -> Conversion:
    """Build the mutant and result rows for one Stryker report."""
    conversion = Conversion()
    tests = _test_ids(report, known, conversion)
    conversion.results.extend(
        {"mutant": "baseline", "test": test_id, "outcome": "passed"}
        for test_id in dict.fromkeys(tests.values())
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
    known = audit_test_ids(args.tests_dir) if args.tests_dir else {}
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
