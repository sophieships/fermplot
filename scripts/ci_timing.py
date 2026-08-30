#!/usr/bin/env python3
"""Record machine-readable wall-clock timings for local CI lanes.

Two commands, standard library only so it runs before any dependency sync:

    python3 scripts/ci_timing.py run --lane ci-backend-unit -- uv run pytest ...
    python3 scripts/ci_timing.py report [--file .ci-timings/lanes.ndjson]

``run`` executes the command, forwards SIGINT/SIGTERM to it, and appends one JSON
line per invocation to the timing file (``CI_TIMING_FILE``, default
``.ci-timings/lanes.ndjson`` at the repository root, git-ignored). The record is
written on success, failure, and interruption so a broken lane still leaves
evidence. ``report`` prints p50/p95/min/max per lane from that file.

The optional ``--junit`` flag reads a JUnit XML file after the command finishes and
records collected/failed/skipped counts, so a "faster" run that silently collected
fewer tests is visible in the same record.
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
    child = subprocess.Popen(command, cwd=args.cwd or None, start_new_session=True)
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
        "dirty": bool(_git("status", "--porcelain", "--untracked-files=normal")),
        "machine": {
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "runner": os.environ.get("CI_TIMING_RUNNER")
            or ("github-hosted" if os.environ.get("GITHUB_ACTIONS") else "local"),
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
        by_lane.setdefault(record["lane"], []).append(record)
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
    for lane, items in sorted(by_lane.items()):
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


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)

    run_parser = sub.add_parser("run", help="time one lane command")
    run_parser.add_argument("--lane", required=True)
    run_parser.add_argument("--label", help="cold|warm|... (default: CI_TIMING_LABEL or warm)")
    run_parser.add_argument("--cwd", help="working directory for the command")
    run_parser.add_argument("--junit", help="JUnit XML to summarise after the command")
    run_parser.add_argument("--file", help="timing file (default: CI_TIMING_FILE)")
    run_parser.add_argument("command", nargs=argparse.REMAINDER)
    run_parser.set_defaults(func=run)

    report_parser = sub.add_parser("report", help="summarise recorded lanes")
    report_parser.add_argument("--file")
    report_parser.add_argument("--label")
    report_parser.add_argument("--commit")
    report_parser.add_argument("--json", action="store_true")
    report_parser.set_defaults(func=report)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
