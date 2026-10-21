#!/usr/bin/env python3
"""Fail a pull request whose hand-written change is over CAP lines.

Usage: pr_size.py BASE HEAD [--labels '<json array of label names>']

Counts additions plus deletions between merge-base(BASE, HEAD) and HEAD, with
renames detected, skipping paths whose git attributes say binary, -diff,
linguist-generated or linguist-vendored. The label `size-ok` skips the gate; use
it for file splits, migrations and renames that cannot be smaller. Pass the
labels read from the API: a re-run keeps the original event payload, so labels
from it miss one added after the first run. Re-run the job after adding it.
"""

from __future__ import annotations

import json
import subprocess
import sys

CAP = 600
ESCAPE_LABEL = "size-ok"
SKIP_ATTRS = {("binary", "set"), ("diff", "unset"), ("linguist-generated", "set"),
              ("linguist-generated", "true"), ("linguist-vendored", "set"),
              ("linguist-vendored", "true")}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    base, head = argv[0], argv[1]
    labels: list[str] = []
    if "--labels" in argv:
        raw = argv[argv.index("--labels") + 1]
        labels = [l["name"] if isinstance(l, dict) else l for l in json.loads(raw or "[]")]

    merge_base = git("merge-base", base, head).strip()
    rows = []
    for line in git("diff", "--numstat", "-M", merge_base, head).splitlines():
        added, deleted, path = line.split("\t", 2)
        if added == "-":  # binary per git
            continue
        if " => " in path:  # rename: "old => new" or "dir/{a => b}/f"
            path = path.split(" => ")[-1].replace("}", "") if "{" not in path else _rename_target(path)
        rows.append((path, int(added) + int(deleted)))

    paths = [p for p, _ in rows]
    skip: set[str] = set()
    if paths:
        for line in git("check-attr", "binary", "diff", "linguist-generated", "linguist-vendored", "--", *paths).splitlines():
            path, attr, value = line.rsplit(": ", 2)
            if (attr, value) in SKIP_ATTRS:
                skip.add(path)

    counted = [(p, n) for p, n in rows if p not in skip]
    total = sum(n for _, n in counted)
    skipped_total = sum(n for p, n in rows if p in skip)
    print(f"Hand-written changed lines: {total:,} (cap {CAP:,}); generated or vendored lines not counted: {skipped_total:,}")
    for path, n in sorted(counted, key=lambda r: -r[1])[:10]:
        print(f"  {n:6,}  {path}")

    if total <= CAP:
        return 0
    if ESCAPE_LABEL in labels:
        print(f"Over the cap, allowed by the `{ESCAPE_LABEL}` label.")
        return 0
    print(
        f"\nOver the cap. Split the pull request: land the shared model or refactor first,"
        f"\nthen one vertical slice per PR. If this change cannot be smaller (a file split,"
        f"\na migration, a rename), add the `{ESCAPE_LABEL}` label and re-run this job."
    )
    return 1


def _rename_target(path: str) -> str:
    prefix, rest = path.split("{", 1)
    inside, suffix = rest.split("}", 1)
    return prefix + inside.split(" => ")[1] + suffix


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
