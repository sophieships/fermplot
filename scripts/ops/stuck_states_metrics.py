"""Turn a stuck-state report on stdin into CloudWatch MetricData JSON on stdout.

Usage: stuck_states_metrics.py INSTANCE_ID < report.json

Refuses a report it cannot read, so a broken report never publishes zero.
"""

from __future__ import annotations

import json
import sys
from collections import Counter


class ReportError(ValueError):
    """The report is not a stuck-state report this parser can trust."""


def stuck_counts(text: str) -> dict[str, int]:
    """Return each machine's stuck-row count, checked against the report's rows."""
    try:
        report = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ReportError(f"not JSON: {exc}") from exc
    if not isinstance(report, dict):
        raise ReportError(f"top level is {type(report).__name__}, not an object")
    counts = report.get("counts")
    rows = report.get("rows")
    if not isinstance(counts, dict) or not counts:
        raise ReportError(f"counts is {counts!r}, not a non-empty object")
    if not isinstance(rows, list):
        raise ReportError(f"rows is {type(rows).__name__}, not a list")
    for machine, count in counts.items():
        if not machine or type(count) is not int or count < 0:
            raise ReportError(f"count {count!r} for machine {machine!r} is not a whole number")
    listed = Counter(row.get("machine") if isinstance(row, dict) else None for row in rows)
    counted = Counter({machine: count for machine, count in counts.items() if count})
    if listed != counted:
        raise ReportError(f"rows per machine {dict(listed)} disagree with counts {dict(counted)}")
    return counts


def metric_data(counts: dict[str, int], instance_id: str) -> list[dict[str, object]]:
    """Return one stuck_rows datum per machine, the total and the heartbeat."""
    instance = {"Name": "InstanceId", "Value": instance_id}

    def datum(name: str, value: int, *extra: dict[str, str]) -> dict[str, object]:
        return {
            "MetricName": name, "Dimensions": [instance, *extra], "Value": value, "Unit": "Count",
        }

    return [
        *(
            datum("stuck_rows", count, {"Name": "Machine", "Value": machine})
            for machine, count in sorted(counts.items())
        ),
        datum("stuck_rows", sum(counts.values())),
        datum("stuck_states_reported", 1),
    ]


def main(argv: list[str]) -> int:
    """Print MetricData JSON, or name what is wrong with the report and exit 1."""
    if len(argv) != 2 or not argv[1]:
        print("usage: stuck_states_metrics.py INSTANCE_ID < report.json", file=sys.stderr)
        return 2
    try:
        counts = stuck_counts(sys.stdin.read())
    except ReportError as exc:
        print(f"refusing the stuck-state report: {exc}", file=sys.stderr)
        return 1
    stuck = ", ".join(f"{machine}={count}" for machine, count in sorted(counts.items()) if count)
    print(f"stuck rows: {sum(counts.values())}" + (f" ({stuck})" if stuck else ""), file=sys.stderr)
    print(json.dumps(metric_data(counts, argv[1]), separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
