"""Build mutation plans: the mutants to apply and the covering tests each one runs against."""

import ast
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from scripts.test_audit.mutation.analyze import Results
from scripts.test_audit.mutation.extreme import function_variants
from scripts.test_audit.mutation.operators import Mutant, operator_mutants

DEFAULT_TIMEOUT = {"factor": 10.0, "floor": 10.0}
# A mutant here can make a test prune every disposable database on the server, so it
# breaks concurrent runs and its kills are not evidence about the test.
NEVER_MUTATE = frozenset({"app/db/test_database.py"})


@dataclass(frozen=True)
class LineTests:
    """Per-line coverage from ``line-tests.json``: the tests whose ``run`` phase hit each line."""

    ids: list[str]
    durations: dict[str, float]
    lines: dict[str, dict[int, tuple[int, ...]]]

    def covering(self, file: str, lines: Iterable[int]) -> list[str]:
        """Return the tests that executed any of ``lines``, fastest first."""
        by_line = self.lines.get(file, {})
        found = {self.ids[index] for line in lines for index in by_line.get(line, ())}
        return sorted(found, key=lambda test: (self.durations[test], test))


@dataclass
class Plan:
    """Mutants, and for each test the mutants it runs against, plus the per-run deadline."""

    kind: str
    timeout: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_TIMEOUT))
    mutants: dict[str, Mutant] = field(default_factory=dict)
    runs: dict[str, list[str]] = field(default_factory=dict)
    durations: dict[str, float] = field(default_factory=dict)
    unreadable: list[str] = field(default_factory=list)

    def add(self, mutant: Mutant, tests: Sequence[str], durations: dict[str, float]) -> None:
        """Run ``mutant`` against each of ``tests``."""
        if not tests:
            return
        self.mutants[mutant.id] = mutant
        for test in tests:
            self.runs.setdefault(test, []).append(mutant.id)
            self.durations[test] = durations.get(test, 0.0)

    def cost(self) -> float:
        """Return the summed test duration of every run, baselines included."""
        return sum(_weight(self.durations[test], len(ids)) for test, ids in self.runs.items())

    def to_json(self) -> dict:
        """Return the plan as the plugin reads it."""
        return {
            "kind": self.kind,
            "timeout": self.timeout,
            "mutants": [self.mutants[m].plan_entry() for m in sorted(self.mutants)],
            "runs": [
                {"test": test, "duration": self.durations[test], "mutants": self.runs[test]}
                for test in sorted(self.runs)
            ],
        }


