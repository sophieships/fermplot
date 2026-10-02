"""Exercise local merge admission against mutable GitHub evidence through the CLI."""

import copy
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci_admit.py"


def _admit(github, *, head=None):
    github["pull_reads"] = 0
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", github["repo"], "--pr", "7",
         "--head", head or github["head"]],
        env=dict(os.environ, GITHUB_API_URL=github["url"], GH_TOKEN="test-token"),
        capture_output=True, text=True, timeout=20,
    )
    assert all(method == "GET" for method, _ in github["calls"])
    return result


def test_fresh_main_verdict_controls_admission_of_an_unchanged_green_pr(admission_github):
    github = admission_github
    pull = copy.deepcopy(github["pull"])
    assert _admit(github).returncode == 0
    github["main_runs"][0]["conclusion"] = "failure"
    refused = _admit(github)
    assert refused.returncode == 1
    assert "main is red" in refused.stderr
    assert "https://github.test/run/10" in refused.stderr
    github["main_runs"].insert(0, dict(github["main_runs"][0], id=11, conclusion="success"))
    admitted = _admit(github)
    assert admitted.returncode == 0, admitted.stderr
    assert "admission=true" in admitted.stdout
    assert github["pull"] == pull


def test_pending_main_and_superseded_cancellations_preserve_the_latest_verdict(admission_github):
    github = admission_github
    old = github["main_runs"][0]
    github["main_runs"] = [dict(old, id=13, status="in_progress", conclusion=None),
                           *[dict(old, id=200 - i, conclusion="cancelled") for i in range(100)],
                           old]
    assert _admit(github).returncode == 0
    assert any("branch=main" in path and "page=2" in path for _, path in github["calls"])
    old["conclusion"] = "timed_out"
    assert _admit(github).returncode == 1


def test_fix_main_bypasses_only_a_known_red_main_verdict(admission_github):
    github = admission_github
    github["pull"]["labels"] = [{"name": "fix-main"}]
    github["main_runs"][0]["conclusion"] = "failure"
    assert _admit(github).returncode == 0
    github["jobs"][0]["conclusion"] = "failure"
    assert _admit(github).returncode == 1
    github["jobs"][0]["conclusion"] = "success"
    github["runs"][0]["head_sha"] = "c" * 40
    assert _admit(github).returncode == 1
    github["runs"][0]["head_sha"] = github["head"]
    github["main_runs"] = []
    assert _admit(github).returncode == 1


@pytest.mark.parametrize("change", ["head", "draft", "closed", "merged", "base", "repository"])
def test_a_mismatched_or_ineligible_pull_request_is_refused(admission_github, change):
    github = admission_github
    pull = github["pull"]
    if change == "head":
        pull["head"]["sha"] = "c" * 40
    elif change == "draft":
        pull["draft"] = True
    elif change == "closed":
        pull["state"] = "closed"
    elif change == "merged":
        pull["merged"] = True
    elif change == "base":
        pull["base"]["ref"] = "release"
    else:
        pull["base"]["repo"]["full_name"] = "other/repository"
    assert _admit(github).returncode == 1


@pytest.mark.parametrize("change", ["head", "draft", "closed", "base", "label"])
def test_pull_request_changes_during_admission_are_refused(admission_github, change):
    github = admission_github
    final = copy.deepcopy(github["pull"])
    if change == "head":
        final["head"]["sha"] = "c" * 40
    elif change == "draft":
        final["draft"] = True
    elif change == "closed":
        final["state"] = "closed"
    elif change == "base":
        final["base"]["sha"] = "c" * 40
    else:
        final["labels"] = [{"name": "fix-main"}]
    github["final_pull"] = final
    assert _admit(github).returncode == 1
    assert github["pull_reads"] == 2


@pytest.mark.parametrize("change", ["stale_run", "stale_job", "workflow", "association",
                                    "failed", "rerunning", "cancelled", "missing_gate"])
