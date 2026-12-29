"""The bounded gate runs a file the diff selects whole and only the core-marked tests of the other core files."""

import io
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import test_changed  # noqa: E402

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]

COMMAND_RESPONSES = "tests/test_command_responses.py"


def test_a_core_file_the_diff_selects_runs_whole_and_the_others_run_their_core_tests(
    monkeypatch, use_cached_selection_graphs
):
    calls = []
    monkeypatch.setattr(test_changed, "run", lambda command, **kwargs: calls.append(kwargs) or 0)
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"backend/{COMMAND_RESPONSES}\n"))
    monkeypatch.setattr(sys, "stderr", io.StringIO())

    assert test_changed.main(["--paths-from-stdin", "--gate"]) == 0

    test_paths = calls[0]["env"]["TEST_PATHS"].split()
    core_only = calls[0]["env"]["CORE_ONLY_TEST_PATHS"].split()
    assert COMMAND_RESPONSES in test_paths
    assert COMMAND_RESPONSES not in core_only
    assert {"tests/test_workspace_read_scoping.py", "tests/test_openapi_snapshot.py"} <= set(
        core_only
    )
