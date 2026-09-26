"""Exercise the red-main gate and culprit isolation through the command line."""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci_main.py"
REPO = "sophieships/fermplot-redesign"


@pytest.fixture
def github():
    """Serve main's run history and one pull request's labels."""
    served = {"runs": [], "labels": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if "/actions/workflows/ci.yml/runs" in self.path:
                body = {"workflow_runs": served["runs"]}
            elif self.path == f"/repos/{REPO}/issues/7/labels":
                body = [{"name": name} for name in served["labels"]]
            else:
                self.send_error(404)
                return
            payload = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    ).start()
    served["url"] = f"http://127.0.0.1:{server.server_port}"
    yield served
    server.shutdown()


def _cli(github, *args, cwd=None):
    env = dict(os.environ, GITHUB_API_URL=github["url"], GITHUB_TOKEN="token")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", REPO, *args],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return dict(line.split("=", 1) for line in result.stdout.splitlines())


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


def test_the_first_merged_commit_that_fails_the_red_tests_is_the_culprit(github, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        done = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)
        return done.stdout.strip()

    git("init", "-q", "-b", "main")
    git("config", "user.email", "ci@example.test")
    git("config", "user.name", "ci")
    shas = []
    for index, verdict in enumerate(["pass", "pass", "fail", "fail"]):
        (repo / "verdict").write_text(verdict)
        (repo / f"file{index}").write_text(str(index))
        git("add", ".")
        git("commit", "-q", "-m", f"commit {index}")
        shas.append(git("rev-parse", "HEAD"))
    phases = tmp_path / "ci-backend-unit-phases.ndjson"
    phases.write_text(
        json.dumps({"nodeid": "tests/test_a.py::test_red", "outcome": "failed"})
        + "\n"
        + json.dumps({"nodeid": "tests/test_a.py::test_green", "outcome": "passed"})
        + "\n"
    )
    github["runs"] = [_run("failure", shas[3]), _run("success", shas[0])]
    check = "import sys; print('collected 1 item'); sys.exit(open('verdict').read() == 'fail')"
    env = dict(os.environ, GITHUB_API_URL=github["url"], GITHUB_TOKEN="token")
    result = subprocess.run(
        [
            sys.executable, str(SCRIPT), "--repo", REPO, "culprit", "--bad", shas[3],
            "--phases", str(phases),
            "--unit-command", f'{sys.executable} -c "{check}"',
            "--integration-command", "false",
        ],
        env=env, cwd=repo, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [f"culprit={shas[2]}", "lane=ci-backend-unit"]
    assert "collected 1 item" in result.stderr