def load_line_tests(path: Path, paths: Sequence[str] = ("app",)) -> LineTests:
    """Read ``line-tests.json``, keeping source files under ``paths``."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    ids = [test["id"] for test in data["tests"]]
    durations = {test["id"]: float(test.get("duration") or 0.0) for test in data["tests"]}
    lines = {
        file: {int(line): tuple(tests) for line, tests in by_line.items()}
        for file, by_line in data["lines"].items()
        if file not in NEVER_MUTATE
        and any(file == p or file.startswith(p.rstrip("/") + "/") for p in paths)
    }
    return LineTests(ids, durations, lines)


def pseudo_plan(
    line_tests: LineTests,
    root: Path,
    *,
    first: int = 5,
    survivors: Results | None = None,
    cap: int = 200,
) -> Plan:
    """Plan the extreme variants of every covered function.

    Round one runs each function's ``first`` fastest covering tests. With ``survivors``
    (round-one results), functions whose variants all survived get their remaining
    covering tests, at most ``cap``.
    """
    plan = Plan("pseudo")
    valid = survivors.valid() if survivors is not None else set()
    for file in sorted(line_tests.lines):
        source = _source(root, file, plan)
        if source is None:
            continue
        for function in function_variants(file, source):
            covering = line_tests.covering(file, function.lines)
            if survivors is None:
                chosen = covering[:first]
            else:
                ids = [mutant.id for mutant in function.mutants]
                if not _all_survived(survivors, ids, valid):
                    continue
                ran = {t for i in ids for t in survivors.tested(i)} | set(survivors.dropped())
                chosen = [test for test in covering if test not in ran][:cap]
            for mutant in function.mutants:
                plan.add(mutant, chosen, line_tests.durations)
    return plan


def ablation_plan(
    line_tests: LineTests,
    candidates: dict,
    root: Path,
    *,
    keep_sample: int = 5,
    per_line: int = 2,
    lines_per_test: int | None = None,
    survivors: Results | None = None,
    cap: int = 100,
) -> Plan:
    """Plan operator mutants on the lines that removal candidates execute.

    Round one runs each mutant against every ``remove`` test covering it and the
    ``keep_sample`` fastest ``keep`` tests covering it. With ``lines_per_test``, only the
    lines that are among some ``remove`` test's most distinctive are mutated. With
    ``survivors``, mutants that only ``remove`` tests killed get the remaining covering
    ``keep`` tests, at most ``cap``.
    """
    plan = Plan("ablation")
    remove, keep = set(candidates["remove"]), set(candidates["keep"])
    remove_indices = {i for i, test in enumerate(line_tests.ids) if test in remove}
    valid = survivors.valid() if survivors is not None else set()
    by_file: dict[str, list[Mutant]] = {}
    for file in sorted(line_tests.lines):
        reached = {
            line
            for line, tests in line_tests.lines[file].items()
            if not remove_indices.isdisjoint(tests)
        }
        source = _source(root, file, plan) if reached else None
        if source is not None:
            mutants = operator_mutants(file, source, per_line)
            by_file[file] = [m for m in mutants if not reached.isdisjoint(m.lines)]
    if lines_per_test is not None:
        chosen = distinctive_lines(line_tests, remove_indices, by_file, lines_per_test)
        by_file = {
            file: [m for m in mutants if not chosen.get(file, set()).isdisjoint(m.lines)]
            for file, mutants in by_file.items()
        }
    for file, mutants in by_file.items():
        for mutant in mutants:
            covering = line_tests.covering(file, mutant.lines)
            keeps = [test for test in covering if test in keep]
            if survivors is None:
                chosen_tests = [test for test in covering if test in remove] + keeps[:keep_sample]
            else:
                killers = survivors.killers(mutant.id, valid)
                if not killers or not killers <= remove:
                    continue
                ran = survivors.tested(mutant.id) | set(survivors.dropped())
                chosen_tests = [test for test in keeps if test not in ran][:cap]
            plan.add(mutant, chosen_tests, line_tests.durations)
    return plan


def distinctive_lines(
    line_tests: LineTests,
    tests: set[int],
    mutants: dict[str, list[Mutant]],
    per_test: int,
) -> dict[str, set[int]]:
    """Return the union over ``tests`` of each one's ``per_test`` most distinctive lines.

    A line is more distinctive the fewer tests executed it, ties by path and line. Only
    lines that carry a mutant compete, so no test spends its share on lines with nothing
    to mutate.
    """
    candidates = sorted(
        (len(line_tests.lines[file].get(line, ())), file, line)
        for file, found in mutants.items()
        for line in {line for mutant in found for line in mutant.lines}
    )
    taken = dict.fromkeys(tests, 0)
    open_tests = len(taken)
    chosen: dict[str, set[int]] = {}
    for _, file, line in candidates:
        if not open_tests:
            break
        for test in line_tests.lines[file].get(line, ()):
            if taken.get(test, per_test) < per_test:
                taken[test] += 1
                open_tests -= taken[test] == per_test
                chosen.setdefault(file, set()).add(line)
    return chosen


def split(plan: Plan, shards: int) -> list[Plan]:
    """Split ``plan`` into at most ``shards`` plans of similar summed test duration.

    A test with more work than one shard's share is split across shards; each part keeps
    its own baseline run.
    """
    share = plan.cost() / max(shards, 1)
    units: list[tuple[float, str, list[str]]] = []
    for test, ids in plan.runs.items():
        duration = max(plan.durations[test], 1e-2)
        size = max(1, int(share / duration) - 1) if share > 0 else len(ids)
        for start in range(0, len(ids), size):
            chunk = ids[start : start + size]
            units.append((_weight(plan.durations[test], len(chunk)), test, chunk))
    units.sort(key=lambda unit: (-unit[0], unit[1], unit[2][0]))
    parts = [Plan(plan.kind, timeout=dict(plan.timeout)) for _ in range(max(shards, 1))]
    loads = [0.0] * len(parts)
    for weight, test, chunk in units:
        lightest = min(range(len(parts)), key=lambda k: (loads[k], k))
        loads[lightest] += weight
        for mutant_id in chunk:
            parts[lightest].add(plan.mutants[mutant_id], [test], plan.durations)
    return [part for part in parts if part.runs]


def write_plan(plan: Plan, out: Path, shards: int = 1) -> list[Path]:
    """Write the plan (or its shards) and a pytest ``.args`` file for each.

    Shards of ``plan.json`` are ``plan.0.json``, ``plan.1.json``, and so on. The plugin
    writes ``mutants.jsonl`` beside each run's results.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    parts = split(plan, shards) if shards > 1 else [plan]
    written = []
    for number, part in enumerate(parts):
        path = out if len(parts) == 1 else out.with_name(f"{out.stem}.{number}{out.suffix}")
        with path.open("w", encoding="utf-8") as handle:
            json.dump(part.to_json(), handle, indent=1)
        functions = sorted({test.partition("[")[0] for test in part.runs})
        path.with_suffix(".args").write_text("".join(f"{f}\n" for f in functions), "utf-8")
        written.append(path)
    return written


def _all_survived(results: Results, ids: list[str], valid: set[str]) -> bool:
    if any(results.killers(i, valid) for i in ids):
        return False
    return any(results.survivors(i, valid) for i in ids)


def _source(root: Path, file: str, plan: Plan) -> str | None:
    try:
        source = (root / file).read_text(encoding="utf-8")
        ast.parse(source)
    except (OSError, SyntaxError, ValueError):
        plan.unreadable.append(file)
        return None
    return source


def _weight(duration: float, mutants: int) -> float:
    return max(duration, 1e-2) * (mutants + 1)
