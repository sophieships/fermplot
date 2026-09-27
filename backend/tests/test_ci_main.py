"""Exercise the red-main gate and culprit isolation through the command line."""

import json
import os
import shlex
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
    served = {"runs": [], "labels": [], "posts": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            served["posts"].append((self.path, body))
            self.respond({"number": 8, "html_url": "https://github.test/pull/8"})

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


def _invoke(github, *args, cwd=None):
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
    return result


def _cli(github, *args, cwd=None):
    return dict(line.split("=", 1) for line in _invoke(github, *args, cwd=cwd).stdout.splitlines())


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


@pytest.fixture
def history(github, tmp_path):
    """Build real pytest histories with a local bare origin and recorded red-run artifacts."""
    repo = tmp_path / "repo"
    repo.mkdir()
    origin = tmp_path / "origin.git"
    phases = tmp_path / "ci-backend-unit-phases.ndjson"
    proof = tmp_path / "proof.json"
    control = tmp_path / "environment"
    control.write_text("")
    nodeids = [f"tests/test_a.py::test_red[{case}]" for case in ("node::id", "second")]
    test = (
        "from pathlib import Path\nimport os, pytest\n"
        "def mode():\n"
        "    return Path(os.environ['REPLAY_CONTROL']).read_text() or Path('verdict').read_text()\n"
        "@pytest.fixture(autouse=True)\ndef setup():\n"
        "    if mode() == 'setup': raise RuntimeError('fixture unavailable')\n"
        "@pytest.mark.parametrize('case', ['node::id', 'second'])\ndef test_red(case):\n"
        "    value = 'fail' if Path('second_failure').exists() else mode()\n"
        "    if value == 'skip': pytest.skip('temporarily unavailable')\n"
        "    if value == 'other': raise ValueError('a different failure')\n"
        "    assert value == 'pass', 'observed failure'\n"
    )
    command = ["env", "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1", "PYTEST_ADDOPTS=",
               f"REPLAY_CONTROL={control}", sys.executable, "-m", "pytest", "-q"]

    def git(*args):
        return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True,
                              text=True).stdout.strip()

    git("init", "-q", "-b", "main")
    git("config", "user.email", "ci@example.test")
    git("config", "user.name", "ci")
    git("init", "-q", "--bare", str(origin))
    git("remote", "add", "origin", str(origin))
    (repo / "tests").mkdir()
    (repo / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n")

    def build(verdicts, *, bad=-1, scenario="normal"):
        shas = []
        for index, verdict in enumerate(verdicts):
            if scenario == "merge" and index == 2:
                git("switch", "-qc", "feature")
            if scenario == "ineffective_revert" and index == len(verdicts) - 1:
                (repo / "second_failure").touch()
            (repo / "verdict").write_text(verdict)
            (repo / "tests/test_a.py").write_text(
                "not python!" if verdict == "collection" else
                test.replace("test_red", "test_missing") if verdict == "missing" else test
            )
            (repo / f"file{index}").write_text(str(index))
            git("add", ".")
            git("commit", "-q", "-m", f"commit {index}")
            if scenario == "merge" and index == 2:
                git("switch", "-q", "main")
                git("merge", "--no-ff", "-qm", "merge feature", "feature")
            shas.append(git("rev-parse", "HEAD"))
        git("push", "-q", "origin", "main")
        if scenario == "environment":
            control.write_text("fail")
        git("checkout", "-q", shas[bad])
        original = subprocess.run([*command, *nodeids, f"--junitxml={tmp_path / 'unit.xml'}"],
                                  cwd=repo, capture_output=True, text=True)
        assert original.returncode == 1, original.stdout
        git("checkout", "-q", "main")
        phases.write_text("".join(
            json.dumps({"nodeid": nodeid, "outcome": "failed"}) + "\n" for nodeid in nodeids
        ))
        if scenario == "missing_identity":
            (tmp_path / "unit.xml").unlink()
        if scenario == "wrong_identity":
            report = tmp_path / "unit.xml"
            report.write_text(report.read_text().replace("observed failure", "old failure"))
        replay_command = command
        if scenario == "wrapper_failure":
            replay_command = [sys.executable, "-c", "raise SystemExit(1)"]
        github["runs"] = [_run("failure", shas[bad]), _run("success", shas[0])]
        if bad != -1:
            github["runs"].insert(0, _run("success", shas[-1]))
        args = ["culprit", "--bad", shas[bad], "--phases", str(phases), "--proof", str(proof),
                "--unit-command", shlex.join(replay_command), "--integration-command", "false"]
        return repo, git, shas, proof, control, args

    return build


@pytest.mark.parametrize(("verdicts", "scenario", "bad", "culprit"), [
    (["pass", "pass", "fail", "fail"], "merge", -1, 2),
    (["pass", "setup", "setup"], "normal", -1, 1),
    (["pass", "pass", "fail"], "environment", -1, None),
    (["missing", "pass", "fail"], "normal", -1, None),
    (["pass", "fail", "pass"], "normal", 1, None),
    (["pass", "fail", "pass", "fail"], "normal", -1, None),
    (["pass", "other", "fail"], "normal", -1, None),
    (["pass", "collection", "fail"], "normal", -1, None),
    (["pass", "skip", "fail"], "normal", -1, None),
    (["pass", "fail"], "wrapper_failure", -1, None),
    (["pass", "fail"], "missing_identity", -1, None),
    (["pass", "fail"], "wrong_identity", -1, None),
    (["pass", "fail", "fail"], "ineffective_revert", -1, None),
])
def test_attribution_requires_a_complete_reproducible_history(
    github, history, verdicts, scenario, bad, culprit
):
    repo, git, shas, proof, _, args = history(verdicts, bad=bad, scenario=scenario)
    result = _invoke(github, *args, cwd=repo)
    if culprit is None:
        assert result.stdout == ""
        assert "inconclusive" in result.stderr
        assert not proof.exists()
    else:
        assert result.stdout.splitlines() == [f"culprit={shas[culprit]}", "lane=ci-backend-unit"]
        evidence = json.loads(proof.read_text())
        assert git("show", f"{evidence['repaired']}:verdict") == "pass"
        assert git("rev-parse", evidence["repaired"] + "^") == shas[-1]
    assert git("status", "--porcelain") == ""
    assert git("ls-remote", "--heads", "origin").split() == [shas[-1], "refs/heads/main"]
    assert github["posts"] == []


@pytest.mark.parametrize("change", ["none", "advanced", "environment"])
def test_publication_revalidates_the_repair_and_preserves_later_main_changes(github, history, change):
    repo, git, shas, proof, control, args = history(["pass", "fail", "fail"])
    assert _cli(github, *args, cwd=repo)["culprit"] == shas[1]
    if change == "advanced":
        (repo / "new_main_change").write_text("later work")
        git("add", ".")
        git("commit", "-qm", "main advanced")
        git("push", "-q", "origin", "main")
    elif change == "environment":
        control.write_text("fail")
    result = _invoke(github, "revert", "--proof", str(proof), "--run-url", "https://github.test/run", cwd=repo)
    branches = git("ls-remote", "--heads", "origin").splitlines()
    if change == "none":
        assert result.stdout.strip() == "https://github.test/pull/8"
        branch = f"revert/{shas[1][:12]}"
        assert len(branches) == 2
        assert git("show", f"origin/{branch}:verdict") == "pass"
        assert git("show", f"origin/{branch}:file2") == "2"
        assert git("rev-parse", f"origin/{branch}^") == shas[2]
        assert [path.rsplit("/", 1)[-1] for path, _ in github["posts"]] == ["pulls", "labels", "dispatches"]
        assert github["posts"][0][1]["base"] == "main"
    else:
        assert result.stdout == ""
        assert "inconclusive" in result.stderr
        assert len(branches) == 1
        assert github["posts"] == []
    assert git("status", "--porcelain") == ""


@pytest.mark.parametrize("contents", [None, "{}", '{"lanes": {}}'])
def test_missing_or_incomplete_proof_cannot_publish(github, tmp_path, contents):
    proof = tmp_path / "proof.json"
    if contents is not None:
        proof.write_text(contents)
    result = _invoke(github, "revert", "--proof", str(proof), "--run-url", "https://github.test/run", cwd=tmp_path)
    assert result.stdout == ""
    assert "inconclusive" in result.stderr
    assert github["posts"] == []
