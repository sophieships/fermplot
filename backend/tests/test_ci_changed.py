"""Tests for the shared local/hosted changed-lane classifier."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "ci_changed.py"
SPEC = importlib.util.spec_from_file_location("ci_changed", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
ci_changed = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = ci_changed
SPEC.loader.exec_module(ci_changed)


@pytest.mark.parametrize(
    "path", ["frontend/src/app/runs/page.tsx", "frontend/src/components/ui/button.tsx"]
)
def test_frontend_only_selects_only_the_frontend_lane(path):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes.make_targets() == "ci-frontend"


@pytest.mark.parametrize(
    "path",
    [
        "frontend/src/export/render-entry.ts",
        "frontend/src/export/publication-html.ts",
        "frontend/src/lib/render/render-artifact.ts",
        "frontend/src/lib/validation/common.schema.ts",
        "frontend/src/lib/format-measurement.ts",
        "frontend/src/lib/numeric-extent.ts",
        "frontend/src/components/charts/metric-panel-option.ts",
        "frontend/src/components/charts/event-label-placement.ts",
        "frontend/src/features/experiments/lib/results-display.ts",
        "frontend/src/features/runs/types/index.ts",
        "frontend/package.json",
        "frontend/bun.lock",
        "frontend/tsconfig.json",
    ],
)
def test_export_frontend_inputs_select_backend_and_frontend_lanes(path):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes.backend
    assert lanes.frontend
    assert "backend=true" in lanes.outputs().splitlines()
    assert "ci-export-containment" in lanes.make_targets().split()


@pytest.mark.parametrize(
    "path",
    [
        "docker/export/Dockerfile",
        "docker/export/Dockerfile.dockerignore",
        "docker/export/build-manifest.py",
        "docker/export/seccomp.json",
    ],
)
def test_export_image_inputs_select_containment(path):
    lanes, _ = ci_changed.classify_paths([path])

    assert lanes.backend
    assert "ci-export-containment" in lanes.make_targets().split()


def test_database_change_selects_backend_style_and_docs_lanes():
    lanes, unknown = ci_changed.classify_paths(["backend/app/db/test_database.py"])

    assert unknown == []
    assert lanes.make_targets() == (
        "ci-backend-unit ci-compose ci-backend-docstyle ci-docs ci-integration "
        "ci-response-containment "
        "ci-export-containment ci-security"
    )


@pytest.mark.parametrize(
    "path",
    [
        "backend/tests/test_runs_api.py",
        "backend/scripts/validate_model_docstrings.py",
        "backend/alembic/versions/0019_scientific_catalog_epoch.py",
    ],
)
def test_linted_python_outside_app_selects_the_style_lane(path):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert "ci-backend-docstyle" in lanes.make_targets().split()


@pytest.mark.parametrize("path", ["backend/app/db/app_role.py", "backend/app/models/core.py"])
def test_a_database_layer_change_runs_its_full_lanes_before_merge(path):
    assert ci_changed.sensitive_reasons([path]) == [f"database layer: {path}"]


def test_unknown_path_fails_open_to_full_gate():
    lanes, unknown = ci_changed.classify_paths(["new-toolchain.toml"])

    assert unknown == ["new-toolchain.toml"]
    assert lanes == ci_changed.LaneSelection.all()


def test_repository_prose_selects_no_lane():
    lanes, unknown = ci_changed.classify_paths(["docs/verification-commands.md"])

    assert unknown == []
    assert lanes.make_targets() == ""
    assert "scientific=false" in lanes.outputs().splitlines()


@pytest.mark.parametrize(
    ("path", "science"),
    [
        ("backend/app/services/scientific_methods.py", True),
        ("backend/tests/fixtures/scientific_regression/profile.json", True),
        ("sample-data/company/manifest.json", True),
        ("backend/uv.lock", True),
        ("backend/app/services/boards.py", True),
        ("frontend/src/app/runs/page.tsx", False),
        ("frontend/vitest.config.ts", False),
        ("docs/verification-commands.md", False),
    ],
)
def test_science_runs_once_exactly_when_the_diff_can_change_it(path, science):
    lanes, unknown = ci_changed.classify_paths([path])
    targets = lanes.make_targets().split()

    assert unknown == []
    assert ("ci-integration" in targets or "ci-scientific" in targets) == science
    assert not ("ci-integration" in targets and "ci-scientific" in targets)


def test_sample_data_alone_runs_the_focused_scientific_job():
    lanes, unknown = ci_changed.classify_paths(["sample-data/company/manifest.json"])

    assert unknown == []
    assert lanes.make_targets() == "ci-scientific"
    assert {"backend=false", "scientific=true"} <= set(lanes.outputs().splitlines())


@pytest.mark.parametrize(
    "path",
    [
        "Makefile",
        ".github/workflows/ci.yml",
        "scripts/ci_changed.py",
        "scripts/test_changed.py",
        "scripts/ci_gate.py",
    ],
)
def test_the_files_that_define_the_gate_run_every_lane(path):
    lanes, _ = ci_changed.classify_paths([path])

    assert lanes == ci_changed.LaneSelection.all()
    assert "ci-compose" in lanes.make_targets().split()


@pytest.mark.parametrize(
    "path",
    [
        "scripts/ci_attest.py",
        "scripts/ci_evidence.py",
        "scripts/ci_timing.py",
        "scripts/check-worker-compose.py",
    ],
)
def test_a_script_tested_by_the_backend_suite_selects_only_the_backend_lane(path):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes.backend
    assert not lanes.frontend
    assert not lanes.docs_build


def test_an_untested_operations_script_selects_no_test_lane():
    lanes, unknown = ci_changed.classify_paths(["scripts/ops/pg-backup-to-s3.sh"])

    assert unknown == []
    assert not lanes.backend
    assert not lanes.frontend


@pytest.mark.parametrize(
    "path",
    [
        ".claude/skills/code-comments/SKILL.md",
        ".codex/config.toml",
        ".github/ISSUE_TEMPLATE/bug.md",
        ".github/CODEOWNERS",
        ".github/dependabot.yml",
        ".githooks/pre-commit",
        ".gitignore",
        "infra/alpha/.gitignore",
        ".editorconfig",
        ".gitleaks.toml",
        ".coderabbit.yaml",
        "LICENSE",
        ".env.example",
        "README.md",
        "backend/README.md",
        "frontend/scripts/performance/README.md",
        "docker/README.md",
        "docs/contracts/run-data.md",
        "infra/alpha/main.tf",
        "docker/nginx/nginx.conf.template",
    ],
)
def test_a_path_no_lane_reads_selects_no_test_lane(path):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert not lanes.backend
    assert not lanes.frontend
    assert not lanes.docs_build


@pytest.mark.parametrize(
    ("path", "frontend"),
    [
        ("backend/docs/DATABASE.md", False),
        ("docs/contracts/mcp/agent-guide.md", False),
        ("docs/contracts/delegated-credentials.md", False),
        ("docs/contracts/workspace-route-permissions.json", False),
        ("docs/contracts/fixtures/report-publications/manifest.json", True),
        (".env.prod.example", False),
        ("docker-compose.prod.yml", False),
        ("docker/db/init-app-role.sql", False),
        (".env.publish.example", True),
    ],
)
def test_a_file_a_test_reads_selects_the_lane_that_reads_it(path, frontend):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes.backend != (path == ".env.publish.example")
    assert lanes.frontend == frontend


def test_a_new_root_script_fails_open():
    lanes, unknown = ci_changed.classify_paths(["scripts/new_tool.py"])

    assert unknown == ["scripts/new_tool.py"]
    assert lanes == ci_changed.LaneSelection.all()


def test_the_frontend_build_arg_guard_selects_only_the_frontend_lane():
    lanes, unknown = ci_changed.classify_paths(["scripts/check-next-public-args.sh"])

    assert unknown == []
    assert lanes.make_targets() == "ci-frontend"


def test_uncommitted_and_untracked_changes_join_the_committed_diff(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "ci@example.test")
    git("config", "user.name", "ci")
    (tmp_path / "base.txt").write_text("base\n")
    (tmp_path / "edited.txt").write_text("before\n")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "feature")
    (tmp_path / "committed.txt").write_text("committed\n")
    git("add", ".")
    git("commit", "-q", "-m", "feature")
    (tmp_path / "edited.txt").write_text("after\n")
    (tmp_path / "untracked.txt").write_text("new\n")

    assert ci_changed.worktree_changed_files("main", tmp_path) == [
        "committed.txt",
        "edited.txt",
        "untracked.txt",
    ]


@pytest.mark.parametrize("event", ["push", "workflow_dispatch"])
def test_every_event_but_a_pull_request_runs_every_lane(tmp_path, event):
    subprocess.run(["git", "init", "-qb", "main"], cwd=tmp_path, check=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "PR_"))}
    env["EVENT_NAME"] = event

    result = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--github"],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=True,
    )
    mode = subprocess.run(
        [sys.executable, str(SCRIPT_PATH.parent / "test_changed.py"), "--github", "--mode"],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=True,
    )

    assert {line.split("=")[1] for line in result.stdout.splitlines()} == {"true"}
    assert mode.stdout.strip() == "mode=full"
