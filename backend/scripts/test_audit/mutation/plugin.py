"""Pytest plugin that runs every planned test once per mutant and records each outcome.

Load it with ``-p scripts.test_audit.mutation.plugin``; ``TEST_AUDIT_PLAN`` names the plan
and ``TEST_AUDIT_RESULTS`` the ``results.jsonl`` the controller writes. Each planned test
gains a ``baseline`` run and one run per mutant; nothing else is collected.
"""

import json
import os
import re
import signal
import threading
from collections import Counter
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import IO, TypedDict

import pytest

from scripts.test_audit.mutation.extreme import Mutant
from scripts.test_audit.mutation.swap import Activation, MutantError, Swapper

PARAM = "_test_audit_mutant"
BASELINE = "baseline"
FLAG = "test_audit_flag"
_SUFFIX = re.compile(r"(\[|-)(baseline|m\d+)\]$")


class MutantTimeout(BaseException):
    """Raised by the per-run alarm; a ``BaseException`` so ``except Exception`` cannot hide it."""


class _RunState(TypedDict):
    phases: dict[str | None, str]
    flags: set[object]


def split_nodeid(nodeid: str) -> tuple[str, str] | None:
    """Return the planned test id and the run (``baseline`` or ``m<n>``) of a node id."""
    match = _SUFFIX.search(nodeid)
    if match is None:
        return None
    base = nodeid[: match.start()]
    return (base if match.group(1) == "[" else base + "]"), match.group(2)


def mutants_path(results: Path) -> Path:
    """Return where the controller writes ``mutants.jsonl`` for these results."""
    configured = os.environ.get("TEST_AUDIT_MUTANTS")
    if configured is not None and configured != "":
        return Path(configured)
    if results.name.endswith("results.jsonl"):
        return results.with_name(results.name.removesuffix("results.jsonl") + "mutants.jsonl")
    return results.with_name(results.stem + ".mutants.jsonl")


def pytest_configure(config: pytest.Config) -> None:
    """Register the runner when ``TEST_AUDIT_PLAN`` names a plan."""
    plan = os.environ.get("TEST_AUDIT_PLAN")
    if plan is not None and plan != "":
        config.pluginmanager.register(MutationRunner(config, Path(plan)), "test_audit_mutation")


