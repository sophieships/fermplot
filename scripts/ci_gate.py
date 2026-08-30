#!/usr/bin/env python3
"""Run the local CI lanes as a resource-bounded dependency graph.

``make ci`` calls this; the lanes themselves stay ordinary Make targets so any
one of them can be rerun alone for diagnosis (``make ci-backend-unit``). The
graph below is the single readable map of what depends on what:

* one dependency preparation per ecosystem (``backend-env``, ``frontend-env``)
  runs first, and every lane after it is invoked with ``CI_ENV_READY=1`` so no
  lane re-syncs — the old serial gate installed and uninstalled dependency
  groups between adjacent targets;
* cheap deterministic checks are dispatched first so the first actionable
  failure arrives early;
* each lane declares the CPUs it saturates and the scheduler keeps the sum of
  running weights within ``--cpu-budget`` (default: the machine's logical
  cores), longest expected lane first among what is ready.

Every lane's output is captured and printed as one grouped block when it
finishes, prefixed with its name and exit status, so interleaved logs never hide
which lane failed. SIGINT/SIGTERM is forwarded to every running lane's process
group, remaining lanes are not started, and the exit status is non-zero. One
timing record per lane and one for the whole gate are appended through
scripts/ci_timing.py.

Standard library only: this runs before any dependency sync.
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TIMING = REPO_ROOT / "scripts" / "ci_timing.py"


@dataclass(frozen=True)
class Lane:
    """One Make target in the gate."""

    name: str
    deps: tuple[str, ...] = ()
    cpu: int = 1
    # Expected warm seconds on the reference host; only used to order ready
    # lanes (longest first). Wrong guesses cost scheduling efficiency, never
    # correctness.
    expected: float = 5.0
    # Environment lanes prepare dependencies and are always run when any lane
    # that needs them is selected.
    env: bool = False


LANES: dict[str, Lane] = {
    lane.name: lane
    for lane in (
        Lane("backend-env", cpu=2, expected=3, env=True),
        Lane("frontend-env", cpu=2, expected=2, env=True),
        Lane("ci-compose", expected=1),
        Lane("ci-security", cpu=1, expected=15),
        Lane("ci-backend-docstyle", deps=("backend-env",), expected=1),
        Lane("ci-backend-docs-validate", deps=("backend-env",), expected=2),
        Lane("ci-backend-unit", deps=("backend-env",), cpu=4, expected=18),
        Lane("ci-integration", deps=("backend-env",), cpu=4, expected=40),
        Lane("ci-docs", deps=("backend-env",), cpu=2, expected=20),
        Lane("ci-frontend-static", deps=("frontend-env",), cpu=2, expected=12),
        Lane("ci-frontend-test", deps=("frontend-env",), cpu=4, expected=28),
        # The production build runs with Next's own lint/type passes disabled
        # (Phase 4); the static lane is therefore a hard dependency, and the
        # Makefile only disables those passes when invoked from here.
        Lane(
            "ci-frontend-build",
            deps=("frontend-env", "ci-frontend-static"),
            cpu=4,
            expected=30,
        ),
    )
}

# Public gates expressed as lane sets. `ci` is the complete merge evidence.
GATES: dict[str, tuple[str, ...]] = {
    "ci": tuple(name for name, lane in LANES.items() if not lane.env),
    "ci-fast": tuple(
        name
        for name, lane in LANES.items()
        if not lane.env and name not in {"ci-integration", "ci-security"}
    ),
}

# Aliases accepted from scripts/ci_changed.py --format targets, which names the
# composite frontend target.
ALIASES: dict[str, tuple[str, ...]] = {
    "ci-frontend": ("ci-frontend-static", "ci-frontend-test", "ci-frontend-build"),
    "ci-backend": ("ci-backend-unit", "ci-backend-docstyle", "ci-backend-docs-validate"),
}


def resolve(selected: list[str]) -> list[str]:
    """Expand gate names and aliases, then add every transitive dependency."""
    wanted: list[str] = []
    for name in selected:
        if name in GATES:
            wanted.extend(GATES[name])
        elif name in ALIASES:
            wanted.extend(ALIASES[name])
        elif name in LANES:
            wanted.append(name)
        else:
            raise SystemExit(f"ci_gate: unknown lane {name!r}; known: {', '.join(LANES)}")
    closed: list[str] = []

    def visit(name: str) -> None:
        if name in closed:
            return
        for dep in LANES[name].deps:
            visit(dep)
        closed.append(name)

    for name in wanted:
        visit(name)
    return closed


@dataclass
class Run:
    """Mutable state for one scheduled lane."""

    lane: Lane
    process: subprocess.Popen | None = None
    log: Path | None = None
    started: float = 0.0
    finished: float = 0.0
    exit_code: int | None = None
    thread: threading.Thread | None = None
    done: threading.Event = field(default_factory=threading.Event)


class Gate:
    """Schedule lanes against a CPU budget and report grouped results."""

    def __init__(self, names: list[str], *, cpu_budget: int, label: str, quiet: bool):
        self.runs = {name: Run(LANES[name]) for name in names}
        self.cpu_budget = cpu_budget
        self.label = label
        self.quiet = quiet
        self.cancelled: int | None = None
        self.log_dir = Path(tempfile.mkdtemp(prefix="fermplot-ci-gate-"))
        # Signal handlers run on the main thread and may interrupt scheduling or
        # reporting while this lock is already held. An RLock lets cancel() safely
        # re-enter that critical section instead of deadlocking on Ctrl-C/SIGTERM.
        self.lock = threading.RLock()
        self.wake = threading.Condition(self.lock)

    # -- scheduling -----------------------------------------------------------

    def ready(self) -> list[Run]:
        return sorted(
            (
                run
                for run in self.runs.values()
                if run.process is None
                and run.exit_code is None
                and all(
                    self.runs[dep].exit_code == 0 for dep in run.lane.deps if dep in self.runs
                )
            ),
            key=lambda run: -run.lane.expected,
        )

    def running_cpu(self) -> int:
        return sum(
            run.lane.cpu
            for run in self.runs.values()
            if run.process is not None and run.exit_code is None
        )

    def blocked(self) -> list[Run]:
        """Lanes that can never start because a dependency failed."""
        return [
            run
            for run in self.runs.values()
            if run.process is None
            and run.exit_code is None
            and any(
                (self.runs[dep].exit_code not in (None, 0))
                for dep in run.lane.deps
                if dep in self.runs
            )
        ]

    def start(self, run: Run) -> None:
        run.log = self.log_dir / f"{run.lane.name}.log"
        env = dict(os.environ, CI_ENV_READY="1", CI_TIMING_LABEL=self.label)
        # Lanes invoked from the gate do not re-sync: the env lanes ran first.
        # The frontend build may drop Next's duplicate lint/type pass because
        # ci-frontend-static is a declared dependency above.
        if run.lane.name == "ci-frontend-build":
            env["CI_STATIC_CHECKED"] = "1"
        run.started = time.monotonic()
        handle = run.log.open("w")
        run.process = subprocess.Popen(
            [
                sys.executable,
                str(TIMING),
                "run",
                "--lane",
                run.lane.name,
                "--",
                "make",
                "--no-print-directory",
                run.lane.name,
            ],
            cwd=REPO_ROOT,
            env=env,
            stdout=handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        # A signal can arrive while Popen is creating the process, before cancel()
        # can see it in run.process. Do not let that child escape cancellation.
        if self.cancelled is not None:
            try:
                os.killpg(run.process.pid, self.cancelled)
            except ProcessLookupError:
                pass
        handle.close()
        self.say(f"▶ {run.lane.name}")

        def wait() -> None:
            code = run.process.wait()
            with self.lock:
                run.exit_code = code
                run.finished = time.monotonic()
                self.wake.notify_all()

        run.thread = threading.Thread(target=wait, daemon=True)
        run.thread.start()

    def cancel(self, signum: int) -> None:
        with self.lock:
            self.cancelled = signum
            for run in self.runs.values():
                if run.process is not None and run.exit_code is None:
                    try:
                        os.killpg(run.process.pid, signum)
                    except ProcessLookupError:
                        pass
            self.wake.notify_all()

    def run_all(self) -> int:
        previous = {
            sig: signal.signal(sig, lambda s, _f: self.cancel(s))
            for sig in (signal.SIGINT, signal.SIGTERM)
        }
        reported: set[str] = set()
        try:
            with self.lock:
                while True:
                    if self.cancelled is None:
                        for run in self.ready():
                            if self.cancelled is not None:
                                break
                            if self.running_cpu() + run.lane.cpu > self.cpu_budget and (
                                self.running_cpu() > 0
                            ):
                                continue
                            self.start(run)
                    for run in self.runs.values():
                        if run.exit_code is not None and run.lane.name not in reported:
                            reported.add(run.lane.name)
                            self.report(run)
                    pending = [
                        run
                        for run in self.runs.values()
                        if run.exit_code is None and run.lane.name not in {b.lane.name for b in self.blocked()}
                    ]
                    if not pending or (
                        self.cancelled is not None
                        and not any(run.process is not None and run.exit_code is None for run in self.runs.values())
                    ):
                        break
                    self.wake.wait(timeout=0.5)
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
        return self.summary()

    # -- reporting ------------------------------------------------------------

    def say(self, message: str) -> None:
        print(f"[ci-gate] {message}", file=sys.stderr, flush=True)

    def report(self, run: Run) -> None:
        seconds = run.finished - run.started
        ok = run.exit_code == 0
        status = "ok" if ok else f"FAILED exit={run.exit_code}"
        self.say(f"{'✓' if ok else '✗'} {run.lane.name} {seconds:.1f}s {status}")
        if run.log is not None and (not ok or not self.quiet):
            print(f"\n===== {run.lane.name} ({status}) =====")
            sys.stdout.write(run.log.read_text(errors="replace"))
            print(f"===== end {run.lane.name} =====\n", flush=True)

    def summary(self) -> int:
        failed = [run for run in self.runs.values() if run.exit_code not in (None, 0)]
        skipped = [run for run in self.runs.values() if run.exit_code is None]
        width = max(len(name) for name in self.runs) + 2
        print("\n[ci-gate] lane summary", file=sys.stderr)
        for run in sorted(self.runs.values(), key=lambda r: r.started or 1e18):
            if run.exit_code is None:
                line = f"  {run.lane.name:<{width}} not run"
            else:
                line = (
                    f"  {run.lane.name:<{width}}{run.finished - run.started:7.1f}s  "
                    f"{'ok' if run.exit_code == 0 else f'FAILED (exit {run.exit_code})'}"
                )
            print(line, file=sys.stderr)
        print(f"  logs: {self.log_dir}", file=sys.stderr)
        if self.cancelled is not None:
            self.say(f"cancelled by {signal.Signals(self.cancelled).name}")
            return 130
        if failed:
            self.say("FAILED: " + ", ".join(run.lane.name for run in failed))
            if skipped:
                self.say("not run (dependency failed): " + ", ".join(r.lane.name for r in skipped))
            return 1
        self.say("all lanes passed")
        return 0


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "lanes",
        nargs="*",
        default=["ci"],
        help="gates, aliases or lanes to run (default: ci)",
    )
    parser.add_argument("--cpu-budget", type=int, default=os.cpu_count() or 4)
    parser.add_argument("--label", default=os.environ.get("CI_TIMING_LABEL", "warm"))
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="print only failing lanes' output (default: every lane's output, grouped)",
    )
    parser.add_argument("--list", action="store_true", help="print the resolved lane order")
    args = parser.parse_args(argv)

    names = resolve(args.lanes)
    if args.list:
        for name in names:
            lane = LANES[name]
            deps = f" <- {', '.join(lane.deps)}" if lane.deps else ""
            print(f"{name} (cpu={lane.cpu}, ~{lane.expected:g}s){deps}")
        return 0

    started = time.monotonic()
    gate = Gate(names, cpu_budget=args.cpu_budget, label=args.label, quiet=args.quiet)
    gate.say(
        f"running {len(names)} lanes on a {args.cpu_budget}-cpu budget: " + ", ".join(names)
    )
    code = gate.run_all()
    gate.say(f"total {time.monotonic() - started:.1f}s")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
