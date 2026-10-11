"""Exercise the red-main gate through the command line."""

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
            self.respond(body)

        def respond(self, body):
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