def test_pr_ci_must_be_current_successful_and_from_the_ci_workflow(admission_github, change):
    github = admission_github
    run = github["runs"][0]
    if change == "stale_run":
        run["head_sha"] = "c" * 40
    elif change == "stale_job":
        github["jobs"][0]["head_sha"] = "c" * 40
    elif change == "workflow":
        run["path"] = ".github/workflows/other.yml"
    elif change == "association":
        run["pull_requests"][0]["number"] = 8
    elif change == "failed":
        run["conclusion"] = "failure"
    elif change == "rerunning":
        github["current_run"] = dict(run, status="in_progress", conclusion=None, run_attempt=2)
    elif change == "cancelled":
        run["conclusion"] = "cancelled"
    else:
        github["jobs"] = []
    assert _admit(github).returncode == 1


def test_attestation_works_only_until_hosted_ci_starts(admission_github):
    github = admission_github
    github["statuses"] = [{"id": 5, "context": "CI success", "state": "success"}]
    run = github["runs"][0]
    run.update(status="queued", conclusion=None)
    github["jobs"][0].update(status="queued", conclusion=None)
    assert _admit(github).returncode == 0
    github["jobs"][0].update(status="in_progress")
    assert _admit(github).returncode == 1
    github["runs"] = []
    assert _admit(github).returncode == 0
    github["statuses"].insert(0, {"id": 6, "context": "CI success", "state": "failure"})
    assert _admit(github).returncode == 1
    github["statuses"] = []
    assert _admit(github).returncode == 1


def test_paginated_job_and_status_evidence_is_complete(admission_github):
    github = admission_github
    gate = github["jobs"][0]
    github["jobs"] = [dict(gate, id=i, name=f"other {i}") for i in range(100)] + [gate]
    assert _admit(github).returncode == 0
    github["runs"] = []
    github["statuses"] = [{"id": 200 - i, "context": "other", "state": "success"}
                          for i in range(100)]
    github["statuses"].append({"id": 5, "context": "CI success", "state": "success"})
    assert _admit(github).returncode == 0


@pytest.mark.parametrize("problem", ["no_main", "no_ci", "api_error", "main_error", "malformed", "incomplete"])
def test_unknown_or_unreadable_evidence_refuses_admission(admission_github, problem):
    github = admission_github
    path = f"/repos/{github['repo']}/actions/workflows/ci.yml/runs"
    if problem == "no_main":
        github["main_runs"] = []
    elif problem == "no_ci":
        github["runs"] = []
    elif problem == "api_error":
        github["errors"][path] = 403
    elif problem == "main_error":
        github["errors"][f"{path}?branch=main&event=push&per_page=100&page=1"] = 503
    elif problem == "malformed":
        github["raw"][path] = {"invalid": True}
    else:
        github["raw"][path] = {"total_count": 101, "workflow_runs": github["runs"]}
    refused = _admit(github)
    assert refused.returncode == 1
    assert "refusing admission" in refused.stderr
    assert "admission=true" not in refused.stdout


def test_rerunning_a_red_main_snapshot_keeps_its_last_decided_verdict(admission_github):
    github = admission_github
    green = github["main_runs"][0]
    red = dict(green, id=11, conclusion="failure", html_url="https://github.test/run/11")
    github["main_runs"] = [dict(red, status="in_progress", conclusion=None, run_attempt=2), green]
    github["attempts"] = {1: red}
    refused = _admit(github)
    assert refused.returncode == 1
    assert "main is red" in refused.stderr
    github["main_runs"][0].update(status="completed", conclusion="success")
    assert _admit(github).returncode == 0


@pytest.mark.parametrize("conflict", ["status", "older_rerun"])
def test_a_green_hosted_run_does_not_override_other_unresolved_ci(admission_github, conflict):
    github = admission_github
    if conflict == "status":
        github["statuses"] = [{"id": 5, "context": "CI success", "state": "pending"}]
    else:
        github["runs"].append(dict(github["runs"][0], id=19, status="in_progress", conclusion=None))
    assert _admit(github).returncode == 1


def test_a_later_attempt_on_an_older_run_replaces_the_previous_hosted_verdict(admission_github):
    github = admission_github
    rerun = dict(github["runs"][0], id=19, run_attempt=2, conclusion="failure",
                 run_started_at="2026-10-01T11:00:00Z")
    github["runs"].append(rerun)
    github["jobs_by_run"] = {19: [dict(github["jobs"][0], run_id=19)]}
    assert _admit(github).returncode == 1
    rerun["conclusion"] = "success"
    assert _admit(github).returncode == 0
