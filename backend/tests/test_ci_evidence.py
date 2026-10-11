"""Exercise CI evidence reuse through the command line against a local GitHub API double."""

import io
import json
import os
import subprocess
import sys
import threading
import zipfile
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci_evidence.py"
REPO = "sophieships/fermplot-redesign"
TREE = "a" * 40
ALL_LANES = ["backend", "frontend", "docstyle", "docs_models", "docs_build", "scientific"]
FULL_RESULTS = {
    "pr-state": "success",
    "detect-changes": "success",
    "backend": "success",
    "audit": "skipped",
    "scientific": "skipped",
    "frontend": "success",
    "response-containment": "success",
    "export-containment": "success",
}


class GitHub:
    """Serve one evidence artifact and its run the way the GitHub REST API does."""

    def __init__(self):
        self.run = {
            "id": 77,
            "path": ".github/workflows/ci.yml",
            "status": "completed",
            "conclusion": "success",
            "run_attempt": 1,
            "head_repository": {"full_name": REPO},
            "html_url": "https://github.test/runs/77",
        }
        self.evidence: dict | None = None
        self.blob_saw_authorization = False
        github = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _send(self, status, body=b"", headers=()):
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith(f"/repos/{REPO}/actions/artifacts?name=ci-evidence-"):
                    artifacts = []
                    if github.evidence is not None:
                        artifacts.append({
                            "expired": False,
                            "created_at": github.evidence["created_at"],
                            "archive_download_url": f"{github.url}/zip",
                            "workflow_run": {"id": 77},
                        })
                    self._send(200, json.dumps({"artifacts": artifacts}).encode())
                elif self.path == "/zip":
                    self._send(302, headers=[("Location", f"{github.url}/blob")])
                elif self.path == "/blob":
                    github.blob_saw_authorization = "Authorization" in self.headers
                    archive = io.BytesIO()
                    with zipfile.ZipFile(archive, "w") as handle:
                        handle.writestr("evidence.json", json.dumps(github.evidence))
                    self._send(200, archive.getvalue())
                elif self.path == f"/repos/{REPO}/actions/runs/77":
                    self._send(200, json.dumps(github.run).encode())
                else:
                    self._send(404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()

    def cli(self, *args, event="push"):
        env = dict(
            os.environ,
            GITHUB_API_URL=self.url,
            GITHUB_TOKEN="token",
            GITHUB_REPOSITORY=REPO,
            GITHUB_EVENT_NAME=event,
            GITHUB_RUN_ID="77",
            GITHUB_RUN_ATTEMPT="1",
        )
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            env=env, capture_output=True, text=True, timeout=60,
        )

    def record(self, tmp_path, lanes=ALL_LANES, results=FULL_RESULTS, age=timedelta(0)):
        """Publish what a green run with these lanes would have uploaded."""
        out = tmp_path / "evidence.json"
        lookup = self.lookup()
        flags = [f"--lane={name}={str(name in lanes).lower()}" for name in ALL_LANES]
        needs = {job: {"result": result} for job, result in results.items()}
        recorded = self.cli(
            "record", "--tree", TREE, "--config", lookup["config"],
            "--needs-json", json.dumps(needs), "--out", str(out), *flags,
        )
        assert recorded.returncode == 0, recorded.stderr
        self.evidence = json.loads(out.read_text())
        created = datetime.now(timezone.utc) - age
        self.evidence["created_at"] = created.isoformat()

    def lookup(self, lanes=ALL_LANES, event="push", runner="fleet"):
        flags = [f"--lane={name}={str(name in lanes).lower()}" for name in ALL_LANES]
        result = self.cli("lookup", "--tree", TREE, "--runner", runner, *flags, event=event)
        assert result.returncode == 0, result.stderr
        return dict(line.split("=", 1) for line in result.stdout.splitlines())


@pytest.fixture
def github():
    double = GitHub()
    yield double
    double.server.shutdown()


