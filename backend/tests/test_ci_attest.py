"""Exercise the local CI attestation through the command line against a GitHub API double."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci_attest.py"
REPO = "sophieships/fermplot-redesign"
PASS = f"{sys.executable} -c pass"


@pytest.fixture
def checkout(tmp_path):
    """Return a clean feature-branch checkout and its HEAD."""

    def git(*args):
        done = subprocess.run(
            ["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True
        )
        return done.stdout.strip()

    git("init", "-q", "-b", "feature")
    git("config", "user.email", "ci@example.test")
    git("config", "user.name", "ci")
    (tmp_path / "file").write_text("content\n")
    git("add", ".")
    git("commit", "-q", "-m", "feature")
    return tmp_path, git("rev-parse", "HEAD")


@pytest.fixture
def github(checkout, github_api):
    """Serve the pull request, its hosted runs and the status endpoint."""
    _, head = checkout
    served = {"pull": {"head": {"sha": head}, "draft": False}, "jobs": None, "statuses": []}

    def route(method, path, _headers, body):
        if method == "POST":
            served["statuses"].append((path, body))
            return 200, {}
        if path.startswith(f"/repos/{REPO}/pulls?"):
            assert "head=sophieships:feature" in path
            return 200, [served["pull"]]
        if "/actions/workflows/ci.yml/runs?head_sha=" in path:
            runs = [] if served["jobs"] is None else [{"id": 5, "html_url": "https://run/5"}]
            return 200, {"workflow_runs": runs}
        if path.startswith(f"/repos/{REPO}/actions/runs/5/jobs"):
            return 200, {"jobs": served["jobs"]}
        return None

    served["url"] = github_api(route)
    return served


def _attest(checkout, github, gate=PASS):
    path, _ = checkout
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", REPO, "--gate-command", gate],
        cwd=path,
        env=dict(os.environ, GITHUB_API_URL=github["url"], GITHUB_TOKEN="token"),
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_a_green_gate_on_the_pushed_head_posts_the_required_status(checkout, github):
    _, head = checkout
    assert _attest(checkout, github).returncode == 0
    [(path, status)] = github["statuses"]
    assert path == f"/repos/{REPO}/statuses/{head}"
    assert (status["state"], status["context"]) == ("success", "CI success")


def test_a_hosted_run_that_only_queued_may_be_attested(checkout, github):
    github["jobs"] = [{"status": "queued", "conclusion": None}]
    assert _attest(checkout, github).returncode == 0
    assert len(github["statuses"]) == 1


@pytest.mark.parametrize(
    "jobs",
    [
        [{"status": "in_progress", "conclusion": None}],
        [{"status": "completed", "conclusion": "failure"}],
        [{"status": "completed", "conclusion": "success"}],
    ],
)
def test_a_hosted_run_that_started_is_never_attested_over(checkout, github, jobs):
    github["jobs"] = jobs
    refused = _attest(checkout, github)
    assert refused.returncode == 1
    assert "hosted run started" in refused.stderr
    assert github["statuses"] == []


def test_a_dirty_tree_an_unpushed_head_and_a_draft_are_refused(checkout, github):
    path, _ = checkout
    github["pull"]["draft"] = True
    assert _attest(checkout, github).returncode == 1
    github["pull"]["draft"] = False

    github["pull"]["head"]["sha"] = "f" * 40
    assert _attest(checkout, github).returncode == 1

    (path / "stray").write_text("uncommitted\n")
    assert _attest(checkout, github).returncode == 1
    assert github["statuses"] == []


def test_a_failing_gate_attests_nothing(checkout, github):
    failed = _attest(checkout, github, gate=f'{sys.executable} -c "raise SystemExit(2)"')
    assert failed.returncode == 2
    assert github["statuses"] == []


def test_a_gate_that_leaves_the_tree_changed_attests_nothing(checkout, github):
    dirtying = f"{sys.executable} -c \"open('generated', 'w').write('x')\""
    assert _attest(checkout, github, gate=dirtying).returncode == 1
    assert github["statuses"] == []
