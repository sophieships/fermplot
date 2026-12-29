"""Contract tests for the committed-marker check (scripts/check-conflict-markers.sh)."""

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "check-conflict-markers.sh"
SPEC = importlib.util.spec_from_file_location(
    "test_changed_markers", REPO_ROOT / "scripts" / "test_changed.py"
)
assert SPEC is not None and SPEC.loader is not None
test_changed = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = test_changed
SPEC.loader.exec_module(test_changed)


def _check(tmp_path: Path, text: str) -> subprocess.CompletedProcess[str]:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "scripts").mkdir()
    shutil.copy(SCRIPT, tmp_path / "scripts" / SCRIPT.name)
    (tmp_path / "contract.md").write_text(text)
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    return subprocess.run(
        [str(tmp_path / "scripts" / SCRIPT.name)],
        cwd=tmp_path,
        capture_output=True,
        check=False,
        text=True,
    )


@pytest.mark.parametrize("marker", ["<<<<<<< HEAD", "||||||| 2a802aae6", ">>>>>>> main"])
def test_each_conflict_marker_line_fails_the_check(tmp_path: Path, marker: str) -> None:
    result = _check(tmp_path, f"kept\n{marker}\nkept\n")

    assert result.returncode == 1
    assert f"contract.md:2:{marker}" in result.stdout


def test_a_table_rule_and_a_heading_rule_pass(tmp_path: Path) -> None:
    result = _check(tmp_path, "| a | b |\n|---|---|\n\nTitle\n=======\n")

    assert result.returncode == 0, result.stdout + result.stderr


def test_a_docs_only_pull_request_runs_the_check() -> None:
    lanes, *_ = test_changed.gate_plan(["docs/architecture.md"], {}, {})

    assert "ci-conflict-markers" in lanes
