#!/usr/bin/env python3
"""Fail a pull request that loosens scripts/metrics-baseline.json.

Usage: ratchet_guard.py BASE HEAD [--labels '<json array of label names>']

Run from the repository root. Compares HEAD with merge-base(BASE, HEAD). Loosening is any
baseline value moved away from its target or dropped, or an edit to the scripts behind the
ratchet. The label `ratchet-loosen` allows it; only Sophie applies it. CI runs the base
branch's copy of this script, so a pull request cannot change the rules it is checked by.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from metrics_ratchet import run, worse  # noqa: E402

LABEL = "ratchet-loosen"
BASELINE = "scripts/metrics-baseline.json"
RULE_FILES = (
    "scripts/metrics_ratchet.py",
    "scripts/ratchet_guard.py",
)


def loosenings(base: dict, head: dict) -> list[str]:
    """Return one line per way the head baseline is looser than the base baseline."""
    found = []
    for key, old in base.get("metrics", {}).items():
        new = head.get("metrics", {}).get(key)
        if old is not None and (new is None or worse(key, new, old)):
            found.append(f"metric {key}: {old} -> {new}")
    for name, members in base.get("split_groups", {}).items():
        if head.get("split_groups", {}).get(name) != members:
            found.append(f"split_groups {name}: changed or dropped")
    for section in ("ignore_lists", "split_file_coupling"):
        for name, old in base.get(section, {}).items():
            new = head.get(section, {}).get(name)
            if new is None or new > old:
                found.append(f"{section} {name}: {old} -> {new}")
    return found


def refuse_constant(name: str) -> float:
    """Refuse NaN and Infinity, which compare false with every number."""
    raise ValueError(f"{name} is not a number the ratchet can compare")


def baseline_at(rev: str) -> dict:
    """Read the baseline committed at rev; a commit without one has an empty baseline."""
    proc = subprocess.run(["git", "show", f"{rev}:{BASELINE}"], capture_output=True, text=True)
    if proc.returncode != 0:
        return {}
    try:
        return json.loads(proc.stdout, parse_constant=refuse_constant)
    except ValueError as exc:
        raise SystemExit(f"{BASELINE} at {rev}: {exc}") from exc


def main(argv: list[str]) -> int:
    """Compare the two baselines and apply the label."""
    if len(argv) not in (2, 4) or (len(argv) == 4 and argv[2] != "--labels"):
        print(__doc__, file=sys.stderr)
        return 2
    labels = json.loads((argv[3] if len(argv) == 4 else "") or "[]")
    merge_base = run(["git", "merge-base", argv[0], argv[1]], Path.cwd()).strip()
    found = loosenings(baseline_at(merge_base), baseline_at(argv[1]))
    found += [
        f"rule script changed: {path}"
        for path in run(
            ["git", "diff", "--name-only", merge_base, argv[1], "--", *RULE_FILES], Path.cwd()
        ).split()
    ]
    if not found:
        print("The metrics baseline did not loosen.")
        return 0
    listing = "\n  ".join(found)
    if LABEL in labels:
        print(f"The metrics baseline loosened, allowed by the `{LABEL}` label:\n  {listing}")
        return 0
    print(
        f"This pull request loosens scripts/metrics-baseline.json:\n  {listing}\n\n"
        f"Only Sophie applies the `{LABEL}` label that allows it. Re-run the job after she does."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
