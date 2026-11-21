"""Turn kill matrices into pseudo-tested functions and the removal candidates to add back."""

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

KILLS = frozenset({"killed", "timeout"})
FINISHED = KILLS | {"survived"}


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


def load_planned(paths: Iterable[Path]) -> dict[str, set[str]]:
    """Merge plan files into the mutant ids planned against each test."""
    planned: dict[str, set[str]] = {}
    for path in paths:
        for run in json.loads(Path(path).read_text(encoding="utf-8"))["runs"]:
            planned.setdefault(run["test"], set()).update(run["mutants"])
    return planned


def load_mutants(paths: Iterable[Path]) -> dict[str, dict]:
    """Merge ``mutants.jsonl`` files by mutant id."""
    return {row["id"]: row for row in _rows(paths)}


def pseudo_report(mutants: dict[str, dict], results: Results) -> dict:
    """Classify each function by whether any covering test kills its extreme variants."""
    valid = results.valid()
    functions: dict[tuple[str, int, str], list[dict]] = {}
    for mutant in mutants.values():
        if mutant["kind"] == "extreme" and mutant["id"] in results.runs:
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


def ablation_report(
    mutants: dict[str, dict],
    results: Results,
    remove: list[str],
    keep: list[str],
    durations: dict[str, float],
    planned: dict[str, set[str]],
) -> dict:
    """Find the mutants only removal candidates kill and the cheapest candidates that cover them.

    A killer outside ``remove`` stays in the suite, so it counts as kept. A candidate not
    added back is removable only when every mutant ``planned`` (from the plan files) runs
    it against was killed by a kept test or run to the end by the candidate; otherwise it
    is unverified, with the reason.
    """
    valid = results.valid()
    remove_set = set(remove)
    kills: dict[str, set[str]] = {}
    lost: dict[str, set[str]] = {}
    for mutant_id in results.runs:
        killers = results.killers(mutant_id, valid)
        for test in killers:
            kills.setdefault(test, set()).add(mutant_id)
        if killers and killers <= remove_set:
            lost[mutant_id] = killers
    add_back = _cover(lost, durations)
    dropped = set(results.dropped())
    chosen = {entry["id"] for entry in add_back}
    unique: dict[str, int] = {}
    for mutant_id in results.runs:
        killers = results.killers(mutant_id, valid)
        if len(killers) == 1:
            (only,) = killers
            unique[only] = unique.get(only, 0) + 1
    exercised = {t for tests in results.runs.values() for t in tests}
    roles = {test: "keep" for test in keep} | {test: "remove" for test in remove}
    kept_kills = {m for m in results.runs if results.killers(m, valid) - remove_set}
    finished: dict[str, set[str]] = {}
    errored: dict[str, set[str]] = {}
    for mutant_id, tests in results.runs.items():
        for test, outcomes in tests.items():
            if "error" in outcomes:
                errored.setdefault(test, set()).add(mutant_id)
            if outcomes & FINISHED:
                finished.setdefault(test, set()).add(mutant_id)
    unverified = {}
    for test in remove_set - chosen:
        needed = planned.get(test, set()) - kept_kills
        reason = _unverified(test, planned, needed, results.baseline, valid, finished, errored)
        if reason is not None:
            unverified[test] = reason
    return {
        "dropped_tests": sorted(dropped),
        "lost_mutants": [
            {**_describe(mutants, mutant_id), "killers": sorted(killers)}
            for mutant_id, killers in sorted(lost.items())
        ],
        "add_back": add_back,
        "removable": sorted(remove_set - chosen - set(unverified)),
        "unverified": [{"id": t, "reason": r} for t, r in sorted(unverified.items())],
        "tests": [
            {
                "id": test,
                "role": roles[test],
                "duration": durations.get(test, 0.0),
                "kills": len(kills.get(test, ())),
                "unique_kills": unique.get(test, 0),
            }
            for test in sorted(roles)
            if test in exercised
        ],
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


def ablation_markdown(report: dict) -> str:
    """Render an ablation report as Markdown tables."""
    lines = [
        "# Mutation ablation",
        "",
        (
            f"{len(report['lost_mutants'])} mutants only removal candidates kill; "
            f"{len(report['add_back'])} candidates added back; "
            f"{len(report['removable'])} removable; "
            f"{len(report['unverified'])} unverified; "
            f"{len(report['dropped_tests'])} tests dropped for a failing baseline."
        ),
        "",
        "## Added back",
        "",
        "| test | duration (s) | lost mutants it covers |",
        "| --- | --- | --- |",
        *(f"| `{e['id']}` | {e['duration']:.3f} | {e['covers']} |" for e in report["add_back"]),
        "",
        "## Removable",
        "",
        *(f"- `{test}`" for test in report["removable"]),
        "",
        "## Unverified",
        "",
        *(f"- `{e['id']}`: {e['reason']}" for e in report["unverified"]),
    ]
    return "\n".join(lines) + "\n"


def _unverified(
    test: str,
    planned: dict[str, set[str]],
    needed: set[str],
    baseline: dict[str, set[str]],
    valid: set[str],
    finished: dict[str, set[str]],
    errored: dict[str, set[str]],
) -> str | None:
    """Return why ``test``'s results cannot show it is redundant, or ``None`` if they can."""
    if not planned.get(test):
        return "no planned mutant"
    if not needed:
        return None
    if test not in baseline:
        return "not run" if test not in finished and test not in errored else "no baseline"
    if test not in valid:
        return "baseline failed"
    if errored.get(test, set()) & needed:
        return "a mutant run ended in error"
    missing = needed - finished.get(test, set())
    if missing:
        return f"{len(missing)} planned mutant runs have no result"
    return None


def _cover(lost: dict[str, set[str]], durations: dict[str, float]) -> list[dict]:
    """Greedy weighted set cover of the lost mutants by their killers."""
    uncovered = set(lost)
    by_test: dict[str, set[str]] = {}
    for mutant_id, killers in lost.items():
        for test in killers:
            by_test.setdefault(test, set()).add(mutant_id)
    chosen = []
    while uncovered:
        test = min(
            by_test,
            key=lambda t: (
                -len(by_test[t] & uncovered) / max(durations.get(t, 0.0), 1e-3),
                durations.get(t, 0.0),
                t,
            ),
        )
        covered = by_test.pop(test) & uncovered
        uncovered -= covered
        chosen.append({"id": test, "duration": durations.get(test, 0.0), "covers": len(covered)})
    return chosen


def _describe(mutants: dict[str, dict], mutant_id: str) -> dict:
    mutant = mutants.get(mutant_id, {})
    return {
        "id": mutant_id,
        "file": mutant.get("file"),
        "line": mutant.get("line"),
        "function": mutant.get("function"),
        "description": mutant.get("description"),
    }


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
