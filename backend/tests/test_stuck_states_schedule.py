"""The scheduled script publishes the root disk's free space, and counts only from a report it can read."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ops" / "stuck-states-to-cloudwatch.sh"
INSTANCE = "i-0529101d9d28d56be"

STUBS = {
    "docker": 'cat "$STUB_DIR/report"; exit "$(cat "$STUB_DIR/report-status")"\n',
    "curl": f'case "$*" in *instance-id*) echo {INSTANCE} ;; *) echo token ;; esac\n',
    "df": 'printf "     Avail\\n%s\\n" 7945689498\n',
    "aws": (
        'while [ "$#" -gt 0 ]; do\n'
        '  [ "$1" = --metric-data ] && printf "%s\\n" "$2" >> "$STUB_DIR/published"\n'
        "  shift\ndone\n"
    ),
}


def _report(**counts: int) -> str:
    rows = [
        {"machine": machine, "stuck": "owner_absent"}
        for machine, count in counts.items()
        for _ in range(count)
    ]
    return json.dumps({"counts": counts, "rows": rows})


def _publish(
    tmp_path: Path, report: str, status: int = 0, stubs: dict[str, str] | None = None
) -> tuple[int, list[list[dict[str, object]]], str]:
    for name, body in (stubs or STUBS).items():
        stub = tmp_path / name
        stub.write_text("#!/bin/sh\n" + body)
        stub.chmod(0o755)
    (tmp_path / "report").write_text(report)
    (tmp_path / "report-status").write_text(str(status))
    (tmp_path / ".env.prod").touch()
    log = tmp_path / "stuck-states.log"
    completed = subprocess.run(
        [str(SCRIPT)],
        env={
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "STUB_DIR": str(tmp_path),
            "FERMPLOT_DEPLOY_DIR": str(tmp_path),
            "FERMPLOT_STUCK_STATES_LOG": str(log),
        },
        check=False,
    )
    published = tmp_path / "published"
    batches = (
        [json.loads(line) for line in published.read_text().splitlines()]
        if published.exists()
        else []
    )
    return completed.returncode, batches, log.read_text()


def _values(batch: list[dict[str, object]]) -> dict[tuple[str, str], object]:
    values = {}
    for datum in batch:
        dimensions = {d["Name"]: d["Value"] for d in datum["Dimensions"]}
        assert dimensions.pop("InstanceId") == INSTANCE
        values[(datum["MetricName"], dimensions.get("Machine", ""))] = datum["Value"]
    return values


DISK = {("root_disk_free_bytes", ""): 7945689498}


def test_a_report_publishes_each_machine_the_total_and_a_heartbeat(tmp_path: Path):
    returncode, batches, log = _publish(
        tmp_path, _report(response_job=2, ingestion_job=1, corpus_load=0)
    )

    assert returncode == 0, log
    assert [_values(batch) for batch in batches] == [
        DISK,
        {
            ("stuck_rows", "corpus_load"): 0,
            ("stuck_rows", "ingestion_job"): 1,
            ("stuck_rows", "response_job"): 2,
            ("stuck_rows", ""): 3,
            ("stuck_states_reported", ""): 1,
        },
    ]


def test_an_all_clear_report_still_publishes_the_heartbeat(tmp_path: Path):
    returncode, batches, _ = _publish(tmp_path, _report(response_job=0, ingestion_job=0))

    assert returncode == 0
    assert _values(batches[1])[("stuck_states_reported", "")] == 1
    assert _values(batches[1])[("stuck_rows", "")] == 0


@pytest.mark.parametrize(
    ("report", "status"),
    [
        ("Traceback (most recent call last):", 0),
        ("[]", 0),
        (json.dumps({"counts": {}, "rows": []}), 0),
        (json.dumps({"counts": {"response_job": -1}, "rows": []}), 0),
        (json.dumps({"counts": {"response_job": "2"}, "rows": []}), 0),
        (json.dumps({"counts": {"response_job": 2}, "rows": [{"machine": "response_job"}]}), 0),
        (_report(response_job=0), 1),
    ],
)
def test_an_unreadable_report_publishes_only_the_disk(tmp_path: Path, report: str, status: int):
    returncode, batches, log = _publish(tmp_path, report, status)

    assert returncode == 1
    assert [_values(batch) for batch in batches] == [DISK]
    assert "FAILED" in log


def test_an_unreadable_disk_reading_publishes_nothing(tmp_path: Path):
    stubs = {**STUBS, "df": 'printf "     Avail\\n7,40\\n"\n'}
    returncode, batches, log = _publish(tmp_path, _report(response_job=0), stubs=stubs)

    assert returncode == 1
    assert batches == []
    assert "FAILED" in log
