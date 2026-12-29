"""Tests for the merge-train probe's test-file outputs."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci_probe_files.py"


def _probe(tree: Path, files: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=tree,
        env={**os.environ, "TEST_FILES": json.dumps(files)},
        capture_output=True,
        text=True,
        check=False,
    )


def _touch(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def test_a_probe_runs_the_lanes_of_the_files_this_tree_has(tmp_path):
    _touch(tmp_path / "backend/tests/test_a.py")
    _touch(tmp_path / "frontend/src/a (group)/b.test.tsx")
    _touch(tmp_path / "frontend/e2e/journey.spec.ts")

    result = _probe(
        tmp_path,
        ["tests/test_a.py", "src/a (group)/b.test.tsx", "journey.spec.ts", "tests/test_gone.py"],
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "probe=true",
        "lanes=test-unit test-integration test-frontend",
        "backend=tests/test_a.py",
        "frontend='src/a (group)/b.test.tsx'",
        "browser=true",
    ]
    assert "tests/test_gone.py is not in this tree" in result.stderr


def test_a_probe_of_a_synth_or_scale_file_runs_that_lane(tmp_path):
    (tmp_path / "backend/tests").mkdir(parents=True)
    (tmp_path / "backend/tests/test_synth_x.py").write_text("pytestmark = pytest.mark.synth\n")
    (tmp_path / "backend/tests/test_upload.py").write_text(
        "@pytest.mark.scale\ndef test_big(): ...\n"
    )

    result = _probe(tmp_path, ["tests/test_synth_x.py", "tests/test_upload.py"])

    assert result.returncode == 0, result.stderr
    assert "lanes=test-unit test-integration test-synth ci-scale" in result.stdout.splitlines()


def test_a_probe_whose_files_all_dropped_runs_no_lane(tmp_path):
    result = _probe(tmp_path, ["tests/test_gone.py"])

    assert result.returncode == 0, result.stderr
    assert "lanes=" in result.stdout.splitlines()


def test_a_probe_refuses_a_path_outside_the_tree(tmp_path):
    for files in (["../secrets.py"], ["/etc/passwd"], ["-k"], "tests/test_a.py"):
        result = _probe(tmp_path, files)
        assert result.returncode == 1
        assert result.stdout == ""