class MutationRunner:
    """Parametrizes planned tests with their mutants, swaps each in, and records outcomes."""

    def __init__(self, config: pytest.Config, plan_path: Path) -> None:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.mutants = {entry["id"]: Mutant.from_entry(entry) for entry in plan["mutants"]}
        params = {mutant_id: f"m{n}" for n, mutant_id in enumerate(sorted(self.mutants))}
        self.by_param = {param: self.mutants[mutant_id] for mutant_id, param in params.items()}
        self.runs = {run["test"]: {params[m] for m in run["mutants"]} for run in plan["runs"]}
        self.durations = {run["test"]: float(run["duration"]) for run in plan["runs"]}
        self.factor = float(plan["timeout"]["factor"])
        self.floor = float(plan["timeout"]["floor"])
        self.by_function: dict[str, set[str]] = {}
        for test, test_params in self.runs.items():
            self.by_function.setdefault(test.partition("[")[0], set()).update(test_params)
        self.swapper = Swapper(config.rootpath)
        self.item: pytest.Item | None = None
        self.mutant: Mutant | None = None
        self.activation: Activation | None = None
        self.armed = False
        self.in_phase = False
        self.restore_alarm: Callable[[], None] | None = None
        self.counts: Counter[str] = Counter()
        self.pending: dict[str, _RunState] = {}
        self.output: IO[str] | None = None
        config.args = _unbracketed(config.args)
        if not hasattr(config, "workerinput"):
            results = Path(
                os.environ.get("TEST_AUDIT_RESULTS")
                or plan_path.with_name(plan_path.stem + ".results.jsonl")
            )
            results.parent.mkdir(parents=True, exist_ok=True)
            with mutants_path(results).open("w", encoding="utf-8") as handle:
                for mutant_id in sorted(self.mutants):
                    _write_row(handle, self.mutants[mutant_id].record())
            self.output = results.open("w", encoding="utf-8")

    @pytest.hookimpl(trylast=True)
    def pytest_generate_tests(self, metafunc: pytest.Metafunc) -> None:
        """Add a ``baseline`` run and one run per planned mutant to planned test functions."""
        params = self.by_function.get(metafunc.definition.nodeid)
        if params is None:
            return
        values = [BASELINE, *sorted(params, key=lambda p: int(p[1:]))]
        metafunc.fixturenames.append(PARAM)
        metafunc.parametrize(PARAM, values, ids=values)

    def pytest_collection_modifyitems(
        self, config: pytest.Config, items: list[pytest.Item]
    ) -> None:
        """Deselect every run the plan does not ask for."""
        kept, dropped = [], []
        for item in items:
            callspec = getattr(item, "callspec", None)
            value = callspec.params.get(PARAM) if callspec is not None else None
            parsed = split_nodeid(item.nodeid) if value is not None else None
            planned = parsed is not None and parsed[0] in self.runs
            if planned and (value == BASELINE or value in self.runs[parsed[0]]):
                kept.append(item)
            else:
                dropped.append(item)
        if dropped:
            config.hook.pytest_deselected(items=dropped)
            items[:] = kept

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_setup(self, item: pytest.Item):
        """Compile the run's mutant before any fixture is set up."""
        self.item = item
        parsed = split_nodeid(item.nodeid)
        self.mutant = self.by_param.get(parsed[1]) if parsed is not None else None
        if self.mutant is not None:
            try:
                self.swapper.prepare(self.mutant)
            except MutantError as exc:
                self._unusable(exc)
        self.in_phase = True
        try:
            return (yield)
        finally:
            self.in_phase = False

    @pytest.hookimpl(wrapper=True)
    def pytest_fixture_setup(self, fixturedef, request):
        """Keep the mutant active for function-scoped fixtures and out of wider ones."""
        if self.mutant is None:
            return (yield)
        if fixturedef.scope == "function":
            self._activate()
            return (yield)
        was_active = self.activation is not None
        self._deactivate()
        try:
            return (yield)
        finally:
            if was_active:
                self._activate()

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_call(self, item: pytest.Item):
        """Run the test body with the mutant active, then restore the original code."""
        self._activate()
        if self.activation is not None:
            item.user_properties.append((FLAG, "active"))
        self.in_phase = True
        try:
            return (yield)
        finally:
            self.in_phase = False
            self._deactivate()

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_teardown(self, item: pytest.Item, nextitem):
        """Tear fixtures down against the original code."""
        self._deactivate()
        try:
            return (yield)
        finally:
            self.item = None
            self.mutant = None

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        """Write one row per finished run; only the controller sees every report."""
        if self.output is None:
            return
        parsed = split_nodeid(report.nodeid)
        if parsed is None:
            return
        state = self.pending.setdefault(report.nodeid, {"phases": {}, "flags": set()})
        state["phases"][report.when] = report.outcome
        state["flags"].update(value for name, value in report.user_properties if name == FLAG)
        if report.when not in ("teardown", "???"):
            return
        del self.pending[report.nodeid]
        test, run = parsed
        mutant = self.by_param.get(run)
        if run == BASELINE:
            mutant_id = BASELINE
            clean = set(state["phases"].values()) == {"passed"} and "call" in state["phases"]
            outcome = "passed" if clean else "failed"
        elif mutant is not None:
            mutant_id = mutant.id
            outcome = _mutant_outcome(state["phases"], state["flags"])
        else:
            return
        self.counts[outcome] += 1
        _write_row(self.output, {"mutant": mutant_id, "test": test, "outcome": outcome})
        self.output.flush()

    def pytest_terminal_summary(self, terminalreporter) -> None:
        """Print how many runs ended in each outcome."""
        if self.output is not None:
            summary = ", ".join(f"{name} {count}" for name, count in sorted(self.counts.items()))
            terminalreporter.write_line(f"test audit mutation runs: {summary or 'none'}")

    def pytest_unconfigure(self, config: pytest.Config) -> None:
        """Restore any code still swapped and close the results file."""
        self._deactivate()
        if self.output is not None:
            self.output.close()
            self.output = None

    def _activate(self) -> None:
        if self.mutant is None or self.activation is not None:
            return
        try:
            self.activation = self.swapper.activate(self.mutant)
        except MutantError as exc:
            self._unusable(exc)
        self._arm()

    def _deactivate(self) -> None:
        while True:
            try:
                self.armed = False
                break
            except MutantTimeout:
                continue
        if self.restore_alarm is not None:
            self.restore_alarm()
            self.restore_alarm = None
        if self.activation is not None:
            self.activation.restore()
            self.activation = None

    def _unusable(self, exc: MutantError) -> None:
        assert self.item is not None
        self.item.user_properties.append((FLAG, "error"))
        self.mutant = None
        pytest.skip(f"mutant not applied: {exc}")

    def _arm(self) -> None:
        if self.item is None or threading.current_thread() is not threading.main_thread():
            return
        parsed = split_nodeid(self.item.nodeid)
        duration = self.durations.get(parsed[0], 0.0) if parsed is not None else 0.0
        deadline = max(self.floor, self.factor * duration)
        previous_handler = signal.signal(signal.SIGALRM, self._alarm) or signal.SIG_DFL

        def restore_alarm() -> None:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous_handler)

        self.restore_alarm = restore_alarm
        self.armed = True
        signal.setitimer(signal.ITIMER_REAL, deadline, 1.0)

    def _alarm(self, signum: int, frame: object) -> None:
        if not (self.armed and self.in_phase):
            return
        if self.item is not None and (FLAG, "timeout") not in self.item.user_properties:
            self.item.user_properties.append((FLAG, "timeout"))
        raise MutantTimeout("mutant ran past its deadline")


def _mutant_outcome(phases: Mapping[str | None, str], flags: set[object]) -> str:
    """Judge a mutant run by its call phase alone, and only if the mutant was live in it.

    A failure before the call (a session fixture on another worker, a broken setup) says
    nothing about the mutant, and neither does a skip, so both are ``error``.
    """
    if "error" in flags or "active" not in flags or phases.get("setup") != "passed":
        return "error"
    if "timeout" in flags:
        return "timeout"
    if phases.get("call") == "failed":
        return "killed"
    if phases.get("call") == "passed" and phases.get("teardown") == "passed":
        return "survived"
    return "error"


def _unbracketed(args: list[str]) -> list[str]:
    """Drop parameter ids from node-id arguments, since every run gains another parameter."""
    seen: dict[str, None] = {}
    for arg in args:
        node, bracket, _ = arg.partition("[")
        if bracket and "::" in node and arg.endswith("]"):
            arg = node
        seen.setdefault(arg, None)
    return list(seen)


def _write_row(handle: IO[str], row: Mapping[str, object]) -> None:
    json.dump(row, handle, separators=(",", ":"))
    handle.write("\n")
