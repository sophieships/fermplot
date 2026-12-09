"""Tests for the shared local/hosted changed-lane classifier."""

import importlib.util
import json
import os
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "ci_changed.py"
sys.path.insert(0, str(SCRIPT_PATH.parent))
import ci_changed  # noqa: E402


@pytest.mark.parametrize(
    "path",
    [
        "frontend/package.json",
        "frontend/vitest.config.ts",
        "frontend/vite.config.ts",
        "frontend/index.html",
        "docker/frontend/nginx.conf",
    ],
)
def test_frontend_only_selects_only_the_frontend_lane(path):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes.make_targets() == "ci-frontend"


def test_database_change_selects_backend_and_style_lanes():
    lanes, unknown = ci_changed.classify_paths(["backend/app/db/test_database.py"])

    assert unknown == []
    assert lanes.make_targets() == (
        "ci-backend-unit ci-compose ci-backend-docstyle ci-integration ci-security"
    )


@pytest.mark.parametrize(
    "path",
    [
        "backend/tests/test_runs_api.py",
        "backend/scripts/validate_model_docstrings.py",
        "backend/alembic/env.py",
        "backend/alembic/versions/0019_scientific_catalog_epoch.py",
        "backend/ruff-clock.toml",
        "backend/ruff-engines.toml",
    ],
)
def test_linted_python_outside_app_selects_the_style_lane(path):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert "ci-backend-docstyle" in lanes.make_targets().split()


def test_unknown_path_fails_open_to_full_gate():
    lanes, unknown = ci_changed.classify_paths(["new-toolchain.toml"])

    assert unknown == ["new-toolchain.toml"]
    assert lanes == ci_changed.LaneSelection.all()


@pytest.mark.parametrize(
    ("path", "synth"),
    [
        ("backend/scripts/synth_data/organisms/core.py", True),
        ("backend/scripts/analysis_scoring/score.py", True),
        ("backend/tests/test_synth_numerics.py", True),
        ("backend/sample-data/demo.csv", True),
        ("backend/app/services/assay_csv.py", False),
    ],
)
def test_the_generator_and_its_scoring_select_the_synthetic_data_tests(path, synth):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes.backend
    assert lanes.synth == synth
    assert ("test-synth" in lanes.make_targets().split()) == synth


def test_repository_prose_selects_no_lane():
    lanes, unknown = ci_changed.classify_paths(["docs/verification-commands.md"])

    assert unknown == []
    assert lanes.make_targets() == ""


@pytest.mark.parametrize(
    "path",
    ["docs/adr/0042-one-vessel.md", "docs/contracts/run-data.md", "frontend/README.md"],
)
def test_a_checked_document_selects_the_plain_language_check(path):
    result = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--paths-from-stdin", "--format", "targets"],
        input=f"{path}\n",
        capture_output=True,
        check=True,
        text=True,
    )

    assert result.stdout.strip() == "ci-doc-style"


@pytest.mark.parametrize(
    ("path", "science"),
    [
        ("backend/app/services/scientific_methods.py", True),
        ("backend/tests/fixtures/scientific_regression/profile.json", True),
        ("sample-data/company/manifest.json", True),
        ("backend/uv.lock", True),
        ("backend/app/services/boards.py", True),
        ("frontend/package.json", False),
        ("frontend/vitest.config.ts", False),
        ("docs/verification-commands.md", False),
    ],
)
def test_backend_integration_runs_the_scientific_profile_when_the_diff_can_change_it(path, science):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert ("ci-integration" in lanes.make_targets().split()) == science


@pytest.mark.parametrize(
    "path",
    [
        "Makefile",
        "make/gates.mk",
        "make/test-db.mk",
        "make/scientific.mk",
        ".github/actions/check-changed-api/action.yml",
        ".github/workflows/ci.yml",
        "scripts/ci_changed.py",
        "scripts/check_changed_api.py",
        "scripts/test_changed.py",
        "scripts/test_sets.py",
        "scripts/ci_gate.py",
    ],
)
def test_the_files_that_define_the_gate_run_every_lane(path):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes == ci_changed.LaneSelection.all()
    assert "ci-compose" in lanes.make_targets().split()


