#!/usr/bin/env python3
"""Run one CI command beside later workflow steps, then require its result.

``start`` launches the command and returns; ``finish`` waits for it, replays its output and
exits with its exit code. ``finish`` runs the command itself when ``start`` never ran, so a
skipped start cannot skip the check. Standard library only.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def _state(name: str) -> Path:
    root = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir())
    return root / f"ci-background-{name}"


def _command(args: argparse.Namespace) -> list[str]:
    command = list(args.command)
    return command[1:] if command[:1] == ["--"] else command


def start(args: argparse.Namespace) -> int:
    """Launch the command detached from this step, recording its pid and exit code."""
    state = _state(args.name)
    state.mkdir(parents=True, exist_ok=True)
    for stale in ("exit", "pid"):
        (state / stale).unlink(missing_ok=True)
    # No new session: the Actions runner ends a cancelled job's leftover processes by
    # the tracking id they inherit, and that is the only cancellation this command gets.
    with (state / "log").open("wb") as log:
        child = subprocess.Popen(
            ["sh", "-c", '"$@"; echo $? > "$0"', str(state / "exit"), *_command(args)],
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
    (state / "pid").write_text(str(child.pid))
    return 0


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def finish(args: argparse.Namespace) -> int:
    """Wait for the started command and exit with its code."""
    state = _state(args.name)
    if not (state / "pid").exists():
        print(f"ci_background: {args.name} was never started; running it now.", file=sys.stderr)
        return subprocess.run(_command(args)).returncode
    pid = int((state / "pid").read_text())
    while not (state / "exit").exists() and _alive(pid):
        time.sleep(0.2)
    sys.stdout.write((state / "log").read_text(errors="replace"))
    sys.stdout.flush()
    if not (state / "exit").exists():
        print(f"ci_background: {args.name} ended without reporting an exit code.", file=sys.stderr)
        return 1
    return int((state / "exit").read_text().strip() or 1)


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    for action, func in (("start", start), ("finish", finish)):
        action_parser = sub.add_parser(action)
        action_parser.add_argument("name")
        action_parser.add_argument("command", nargs=argparse.REMAINDER)
        action_parser.set_defaults(func=func)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
