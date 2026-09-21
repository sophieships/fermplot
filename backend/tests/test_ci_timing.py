"""Exercise timing evidence with real pytest workers and failed test phases."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci_timing.py"
SPEC = importlib.util.spec_from_file_location("ci_timing", SCRIPT)
timing = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(timing)


def test_failed_tests_retain_phase_counts_and_runner_metadata(tmp_path):
    """A failed parallel suite retains counts and each test phase."""
    workers = 2
    (tmp_path / "test_sample.py").write_text(
        "import pytest\n"
        "@pytest.fixture\n"
        "def broken():\n"
        "    raise RuntimeError('setup failed')\n"
        "def test_pass():\n"
        "    pass\n"
        "def test_fail():\n"
        "    assert False\n"
        "def test_setup(broken):\n"
        "    pass\n"
        "@pytest.mark.skip(reason='example skip')\n"
        "def test_skip():\n"
        "    pass\n"
        "def test_unselected():\n"
        "    pass\n"
    )
    record_path = tmp_path / "evidence" / "lanes.ndjson"
    junit = tmp_path / "evidence" / "unit.xml"
    env = dict(os.environ, PYTHONPATH=str(SCRIPT.parent), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
               RUNNER_NAME="profile-runner", RUNNER_ENVIRONMENT="self-hosted",
               GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="2")
    env.pop("PYTEST_ADDOPTS", None)
    result = subprocess.run([
        sys.executable, str(SCRIPT), "run", "--lane", "unit", "--workers", str(workers),
        "--file", str(record_path), "--junit", str(junit), "--cwd", str(tmp_path), "--",
        sys.executable, "-m", "pytest", "-p", "ci_timing", "-p", "xdist.plugin",
        "-n", str(workers), "--junitxml", str(junit), "-k", "not unselected",
    ], env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 1, result.stdout + result.stderr
    record = json.loads(record_path.read_text())
    assert record["exit_code"] == 1
    assert record["workers"] == workers
    assert record["machine"]["runner"] == "profile-runner"
    assert record["machine"]["environment"] == "self-hosted"
    assert record["run_attempt"] == "2"
    assert record["junit"] == {"tests": 4, "failures": 1, "errors": 1, "skipped": 1}
    phases = [json.loads(line) for line in record_path.with_name("unit-phases.ndjson")
              .read_text().splitlines()]
    passed = [row for row in phases if row["nodeid"] == "test_sample.py::test_pass"]
    assert [row["phase"] for row in passed] == ["setup", "call", "teardown"]
    assert all(row["seconds"] >= 0 and row["finished_at"] >= row["started_at"]
               for row in phases)
    assert any(row["phase"] == "setup" and row["outcome"] == "failed" for row in phases)
    assert any(row["phase"] == "call" and row["outcome"] == "failed" for row in phases)
    assert all(row["worker"].startswith("gw") for row in phases)
    collections = list(record_path.parent.glob("unit-*-collection.json"))
    assert len(collections) == workers
    for path in collections:
        counts = json.loads(path.read_text())
        assert (counts["collected"], counts["selected"], counts["deselected"]) == (5, 4, 1)


def test_plugin_requires_a_named_lane(monkeypatch):
    """Direct loading explains how to configure evidence output."""
    monkeypatch.delenv("CI_TIMING_LANE", raising=False)
    with pytest.raises(pytest.UsageError, match="requires CI_TIMING_LANE"):
        timing.pytest_configure(None)


def test_report_keeps_worker_cohorts_separate_and_excludes_failed_durations(tmp_path, capsys):
    """Worker changes and unsuccessful runs cannot appear as speed improvements."""
    path = tmp_path / "lanes.ndjson"
    path.write_text("\n".join(json.dumps({
        "lane": "unit", "workers": workers, "seconds": seconds, "exit_code": code,
    }) for workers, seconds, code in [(2, 20, 0), (4, 10, 0), (4, 2, 1)]))
    assert timing.main(["report", "--file", str(path), "--json"]) == 0
    cohorts = list(json.loads(capsys.readouterr().out).values())
    assert len(cohorts) == 2
    assert sorted(row["p50"] for row in cohorts) == [10, 20]
    assert sum(row["green"] for row in cohorts) == 2


def test_github_summary_separates_queue_execution_and_skipped_jobs():
    """Retry latency starts at that attempt and skipped jobs consume no runner time."""
    def stamp(seconds):
        return f"2026-09-21T12:00:{seconds:02d}Z"

    def job(name, created, started, finished, conclusion="success"):
        return dict(name=name, created_at=stamp(created), started_at=stamp(started),
                    completed_at=stamp(finished), conclusion=conclusion, runner_name="fleet")

    workflow = dict(created_at=stamp(0), run_started_at=stamp(10), run_attempt=2)
    jobs = [job("backend", 10, 15, 35), job("CI success", 35, 40, 42),
            job("skipped", 20, 20, 19, "skipped")]
    result = timing.summarize_github_run(workflow, jobs, "CI success")
    assert result["runner_seconds"] == 22
    assert result["final_gate_queue_seconds"] == 5
    assert result["attempt_to_gate_seconds"] == 32
    assert result["jobs"][2]["execution_seconds"] is None
    assert result["jobs"][2]["queue_seconds"] is None
