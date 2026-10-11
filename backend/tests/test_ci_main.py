"""Exercise the red-main gate through the command line."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci_main.py"
REPO = "sophieships/fermplot-redesign"


@pytest.fixture
def github(github_api):
    """Serve main's run history and one pull request's labels."""
    served = {"runs": [], "labels": []}

    def route(_method, path, _headers, _body):
        if "/actions/workflows/ci.yml/runs" in path:
            return 200, {"workflow_runs": served["runs"]}
        if path == f"/repos/{REPO}/issues/7/labels":
            return 200, [{"name": name} for name in served["labels"]]
        return None

    served["url"] = github_api(route)
    return served


def _invoke(github, *args):
    env = dict(os.environ, GITHUB_API_URL=github["url"], GITHUB_TOKEN="token")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", REPO, *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result


def _cli(github, *args):
    return dict(line.split("=", 1) for line in _invoke(github, *args).stdout.splitlines())


def _run(conclusion, sha="0" * 40):
    return {"conclusion": conclusion, "head_sha": sha, "html_url": f"https://github.test/{sha}"}


def test_a_green_main_blocks_nobody(github):
    github["runs"] = [_run("success"), _run("failure")]
    assert _cli(github, "state", "--pr", "7") == {"main": "green", "blocked": "false"}


def test_a_red_main_blocks_every_pull_request_but_the_labelled_fix(github):
    github["runs"] = [_run("cancelled"), _run("failure", "b" * 40), _run("success")]
    blocked = _cli(github, "state", "--pr", "7")
    assert blocked["blocked"] == "true"
    assert blocked["main_url"] == "https://github.test/" + "b" * 40

    github["labels"] = ["fix-main"]
    assert _cli(github, "state", "--pr", "7")["blocked"] == "false"


def test_an_unreadable_main_state_blocks_nobody(github):
    github["url"] = "http://127.0.0.1:9"
    assert _cli(github, "state", "--pr", "7") == {"main": "unknown", "blocked": "false"}
