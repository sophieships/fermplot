#!/usr/bin/env python3
"""Record machine-readable wall-clock timings for CI lanes.

``run`` executes a command and appends one JSON line to ``CI_TIMING_FILE`` (default
``.ci-timings/lanes.ndjson``); ``report`` prints per-lane percentiles. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import signal
import statistics
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FILE = REPO_ROOT / ".ci-timings" / "lanes.ndjson"


def _git(*args: str) -> str:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""


def _junit_counts(path: Path) -> dict[str, int] | None:
    """Summarise a JUnit XML file; pytest and Vitest both emit this shape."""
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return None
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    for suite in suites:
        for key in totals:
            totals[key] += int(suite.get(key, 0) or 0)
    return totals


def _record_path(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    return Path(os.environ.get("CI_TIMING_FILE") or DEFAULT_FILE)


def pytest_configure(config):
    """Record pytest phases on the controller, including reports from xdist workers."""
    if not os.environ.get("CI_TIMING_LANE"):
        import pytest

        raise pytest.UsageError(
            "ci_timing requires CI_TIMING_LANE; use ci_timing.py run --lane NAME"
        )
    config.pluginmanager.register(TestTimings(config), "ci-test-timings")


class TestTimings:
    """Persist reports as they arrive so failed or interrupted runs retain evidence."""

    def __init__(self, config):
        self.worker = getattr(config, "workerinput", {}).get("workerid", "main")
        self.deselected = 0
        self.path = _record_path(None).with_name(
            f"{os.environ['CI_TIMING_LANE']}-phases.ndjson"
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.worker == "main":
            self.path.write_text("")

    def pytest_deselected(self, items):
        """Count tests excluded during collection independently on each worker."""
        self.deselected += len(items)

    def pytest_collection_finish(self, session):
        """Save collection counts; worker copies represent the same suite."""
        path = self.path.with_name(f"{os.environ['CI_TIMING_LANE']}-{self.worker}-collection.json")
        path.write_text(json.dumps({
            "worker": self.worker,
            "collected": len(session.items) + self.deselected,
            "selected": len(session.items),
            "deselected": self.deselected,
        }) + "\n")

    def pytest_runtest_logreport(self, report):
        """Save phase timing without test output or fixture values."""
        if self.worker != "main":
            return
        with self.path.open("a") as handle:
            handle.write(json.dumps({
                "nodeid": report.nodeid,
                "phase": report.when,
                "outcome": report.outcome,
                "seconds": report.duration,
                "started_at": report.start,
                "finished_at": report.stop,
                "worker": getattr(report, "worker_id", "main"),
            }) + "\n")


def run(args: argparse.Namespace) -> int:
    """Run one lane command and append its timing record."""
    command = list(args.command)
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        print("ci_timing: a command is required after --", file=sys.stderr)
        return 2

    started = time.monotonic()
    started_at = datetime.now(timezone.utc)
    # A new process group so a forwarded signal reaches the whole lane (uv -> pytest ->
    # xdist workers), not just the immediate child.
    env = dict(os.environ, CI_TIMING_LANE=args.lane)
    if args.file:
        env["CI_TIMING_FILE"] = str(Path(args.file).resolve())
    child = subprocess.Popen(command, cwd=args.cwd or None, env=env, start_new_session=True)
    interrupted: int | None = None

    def forward(signum, _frame):
        nonlocal interrupted
        interrupted = signum
        try:
            os.killpg(child.pid, signum)
        except ProcessLookupError:
            pass

    previous = {sig: signal.signal(sig, forward) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        exit_code = child.wait()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    elapsed = time.monotonic() - started

    record = {
        "lane": args.lane,
        "label": args.label or os.environ.get("CI_TIMING_LABEL") or "warm",
        "command": command,
        "cwd": args.cwd or os.getcwd(),
        "commit": _git("rev-parse", "--short", "HEAD"),
        "source_sha": _git("rev-parse", "HEAD"),
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "invocation": os.environ.get("SCIENTIFIC_REGRESSION_INVOCATION"),
        "workload": os.environ.get("CI_TIMING_WORKLOAD", "unspecified"),
        "cache_state": os.environ.get("CI_TIMING_CACHE_STATE") or (
            "persistent-unmeasured"
            if os.environ.get("RUNNER_ENVIRONMENT") == "self-hosted" else "unmeasured"
        ),
        "workers": args.workers,
        "dirty": bool(_git("status", "--porcelain", "--untracked-files=normal")),
        "machine": {
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "runner": os.environ.get("CI_TIMING_RUNNER")
            or os.environ.get("RUNNER_NAME", "local"),
            "environment": os.environ.get("RUNNER_ENVIRONMENT", "local"),
        },
        "started_at": started_at.isoformat(),
        "seconds": round(elapsed, 3),
        "exit_code": exit_code,
        "interrupted": signal.Signals(interrupted).name if interrupted else None,
    }
    if args.junit:
        record["junit"] = _junit_counts(Path(args.junit))

    path = _record_path(args.file)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        handle.write(json.dumps(record) + "\n")
    status = "ok" if exit_code == 0 else f"exit={exit_code}"
    print(f"[ci-timing] {args.lane}: {elapsed:.2f}s ({status})", file=sys.stderr)
    return exit_code


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    index = round((len(ordered) - 1) * fraction)
    return ordered[index]


def report(args: argparse.Namespace) -> int:
    """Print per-lane percentiles from the timing file."""
    path = _record_path(args.file)
    if not path.exists():
        print(f"ci_timing: no records at {path}", file=sys.stderr)
        return 1
    records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if args.label:
        records = [record for record in records if record.get("label") == args.label]
    if args.commit:
        records = [record for record in records if record.get("commit") == args.commit]
    by_lane: dict[str, list[dict]] = {}
    for record in records:
        cohort = json.dumps({
            "lane": record["lane"],
            "machine": record.get("machine"),
            "workers": record.get("workers"),
            "label": record.get("label"),
            "cache_state": record.get("cache_state", "unmeasured"),
            "workload": record.get("workload", "unspecified"),
        }, sort_keys=True)
        by_lane.setdefault(cohort, []).append(record)
    if args.json:
        summary = {}
        for lane, items in sorted(by_lane.items()):
            green = [item["seconds"] for item in items if item["exit_code"] == 0]
            summary[lane] = {
                "runs": len(items),
                "green": len(green),
                "p50": statistics.median(green) if green else None,
                "p95": _percentile(green, 0.95) if green else None,
                "min": min(green) if green else None,
                "max": max(green) if green else None,
            }
        print(json.dumps(summary, indent=2))
        return 0
    print(f"{'lane':<28}{'runs':>5}{'green':>6}{'p50':>9}{'p95':>9}{'min':>9}{'max':>9}")
    for cohort, items in sorted(by_lane.items()):
        details = json.loads(cohort)
        lane = details.pop("lane")
        print(json.dumps(details, sort_keys=True))
        green = [item["seconds"] for item in items if item["exit_code"] == 0]
        if not green:
            print(f"{lane:<28}{len(items):>5}{0:>6}{'-':>9}{'-':>9}{'-':>9}{'-':>9}")
            continue
        print(
            f"{lane:<28}{len(items):>5}{len(green):>6}"
            f"{statistics.median(green):>9.2f}{_percentile(green, 0.95):>9.2f}"
            f"{min(green):>9.2f}{max(green):>9.2f}"
        )
    return 0


def _seconds(start: str | None, end: str | None) -> float | None:
    if not start or not end:
        return None
    value = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
    return value if value >= 0 else None


def summarize_github_run(workflow: dict, jobs: list[dict], gate_name: str) -> dict:
    """Separate API job creation-to-start waits from allocated runner execution."""
    rows = []
    for job in jobs:
        ran = bool(job.get("runner_name")) and job["conclusion"] != "skipped"
        rows.append({
            **{key: job.get(key) for key in (
                "id", "name", "status", "conclusion", "runner_name", "labels",
                "created_at", "started_at", "completed_at",
            )},
            "queue_seconds": _seconds(job.get("created_at"), job.get("started_at"))
            if ran else None,
            "execution_seconds": _seconds(job.get("started_at"), job.get("completed_at"))
            if ran else None,
            "steps": [{
                "name": step["name"], "conclusion": step["conclusion"],
                "seconds": _seconds(step.get("started_at"), step.get("completed_at"))
                if step["conclusion"] != "skipped" else None,
            } for step in job.get("steps", [])],
        })
    gate = next((row for row in rows if row["name"] == gate_name), None)
    return {
        **{key: workflow.get(key) for key in (
            "id", "head_sha", "run_attempt", "event", "status", "conclusion", "html_url",
            "created_at", "run_started_at",
        )},
        "queue_definition": "job created_at to started_at; includes runner startup",
        "jobs": rows,
        "runner_seconds": sum(row["execution_seconds"] or 0 for row in rows),
        "final_gate_queue_seconds": gate["queue_seconds"] if gate else None,
        "attempt_to_gate_seconds": _seconds(
            workflow["created_at"] if workflow["run_attempt"] == 1
            else workflow["run_started_at"],
            gate["completed_at"],
        ) if gate and gate["execution_seconds"] is not None else None,
    }


def github_run(args: argparse.Namespace) -> int:
    """Fetch one completed attempt through gh and retain its job and step timings."""
    endpoint = f"repos/{args.repo}/actions/runs/{args.run_id}"
    if args.attempt:
        endpoint += f"/attempts/{args.attempt}"
    workflow = json.loads(subprocess.check_output(["gh", "api", endpoint], text=True))
    if workflow["status"] != "completed":
        print("ci_timing: wait for the run to complete before reporting", file=sys.stderr)
        return 1
    endpoint = (
        f"repos/{args.repo}/actions/runs/{args.run_id}"
        f"/attempts/{workflow['run_attempt']}/jobs?per_page=100"
    )
    pages = json.loads(subprocess.check_output(
        ["gh", "api", "--paginate", "--slurp", endpoint], text=True,
    ))
    jobs = [job for page in pages for job in page["jobs"]]
    print(json.dumps(summarize_github_run(workflow, jobs, args.gate_name), indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)

    run_parser = sub.add_parser("run", help="time one lane command")
    run_parser.add_argument("--lane", required=True)
    run_parser.add_argument("--label", help="cold|warm|... (default: CI_TIMING_LABEL or warm)")
    run_parser.add_argument("--cwd", help="working directory for the command")
    run_parser.add_argument("--junit", help="JUnit XML to summarise after the command")
    run_parser.add_argument("--workers", type=int, help="configured test worker count")
    run_parser.add_argument("--file", help="timing file (default: CI_TIMING_FILE)")
    run_parser.add_argument("command", nargs=argparse.REMAINDER)
    run_parser.set_defaults(func=run)

    report_parser = sub.add_parser("report", help="summarise recorded lanes")
    report_parser.add_argument("--file")
    report_parser.add_argument("--label")
    report_parser.add_argument("--commit")
    report_parser.add_argument("--json", action="store_true")
    report_parser.set_defaults(func=report)

    github_parser = sub.add_parser("github-run", help="report a completed GitHub run attempt")
    github_parser.add_argument("--repo", required=True, help="owner/repository")
    github_parser.add_argument("--run-id", required=True, type=int)
    github_parser.add_argument("--attempt", type=int, help="default: latest attempt")
    github_parser.add_argument("--gate-name", default="CI success")
    github_parser.set_defaults(func=github_run)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
