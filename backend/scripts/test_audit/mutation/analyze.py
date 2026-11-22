"""Turn pseudo-test results into the functions no covering test checks."""

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

KILLS = frozenset({"killed", "timeout"})


@dataclass
class Results:
    """Merged ``results.jsonl`` rows from any number of shards and rounds."""

    baseline: dict[str, set[str]] = field(default_factory=dict)
    runs: dict[str, dict[str, set[str]]] = field(default_factory=dict)

    def valid(self) -> set[str]:
        """Return the tests whose every baseline run passed."""
        return {test for test, outcomes in self.baseline.items() if outcomes == {"passed"}}

    def dropped(self) -> list[str]:
        """Return the tests that ran against mutants without a clean baseline."""
        seen = set(self.baseline) | {t for tests in self.runs.values() for t in tests}
        return sorted(seen - self.valid())

    def killers(self, mutant: str, valid: set[str]) -> set[str]:
        """Return the valid tests that killed ``mutant``."""
        return {
            test
            for test, outcomes in self.runs.get(mutant, {}).items()
            if test in valid and outcomes & KILLS
        }

    def survivors(self, mutant: str, valid: set[str]) -> set[str]:
        """Return the valid tests that ran ``mutant`` to the end without failing."""
        return {
            test
            for test, outcomes in self.runs.get(mutant, {}).items()
            if test in valid and "survived" in outcomes and not outcomes & KILLS
        }

    def tested(self, mutant: str) -> set[str]:
        """Return every test that ran against ``mutant``, whatever the outcome."""
        return set(self.runs.get(mutant, {}))


def load_results(paths: Iterable[Path]) -> Results:
    """Merge results files; a pair seen twice keeps both outcomes."""
    results = Results()
    for row in _rows(paths):
        if row["mutant"] == "baseline":
            results.baseline.setdefault(row["test"], set()).add(row["outcome"])
        else:
            tests = results.runs.setdefault(row["mutant"], {})
            tests.setdefault(row["test"], set()).add(row["outcome"])
    return results


def load_mutants(paths: Iterable[Path]) -> dict[str, dict]:
    """Merge ``mutants.jsonl`` files by mutant id."""
    return {row["id"]: row for row in _rows(paths)}


def pseudo_report(mutants: dict[str, dict], results: Results) -> dict:
    """Classify each function by whether any covering test kills its extreme variants."""
    valid = results.valid()
    functions: dict[tuple[str, int, str], list[dict]] = {}
    for mutant in mutants.values():
        if mutant["id"] in results.runs:
            key = (mutant["file"], mutant["line"], mutant["function"])
            functions.setdefault(key, []).append(mutant)
    pseudo, partial, not_applied, tested = [], [], [], 0
    for (file, line, function), variants in sorted(functions.items()):
        killed = [v for v in variants if results.killers(v["id"], valid)]
        surviving = [
            v
            for v in variants
            if not results.killers(v["id"], valid) and results.survivors(v["id"], valid)
        ]
        tests = sorted(
            {t for v in killed + surviving for t in results.tested(v["id"]) if t in valid}
        )
        entry = {"file": file, "line": line, "function": function, "tests": tests}
        if not killed and not surviving:
            not_applied.append({**entry, "variants": [v["description"] for v in variants]})
        elif not killed:
            pseudo.append({**entry, "variants": [v["description"] for v in surviving]})
        elif surviving:
            partial.append(
                {
                    **entry,
                    "surviving": [v["description"] for v in surviving],
                    "killed": [v["description"] for v in killed],
                }
            )
        else:
            tested += 1
    return {
        "dropped_tests": results.dropped(),
        "functions": len(functions),
        "tested": tested,
        "pseudo_tested": pseudo,
        "partially_tested": partial,
        "not_applied": not_applied,
    }


def pseudo_markdown(report: dict) -> str:
    """Render a pseudo-test report as Markdown tables."""
    lines = [
        "# Pseudo-tested functions",
        "",
        (
            f"{report['functions']} functions checked, {report['tested']} fully tested, "
            f"{len(report['pseudo_tested'])} pseudo-tested, "
            f"{len(report['partially_tested'])} partially tested, "
            f"{len(report['dropped_tests'])} tests dropped for a failing baseline."
        ),
        "",
        "## Pseudo-tested",
        "",
        "| file | line | function | variants | covering tests |",
        "| --- | --- | --- | --- | --- |",
        *(_function_row(e, e["variants"]) for e in report["pseudo_tested"]),
        "",
        "## Partially tested",
        "",
        "| file | line | function | surviving variants | covering tests |",
        "| --- | --- | --- | --- | --- |",
        *(_function_row(e, e["surviving"]) for e in report["partially_tested"]),
    ]
    return "\n".join(lines) + "\n"


def _function_row(entry: dict, variants: list[str]) -> str:
    return (
        f"| `{entry['file']}` | {entry['line']} | `{entry['function']}` | "
        f"{'; '.join(variants)} | {len(entry['tests'])} |"
    )


def _rows(paths: Iterable[Path]) -> Iterable[dict]:
    for path in paths:
        with Path(path).open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    yield json.loads(line)
