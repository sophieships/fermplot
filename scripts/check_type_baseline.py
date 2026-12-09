#!/usr/bin/env python3
"""Fail when the type-check baseline grows past its recorded metric or lists stale errors.

``backend/ty-baseline.json`` lists the type errors ``ty`` already knows about, so a
change could hide a new error by rewriting it. Test errors and every other file's errors
have separate metrics, so both counts move toward zero independently. ``--count`` prints
assignments for ``make types-baseline`` to record.

``ty`` matches a listed error by file, rule and column span, not by line, so a listed
error that is gone would hide a new error of the same shape anywhere in its file.
``--fresh`` takes a baseline ``ty`` has just regenerated and fails when the committed
baseline lists an error the fresh one does not.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINE = "backend/ty-baseline.json"
RECORDED = "scripts/metrics-baseline.json"
TESTS = "tests/"


def _files(path: Path) -> dict[str, list[dict[str, object]]]:
    return json.loads(path.read_text())["files"]


def count_errors(root: Path) -> dict[str, int]:
    """Return the baseline error count for each metric."""
    files = _files(root / BASELINE)
    tests = sum(len(errors) for path, errors in files.items() if path.startswith(TESTS))
    total = sum(len(errors) for errors in files.values())
    return {"backend.type_errors": total - tests, "backend.test_type_errors": tests}


def stale_errors(root: Path, fresh: Path) -> dict[str, int]:
    """Return, for each file, how many listed errors the fresh baseline no longer holds."""
    committed = _files(root / BASELINE)
    current = _files(fresh)
    stale = {}
    for path, errors in committed.items():
        listed = Counter(tuple(sorted(error.items())) for error in errors)
        listed.subtract(tuple(sorted(error.items())) for error in current.get(path, []))
        gone = sum(count for count in listed.values() if count > 0)
        if gone:
            stale[path] = gone
    return stale


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--count", action="store_true")
    parser.add_argument("--fresh", type=Path)
    args = parser.parse_args(argv)

    counts = count_errors(args.root)
    if args.count:
        for metric, count in counts.items():
            print(f"{metric}={count}")
        return 0
    recorded = json.loads((args.root / RECORDED).read_text())["metrics"]
    failed = False
    for metric, count in counts.items():
        allowed = recorded[metric]
        if count > allowed:
            print(
                f"{BASELINE} holds {count} type errors for {metric}, which allows {allowed:g}."
                " Fix the new errors; the baseline only shrinks.",
                file=sys.stderr,
            )
            failed = True
        else:
            print(f"{metric}: {count} (recorded {allowed:g})")
    if args.fresh is not None:
        stale = stale_errors(args.root, args.fresh)
        if stale:
            print(
                f"{BASELINE} lists {sum(stale.values())} type errors that ty no longer reports."
                " A listed error that is gone hides a new error of the same shape in its file."
                " Run `make types-baseline` and commit the result. Files:",
                file=sys.stderr,
            )
            for path, gone in sorted(stale.items()):
                print(f"  {path}: {gone}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
