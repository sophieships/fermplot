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
        "frontend/package.json",
        "frontend/bun.lock",
        "frontend/tsconfig.json",
    ],
)
def test_export_build_inputs_select_backend_and_frontend_lanes(path):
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


def test_database_change_selects_backend_and_style_lanes():
    lanes, unknown = ci_changed.classify_paths(["backend/app/db/test_database.py"])

    assert unknown == []
    assert lanes.make_targets() == (
        "ci-backend-unit ci-compose ci-backend-docstyle ci-integration "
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


def test_unknown_path_fails_open_to_full_gate():
    lanes, unknown = ci_changed.classify_paths(["new-toolchain.toml"])

    assert unknown == ["new-toolchain.toml"]
    assert lanes == ci_changed.LaneSelection(backend=True, frontend=True, docstyle=True, docs_models=True)


def test_repository_prose_selects_no_lane():
    lanes, unknown = ci_changed.classify_paths(["docs/verification-commands.md"])

    assert unknown == []
    assert lanes.make_targets() == ""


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
def test_backend_integration_runs_the_scientific_profile_when_the_diff_can_change_it(
    path, science
):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert ("ci-integration" in lanes.make_targets().split()) == science


@pytest.mark.parametrize(
    "path",
    [
        "Makefile",
        ".github/workflows/ci.yml",
        "scripts/ci_changed.py",
        "scripts/test_changed.py",
        "scripts/test_sets.py",
        "scripts/ci_gate.py",
    ],
)
def test_the_files_that_define_the_gate_run_every_lane(path):
    lanes, _ = ci_changed.classify_paths([path])

    assert lanes == ci_changed.LaneSelection(backend=True, frontend=True, docstyle=True, docs_models=True)
    assert "ci-compose" in lanes.make_targets().split()


@pytest.mark.parametrize(
    "path",
    [
        "scripts/check-worker-compose.py",
        "scripts/metrics_ratchet.py",
        "scripts/ratchet_guard.py",
        "scripts/ops/pg-backup-to-s3.sh",
        "infra/alpha/bootstrap-host.sh",
    ],
)
def test_a_script_tested_by_the_backend_suite_selects_only_the_backend_lane(path):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes.backend
    assert not lanes.frontend


def test_an_untested_operations_script_selects_no_test_lane():
    lanes, unknown = ci_changed.classify_paths(["scripts/ops/pg-restore-rehearsal.sh"])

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
        ".repo-gates.toml",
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
    assert lanes == ci_changed.LaneSelection(backend=True, frontend=True, docstyle=True, docs_models=True)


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


@pytest.mark.parametrize(
    ("event", "path", "expected"),
    [
        ("pull_request", "backend/uv.lock", "dependencies=true"),
        ("pull_request", "frontend/src/app/page.tsx", "dependencies=false"),
        ("push", "backend/uv.lock", "dependencies=false"),
    ],
)
def test_only_a_pull_request_that_changes_backend_dependencies_runs_the_audit(
    tmp_path, event, path, expected
):
    def git(*args):
        return subprocess.run(
            ["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init", "-q", "-b", "main")
    git("config", "user.email", "ci@example.test")
    git("config", "user.name", "ci")
    (tmp_path / "README.md").write_text("base\n")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    base = git("rev-parse", "HEAD")
    (tmp_path / path).parent.mkdir(parents=True)
    (tmp_path / path).write_text("changed\n")
    git("add", ".")
    git("commit", "-q", "-m", "head")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "PR_"))}
    env.update(EVENT_NAME=event, PR_BASE_SHA=base, PR_HEAD_SHA=git("rev-parse", "HEAD"))

    result = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--github", "--format", "dependencies"],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=True,
    )

    assert result.stdout.strip() == expected
