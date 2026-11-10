#!/usr/bin/env python3
"""Fail when the type-check baseline holds more errors than the recorded metric allows.

``backend/ty-baseline.json`` lists the type errors ``ty`` already knows about, so a
change could hide a new error by rewriting it. The count is therefore held to
``backend.type_errors`` in ``scripts/metrics-baseline.json``, which repo-gates lets move
only towards zero. ``--count`` prints the count for ``make types-baseline`` to record.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINE = "backend/ty-baseline.json"
RECORDED = "scripts/metrics-baseline.json"
METRIC = "backend.type_errors"


def count_errors(root: Path) -> int:
    """Return how many errors the baseline under ``root`` holds."""
    files = json.loads((root / BASELINE).read_text())["files"]
    return sum(len(errors) for errors in files.values())


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--count", action="store_true")
    args = parser.parse_args(argv)

    count = count_errors(args.root)
    if args.count:
        print(count)
        return 0
    allowed = json.loads((args.root / RECORDED).read_text())["metrics"][METRIC]
    if count > allowed:
        print(
            f"{BASELINE} holds {count} type errors and {METRIC} allows {allowed:g}."
            " Fix the new errors; the baseline only shrinks.",
            file=sys.stderr,
        )
        return 1
    print(f"{METRIC}: {count} (recorded {allowed:g})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