@pytest.mark.parametrize(
    "path",
    [
        "scripts/check-worker-compose.py",
        "scripts/layout_skeleton/skeleton_times.py",
        "scripts/ops/pg-backup-to-s3.sh",
        "scripts/ops/deploy.sh",
        "scripts/ops/publish-images.sh",
        "infra/alpha/bootstrap-host.sh",
    ],
)
def test_a_script_tested_by_the_backend_suite_selects_only_the_backend_lane(path):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes.backend
    assert not lanes.frontend
    assert ("ci-backend-docstyle" in lanes.make_targets().split()) == path.endswith(".py")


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
        "infra/alpha/.gitignore",
        ".editorconfig",
        ".gitleaks.toml",
        ".coderabbit.yaml",
        ".repo-gates.toml",
        "LICENSE",
        ".env.example",
        "README.md",
        "backend/README.md",
        "docker/README.md",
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
        (".gitignore", False),
        (".github/actions/toolchain/action.yml", False),
        ("frontend/src/router.tsx", True),
        ("frontend/src/globals.css", True),
        (".env.prod.example", False),
        ("docker-compose.prod.yml", False),
        ("docker/db/init-app-role.sql", False),
    ],
)
def test_a_file_a_test_reads_selects_the_lane_that_reads_it(path, frontend):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes.backend
    assert lanes.frontend == frontend


def test_a_new_root_script_fails_open():
    lanes, unknown = ci_changed.classify_paths(["scripts/new_tool.py"])

    assert unknown == ["scripts/new_tool.py"]
    assert lanes == ci_changed.LaneSelection.all()


@pytest.fixture
def git_repo(tmp_path):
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
    return git


@pytest.fixture
def github_diff(tmp_path, git_repo):
    def commit(path):
        base = git_repo("rev-parse", "HEAD")
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("changed\n")
        git_repo("add", ".")
        git_repo("commit", "-q", "-m", "head")
        return base, git_repo("rev-parse", "HEAD")

    return commit


def test_uncommitted_and_untracked_changes_join_the_committed_diff(tmp_path, git_repo):
    git = git_repo
    git("checkout", "-q", "-b", "feature")
    (tmp_path / "committed.txt").write_text("committed\n")
    git("add", ".")
    git("commit", "-q", "-m", "feature")
    (tmp_path / "README.md").write_text("after\n")
    (tmp_path / "untracked.txt").write_text("new\n")

    assert ci_changed.worktree_changed_files("main", tmp_path) == [
        "README.md",
        "committed.txt",
        "untracked.txt",
    ]


def test_operation_selection_follows_transitive_refs_and_keeps_methods_separate(tmp_path, git_repo):
    golden = tmp_path / ci_changed.GOLDEN_OPENAPI
    golden.parent.mkdir(parents=True)
    responses = {"200": {"description": "OK"}}
    document = {
        "openapi": "3.1.0",
        "info": {"title": "Example", "version": "1"},
        "components": {
            "schemas": {
                "Batch": {"$ref": "#/components/schemas/Item"},
                "Item": {"type": "string"},
                "Unused": {"type": "boolean"},
            },
        },
        "paths": {
            "/items": {
                "get": {"responses": responses},
                "put": {
                    "responses": responses,
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {"schema": {"$ref": "#/components/schemas/Batch"}}
                        },
                    },
                },
            },
            "/obsolete": {"delete": {"responses": responses}},
        },
    }
    golden.write_text(json.dumps(document))
    git_repo("add", str(golden))
    git_repo("commit", "-qm", "base schema")
    base = git_repo("rev-parse", "HEAD")
    document["components"]["schemas"]["Item"]["pattern"] = "^item-"
    document["components"]["schemas"]["Unused"]["description"] = "Unused"
    post = {
        "responses": responses,
        "parameters": [{"name": "count", "in": "query", "schema": {"type": "integer"}}],
    }
    updated = {**document, "paths": {"/items": {**document["paths"]["/items"], "post": post}}}
    golden.write_text(json.dumps(updated))
    git_repo("add", str(golden))
    git_repo("commit", "-qm", "change schema")
    head = git_repo("rev-parse", "HEAD")
    golden.write_text("Uncommitted changes do not count in a GitHub event diff")

    env = dict(os.environ, EVENT_NAME="pull_request", PR_BASE_SHA=base, PR_HEAD_SHA=head)
    command = [sys.executable, str(SCRIPT_PATH), "--github", "--format"]
    operations = subprocess.check_output([*command, "operations"], cwd=tmp_path, env=env, text=True)
    outputs = subprocess.check_output([*command, "outputs"], cwd=tmp_path, env=env, text=True)

    assert operations.splitlines() == ["POST /items", "PUT /items"]
    assert "golden_openapi=true" in outputs.splitlines()
    result = subprocess.check_output(
        [sys.executable, str(SCRIPT_PATH.with_name("check_changed_api.py")), "--github"],
        cwd=tmp_path,
        env=env,
        text=True,
    )
    assert result.splitlines() == [
        "Building a valid case for POST /items",
        "Building an invalid case for POST /items",
        "Building a valid case for PUT /items",
        "Building an invalid case for PUT /items",
        "Built 2 valid and 2 invalid cases. Skipped 0 invalid cases.",
    ]