def test_a_green_run_of_the_same_tree_is_reused_with_its_audit(github, tmp_path):
    github.record(tmp_path)
    outputs = github.lookup()
    assert outputs["reuse"] == "true"
    assert outputs["audit"] == "reuse"
    assert outputs["evidence_url"] == "https://github.test/runs/77"
    assert not github.blob_saw_authorization


def test_a_tree_without_evidence_is_validated(github):
    assert github.lookup()["reuse"] == "false"


def test_an_unreachable_api_is_validated(github):
    github.server.shutdown()
    github.server.server_close()
    outputs = github.lookup()
    assert outputs["reuse"] == "false"
    assert outputs["audit"] == "run"


def test_a_day_old_run_is_reused_but_audited_again(github, tmp_path):
    github.record(tmp_path, age=timedelta(days=2))
    outputs = github.lookup()
    assert outputs["reuse"] == "true"
    assert outputs["audit"] == "run"


def test_a_week_old_run_is_validated_again(github, tmp_path):
    github.record(tmp_path, age=timedelta(days=8))
    assert github.lookup()["reuse"] == "false"


def test_a_frontend_only_run_does_not_certify_the_backend(github, tmp_path):
    skipped = dict(FULL_RESULTS, backend="skipped", scientific="success")
    skipped["response-containment"] = skipped["export-containment"] = "skipped"
    github.record(tmp_path, lanes=["frontend"], results=skipped)
    assert github.lookup(lanes=["frontend"])["reuse"] == "true"
    assert github.lookup(lanes=["backend", "docstyle"])["reuse"] == "false"


def test_a_run_that_skipped_science_certifies_only_diffs_that_cannot_change_it(github, tmp_path):
    skipped = dict(FULL_RESULTS, backend="skipped", scientific="skipped")
    skipped["response-containment"] = skipped["export-containment"] = "skipped"
    github.record(tmp_path, lanes=["frontend"], results=skipped)

    assert github.lookup(lanes=["frontend"])["reuse"] == "true"
    assert github.lookup(lanes=["frontend", "scientific"])["reuse"] == "false"
    assert github.cli("require-full", "--tree", TREE).returncode == 1


@pytest.mark.parametrize(
    "change",
    [
        {"conclusion": "failure"},
        {"run_attempt": 2},
        {"path": ".github/workflows/other.yml"},
        {"head_repository": {"full_name": "someone/fork"}},
    ],
)
def test_a_run_that_cannot_be_verified_is_not_reused(github, tmp_path, change):
    github.record(tmp_path)
    github.run.update(change)
    assert github.lookup()["reuse"] == "false"


def test_another_runner_configuration_is_validated_again(github, tmp_path):
    github.record(tmp_path)
    assert github.lookup(runner="ubuntu-latest")["reuse"] == "false"


def test_a_dispatched_run_always_validates(github, tmp_path):
    github.record(tmp_path)
    assert github.lookup(event="workflow_dispatch")["reuse"] == "false"


def test_publishing_requires_every_lane_green(github, tmp_path):
    refused = github.cli("require-full", "--tree", TREE)
    assert refused.returncode == 1
    assert "no green full validation" in refused.stderr

    github.record(tmp_path, lanes=["backend", "frontend"])
    assert github.cli("require-full", "--tree", TREE).returncode == 1

    github.record(tmp_path)
    assert github.cli("require-full", "--tree", TREE).returncode == 0


def test_publishing_repeats_a_stale_audit_and_reports_its_failure(github, tmp_path):
    github.record(tmp_path, age=timedelta(days=2))
    marker = tmp_path / "audited"
    passing = github.cli(
        "require-full", "--tree", TREE,
        "--stale-audit-command", f"{sys.executable} -c \"open(r'{marker}', 'w')\"",
    )
    assert passing.returncode == 0
    assert marker.exists()
    failing = github.cli(
        "require-full", "--tree", TREE,
        "--stale-audit-command", f"{sys.executable} -c \"raise SystemExit(7)\"",
    )
    assert failing.returncode == 7
