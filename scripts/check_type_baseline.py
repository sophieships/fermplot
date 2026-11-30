#!/usr/bin/env python3
"""Fail when either type-check baseline count exceeds its recorded metric.

``backend/ty-baseline.json`` lists the type errors ``ty`` already knows about, so a
change could hide a new error by rewriting it. Separate metrics for app and test errors
keep both counts moving toward zero independently. ``--count`` prints assignments for
``make types-baseline`` to record.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINE = "backend/ty-baseline.json"
RECORDED = "scripts/metrics-baseline.json"
METRICS = {"app/": "backend.type_errors", "tests/": "backend.test_type_errors"}


def count_errors(root: Path) -> dict[str, int]:
    """Return the baseline error count for each metric."""
    files = json.loads((root / BASELINE).read_text())["files"]
    return {
        metric: sum(len(errors) for path, errors in files.items() if path.startswith(prefix))
        for prefix, metric in METRICS.items()
    }


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--count", action="store_true")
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
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