def test_the_case_builder_covers_the_whole_golden(tmp_path, git_repo):
    path = ci_changed.GOLDEN_OPENAPI
    source = (SCRIPT_PATH.parents[1] / path).read_text()
    document = json.loads(source)
    golden = tmp_path / path
    golden.parent.mkdir(parents=True)
    golden.write_text(json.dumps({**document, "paths": {}}))
    git_repo("add", str(golden))
    git_repo("commit", "-qm", "empty schema")
    golden.write_text(source)

    result = subprocess.run(
        [sys.executable, str(SCRIPT_PATH.with_name("check_changed_api.py")), "--base-ref", "main"],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr

    operations = {
        f"{method.upper()} {route}"
        for route, item in document["paths"].items()
        for method in ci_changed.OPENAPI_METHODS & item.keys()
    }
    valid, invalid, skipped = set(), set(), set()
    for line in result.stdout.splitlines():
        if line.startswith("Building a valid case for "):
            valid.add(line.removeprefix("Building a valid case for "))
        elif line.startswith("Building an invalid case for "):
            invalid.add(line.removeprefix("Building an invalid case for "))
        elif line.startswith("Skipping invalid case for "):
            assert line.endswith(" (no negatable request inputs).")
            skipped.add(
                line.removeprefix("Skipping invalid case for ").removesuffix(
                    " (no negatable request inputs)."
                )
            )

    assert operations == valid == invalid | skipped
    assert invalid.isdisjoint(skipped)
    assert {"GET /health", "GET /api/runs/{run_id}", "DELETE /api/metrics/{code}"} <= skipped
    assert {"GET /api/experiments", "PUT /api/experiments/{experiment_id}/responses"} <= invalid
    assert result.stdout.splitlines()[-1] == (
        f"Built {len(valid)} valid and {len(invalid)} invalid cases. "
        f"Skipped {len(skipped)} invalid cases."
    )


def test_the_case_builder_accepts_a_refused_description_change(tmp_path, git_repo):
    path = ci_changed.GOLDEN_OPENAPI
    source = (SCRIPT_PATH.parents[1] / path).read_text()
    golden = tmp_path / path
    golden.parent.mkdir(parents=True)
    golden.write_text(source)
    git_repo("add", str(golden))
    git_repo("commit", "-qm", "base schema")
    document = json.loads(source)
    document["components"]["schemas"]["Refused"]["description"] = "The API refused the request."
    golden.write_text(json.dumps(document))

    result = subprocess.run(
        [sys.executable, str(SCRIPT_PATH.with_name("check_changed_api.py")), "--base-ref", "main"],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "Building an invalid case for GET /api/experiments" in result.stdout
    assert (
        "Skipping invalid case for DELETE /api/metrics/{code} (no negatable request inputs)."
        in result.stdout
    )


@pytest.mark.parametrize("legacy", [False, True], ids=["fixed", "before-686"])
def test_the_case_builder_detects_the_response_batch_regression(tmp_path, git_repo, legacy):
    path = ci_changed.GOLDEN_OPENAPI
    golden = tmp_path / path
    golden.parent.mkdir(parents=True)
    fixed = json.loads((SCRIPT_PATH.parents[1] / path).read_text())
    previous = deepcopy(fixed)
    batch = previous["components"]["schemas"]["ResponseBatch"]
    del batch["maxProperties"]
    batch["additionalProperties"] = False
    golden.write_text(json.dumps(fixed if legacy else previous))
    git_repo("add", str(golden))
    git_repo("commit", "-qm", "base schema")
    golden.write_text(json.dumps(previous if legacy else fixed))

    result = subprocess.run(
        [sys.executable, str(SCRIPT_PATH.with_name("check_changed_api.py")), "--base-ref", "main"],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.stdout.splitlines()[:2] == [
        "Building a valid case for PUT /api/experiments/{experiment_id}/responses",
        "Building an invalid case for PUT /api/experiments/{experiment_id}/responses",
    ]
    if legacy:
        assert result.returncode != 0
        assert "does not support this schema" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        assert "Built 1 valid and 1 invalid cases. Skipped 0 invalid cases." in result.stdout


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (
            "frontend/vitest.config.ts",
            "backend=false\nfrontend=true\ndocstyle=false\ndocs_models=false\nsynth=false",
        ),
        (
            "backend/app/db/test_database.py",
            "backend=true\nfrontend=false\ndocstyle=true\ndocs_models=false\nsynth=false",
        ),
        (
            "frontend/eslint-rules/no-swallowed-errors.test.mjs",
            "backend=true\nfrontend=true\ndocstyle=false\ndocs_models=false\nsynth=false",
        ),
    ],
    ids=["frontend-only", "backend-only", "shared-test-input"],
)
def test_train_dispatch_selects_lanes_from_the_batch_diff(
    github_diff, tmp_path, monkeypatch, capsys, path, expected
):
    base, _ = github_diff(path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("GITHUB_REF_NAME", f"train/{base}")
    monkeypatch.setattr(sys, "argv", [str(SCRIPT_PATH), "--github"])

    assert ci_changed.main() == 0
    assert capsys.readouterr().out.strip() == expected + "\ngolden_openapi=false"


def test_train_dispatch_runs_backend_when_a_shared_test_file_is_renamed(
    github_diff, git_repo, tmp_path, monkeypatch
):
    _, base = github_diff("frontend/eslint-rules/no-swallowed-errors.test.mjs")
    git_repo(
        "mv",
        "frontend/eslint-rules/no-swallowed-errors.test.mjs",
        "frontend/eslint-rules/moved.test.mjs",
    )
    git_repo("commit", "-q", "-m", "rename test")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("GITHUB_REF_NAME", f"train/{base}")

    paths = ci_changed.github_paths()
    assert paths is not None
    lanes, _ = ci_changed.classify_paths(paths)

    assert lanes.backend
    assert lanes.frontend


@pytest.mark.parametrize(
    ("event", "ref"),
    [
        ("push", "main"),
        ("schedule", "main"),
        ("workflow_dispatch", "main"),
        ("workflow_dispatch", "train/probe/{base}/1"),
        ("workflow_dispatch", "train/{base}f"),
        ("workflow_dispatch", "train/0000000000000000000000000000000000000000"),
    ],
    ids=["push", "schedule", "dispatch", "probe", "malformed-base", "missing-base"],
)
def test_other_events_and_unusable_train_bases_run_every_lane(tmp_path, github_diff, event, ref):
    base, _ = github_diff("frontend/vitest.config.ts")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "PR_"))}
    env.update(EVENT_NAME=event, GITHUB_REF_NAME=ref.format(base=base))

    result = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--github"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    mode = subprocess.run(
        [sys.executable, str(SCRIPT_PATH.parent / "test_changed.py"), "--github", "--mode"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    assert (
        result.stdout.strip()
        == "backend=true\nfrontend=true\ndocstyle=true\ndocs_models=true\nsynth=true\n"
        "golden_openapi=false"
    )
    assert mode.stdout.strip() == "mode=full"


@pytest.mark.parametrize(
    ("event", "path", "expected"),
    [
        ("pull_request", "backend/uv.lock", "dependencies=true"),
        ("pull_request", "frontend/src/main.tsx", "dependencies=false"),
        ("push", "backend/uv.lock", "dependencies=false"),
    ],
)
def test_only_a_pull_request_that_changes_backend_dependencies_runs_the_audit(
    tmp_path, github_diff, event, path, expected
):
    base, head = github_diff(path)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "PR_"))}
    env.update(EVENT_NAME=event, PR_BASE_SHA=base, PR_HEAD_SHA=head)

    result = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--github", "--format", "dependencies"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == expected
