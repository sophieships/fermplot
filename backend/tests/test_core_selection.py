"""The bounded gate runs a file the diff selects whole and only the core-marked tests of the other core files."""

import io
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import test_changed  # noqa: E402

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


def _collect(path, core_only):
    env = {
        key: value
        for key, value in os.environ.items()
        if key
        not in {
            "TEST_DATABASE_URL",
            "TEST_MIGRATION_DATABASE_URL",
            "PYTEST_ADDOPTS",
            "PYTEST_XDIST_WORKER",
        }
    }
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", path],
        cwd=REPO_ROOT / "backend",
        env={**env, "CORE_ONLY_TEST_PATHS": core_only},
        capture_output=True,
        check=True,
        text=True,
        timeout=120,
    )
    return [line for line in result.stdout.splitlines() if "::" in line]


def test_a_core_only_file_runs_just_the_tests_marked_core():
    assert _collect(COMMAND_RESPONSES, core_only=COMMAND_RESPONSES) == [
        f"{COMMAND_RESPONSES}::test_a_refusal_detail_starts_with_its_own_code_over_a_context_code"
    ]
    whole = _collect(COMMAND_RESPONSES, core_only="")
    assert (
        f"{COMMAND_RESPONSES}::test_versioned_receipt_projects_retained_reference_and_replay"
        in whole
    )
