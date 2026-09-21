"""Exercise the overlapped CI command through the command line."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci_background.py"


def _cli(tmp_path, action, *command):
    return subprocess.run(
        [sys.executable, str(SCRIPT), action, "audit", "--", *command],
        env=dict(os.environ, RUNNER_TEMP=str(tmp_path)),
        capture_output=True,
        text=True,
        timeout=30,
    )


def _python(code):
    return (sys.executable, "-c", code)


def test_start_returns_before_the_command_and_finish_reports_its_failure(tmp_path):
    began = time.monotonic()
    started = _cli(tmp_path, "start", *_python("import time; time.sleep(1); print('vulnerable'); raise SystemExit(3)"))
    assert started.returncode == 0
    assert time.monotonic() - began < 1

    finished = _cli(tmp_path, "finish", *_python("raise SystemExit(0)"))
    assert finished.returncode == 3
    assert "vulnerable" in finished.stdout


def test_a_passing_command_finishes_green(tmp_path):
    _cli(tmp_path, "start", *_python("print('clean')"))
    finished = _cli(tmp_path, "finish", *_python("raise SystemExit(9)"))
    assert finished.returncode == 0
    assert "clean" in finished.stdout


def test_finish_runs_a_command_that_was_never_started(tmp_path):
    assert _cli(tmp_path, "finish", *_python("raise SystemExit(4)")).returncode == 4


def test_a_killed_command_fails_the_finish(tmp_path):
    _cli(tmp_path, "start", *_python("import time; time.sleep(30)"))
    pid = int((tmp_path / "ci-background-audit" / "pid").read_text())
    os.kill(pid, signal.SIGKILL)
    assert _cli(tmp_path, "finish", *_python("raise SystemExit(0)")).returncode == 1
