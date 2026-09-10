"""Tests for the shared local/hosted changed-lane classifier."""

import importlib.util
import sys
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "ci_changed.py"
SPEC = importlib.util.spec_from_file_location("ci_changed", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
ci_changed = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = ci_changed
SPEC.loader.exec_module(ci_changed)


def test_frontend_only_skips_postgres_lane():
    lanes, unknown = ci_changed.classify_paths(["frontend/app/runs/page.tsx"])

    assert unknown == []
    assert lanes.make_targets() == "ci-frontend"


def test_database_change_selects_backend_style_and_docs_lanes():
    lanes, unknown = ci_changed.classify_paths(["backend/app/db/test_database.py"])

    assert unknown == []
    assert lanes.make_targets() == (
        "ci-backend-unit ci-backend-docstyle ci-docs ci-integration ci-response-containment "
        "ci-export-containment ci-security"
    )


def test_unknown_path_fails_open_to_full_gate():
    lanes, unknown = ci_changed.classify_paths(["new-toolchain.toml"])

    assert unknown == ["new-toolchain.toml"]
    assert lanes == ci_changed.LaneSelection.all()


def test_known_repository_prose_needs_no_lane():
    lanes, unknown = ci_changed.classify_paths(["docs/verification-commands.md"])

    assert unknown == []
    assert lanes.make_targets() == ""
