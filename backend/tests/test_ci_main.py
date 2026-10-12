"""Exercise main-push lane selection against main's run history."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
CI_CHANGED = SCRIPTS / "ci_changed.py"
TEST_CHANGED = SCRIPTS / "test_changed.py"
REPO = "sophieships/fermplot-redesign"


@pytest.fixture
def github(github_api):
    """Serve main's run history."""
    served = {"runs": []}

    def route(_method, path, _headers, _body):
        if "/actions/workflows/ci.yml/runs" in path:
            return 200, {"workflow_runs": served["runs"]}
        return None

    served["url"] = github_api(route)
    return served


def _run(conclusion, sha="0" * 40):
    return {"conclusion": conclusion, "head_sha": sha}


def _commit(repo, path, message):
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(message)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", message], cwd=repo, check=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def main_history(tmp_path):
    """A main branch whose first commit touched the backend and whose later ones did not."""
    subprocess.run(["git", "init", "-qb", "main"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "ci@example.test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "ci"], cwd=tmp_path, check=True)
    shas = {
        "backend": _commit(tmp_path, "backend/app/services/boards.py", "backend"),
        "frontend": _commit(tmp_path, "frontend/src/components/ui/button.tsx", "frontend"),
        "docs": _commit(tmp_path, "docs/guide.md", "docs"),
    }
    return tmp_path, shas


def _push_lanes(github, repo, *, script=CI_CHANGED, args=("--github",)):
    env = dict(
        os.environ,
        EVENT_NAME="push",
        GITHUB_API_URL=github["url"],
        GITHUB_TOKEN="token",
        GITHUB_REPOSITORY=REPO,
    )
    result = subprocess.run(
        [sys.executable, str(script), *args],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return dict(line.split("=", 1) for line in result.stdout.splitlines())


def test_a_main_push_validates_only_what_changed_since_the_last_green_run(github, main_history):
    repo, shas = main_history
    github["runs"] = [_run("failure", shas["docs"]), _run("success", shas["backend"])]

    lanes = _push_lanes(github, repo)

    assert lanes["frontend"] == "true"
    assert lanes["backend"] == "false"


@pytest.mark.parametrize("history", ["no green run", "green run off main", "api down"])
def test_a_main_push_without_a_usable_green_base_runs_every_lane(github, main_history, history):
    repo, shas = main_history
    if history == "no green run":
        github["runs"] = [_run("failure", shas["backend"])]
    elif history == "green run off main":
        github["runs"] = [_run("success", "f" * 40)]
    else:
        github["url"] = "http://127.0.0.1:9"

    lanes = _push_lanes(github, repo)

    assert set(lanes.values()) == {"true"}


def test_a_main_push_always_takes_the_full_lanes_mode(github, main_history):
    repo, shas = main_history
    github["runs"] = [_run("success", shas["frontend"])]

    assert _push_lanes(github, repo, script=TEST_CHANGED, args=("--github", "--mode")) == {
        "mode": "full"
    }
