"""Tests for the shared local/hosted changed-lane classifier."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "ci_changed.py"
sys.path.insert(0, str(SCRIPT_PATH.parent))
import ci_changed  # noqa: E402
import ci_job_inputs  # noqa: E402

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]


@pytest.mark.parametrize(
    "path",
    [
        "frontend/package.json",
        "frontend/vitest.config.ts",
        "frontend/vite.config.ts",
        "frontend/index.html",
    ],
)
def test_frontend_only_selects_the_frontend_and_doc_style_lanes(path):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes.make_targets() == "ci-doc-style ci-frontend"


def test_database_change_selects_backend_and_style_lanes():
    lanes, unknown = ci_changed.classify_paths(["backend/app/db/test_database.py"])

    assert unknown == []
    assert lanes.make_targets() == (
        "ci-doc-style ci-backend-unit ci-compose test-tooling-tree ci-backend-docstyle "
        "ci-integration ci-security"
    )


@pytest.mark.parametrize(
    "path",
    [
        "backend/tests/test_runs_api.py",
        "backend/scripts/gf07.py",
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
        ("backend/scripts/proposer_score.py", True),
        ("backend/scripts/proposer_cases.py", True),
        ("backend/tests/synth_layout_fixtures.py", True),
        ("backend/tests/layout_profile_fixtures.py", True),
        ("backend/tests/workbook_fixtures.py", True),
        ("backend/tests/test_synth_numerics.py", True),
        ("backend/sample-data/demo.csv", True),
        ("backend/tests/conftest.py", True),
        ("backend/tests/fixtures/scientific_regression/profile.json", True),
        ("backend/tests/scientific_regression/profile.py", True),
        ("backend/tests/synth-durations.json", True),
        ("backend/tests/ci_shards.py", True),
        ("backend/app/core/data_generation.py", True),
        ("backend/uv.lock", True),
        ("backend/app/db/corpus/loader.py", True),
        ("backend/app/core/layout_profile/grammar.py", True),
        ("backend/app/services/balance/evaluator/closure.py", True),
        ("backend/app/services/assay_csv.py", False),
        ("backend/app/services/boards.py", False),
        ("backend/tests/test_boards_api.py", False),
    ],
)
def test_the_generator_and_what_it_imports_select_the_synthetic_data_tests(path, synth):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes.backend
    assert lanes.synth == synth
    assert ("test-synth" in lanes.make_targets().split()) == synth


@pytest.mark.parametrize(
    ("name", "content", "selected"),
    [
        ("test_noise.py", b"@pytest.mark.synth\ndef test_a(): pass\n", True),
        ("noise_test.py", b"@pytest.mark.synth\ndef test_a(): pass\n", True),
        ("test_noise.py", b"from pytest import mark as marks\n@marks.synth\n", True),
        ("test_noise.py", b"def test_synthetic(): 'reads synth_data and synthetic runs'\n", False),
        ("noise_fixtures.py", b"# synth\n", False),
        ("fixtures/test_offline.xlsx", b"PK\x03\x04\xff synth", False),
        ("test_deleted.py", None, False),
    ],
    ids=["prefix", "suffix", "alias", "other-words", "helper", "binary", "deleted"],
)
def test_a_test_file_that_names_the_synth_marker_selects_its_job(
    tmp_path, monkeypatch, name, content, selected
):
    test = tmp_path / "backend/tests" / name
    if content is not None:
        test.parent.mkdir(parents=True)
        test.write_bytes(content)
    monkeypatch.setattr(ci_job_inputs, "REPO_ROOT", tmp_path)

    assert ci_job_inputs.selects_synth([f"backend/tests/{name}"]) == selected


@pytest.mark.parametrize(
    ("path", "proof"),
    [
        ("verification/support/Joint.lean", True),
        ("verification/support/lean-toolchain", True),
        ("verification/support/replay_closure.py", True),
        ("backend/app/services/balance/closure_receipt.py", True),
        ("backend/app/services/balance/kernel/elements.py", True),
        ("backend/app/services/balance/evaluator/closure.py", True),
        ("backend/app/services/balance/evaluator/projection.py", True),
        ("backend/app/schemas/retained_balance_results.py", True),
        ("backend/app/core/digests.py", True),
        ("backend/tests/test_reactor_stoichiometric_closure.py", True),
        ("backend/app/services/effects/fit/model.py", False),
        ("backend/app/services/effects/fit/__init__.py", False),
        ("verification/support/replay_deletion.py", True),
        ("verification/support/replay_joint.py", True),
        # The joint driver imports the first of these, which imports the other two.
        ("backend/app/services/balance/kernel/rate_weights.py", True),
        ("backend/app/services/balance/kernel/reading.py", True),
        ("backend/app/services/balance/kernel/vessel.py", True),
        ("backend/app/services/balance/kernel/__init__.py", True),
        ("backend/app/services/balance/kernel/specific_rates.py", True),
        ("backend/app/services/balance/kernel/balance_results.py", True),
        ("backend/app/services/design_planner/generate.py", True),
        ("backend/app/services/design_planner/certificates.py", True),
        # The deletion driver imports the first of these, and the planner metrics import the other.
        ("backend/app/services/exact_design.py", True),
        ("backend/app/schemas/design_planner.py", True),
        ("backend/.python-version", True),
        ("backend/uv.lock", True),
        (".github/actions/toolchain/action.yml", True),
        (".github/workflows/ci.yml", True),
        ("make/support-proof.mk", True),
        ("backend/app/services/boards.py", False),
        ("backend/app/schemas/experiments.py", True),
        ("backend/tests/test_reactor_balance.py", False),
        ("docs/scientific-methods.md", True),
        ("docs/architecture.md", False),
        ("frontend/src/router.tsx", False),
    ],
)
def test_only_changes_that_can_affect_the_support_proof_select_it(path, proof):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes.support_proof == proof


@pytest.fixture
def replay_tree(tmp_path, monkeypatch):
    """Reach a third import, a relative import and a cycle through a package initializer."""
    sources = {
        "verification/support/replay.py": "from app.services import engine\n",
        "verification/support/replay_other.py": "from app.services.planner import Plan\n",
        "backend/app/services/engine.py": "",
        "backend/app/services/__init__.py": "from . import constants\n",
        "backend/app/services/constants.py": "import app.services\n",
        "backend/app/services/planner.py": "from app.schemas.plans import Plan\n",
        "backend/app/schemas/plans.py": "from app.schemas.boards import Board\n",
        "backend/app/schemas/boards.py": "",
    }
    for path, source in sources.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(source)
    monkeypatch.setattr(sys.modules["backend_import_graph"], "BACKEND", tmp_path / "backend")
    monkeypatch.setattr(ci_changed, "REPO_ROOT", tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    ("path", "proof"),
    [
        ("backend/app/services/engine.py", True),
        ("backend/app/services/planner.py", True),
        ("backend/app/schemas/plans.py", True),
        ("backend/app/schemas/boards.py", True),
        ("backend/app/services/__init__.py", True),
        ("backend/app/services/constants.py", True),
        ("backend/app/services/unrelated.py", False),
    ],
)
@pytest.mark.usefixtures("replay_tree")
def test_replays_follow_imports_through_packages_and_cycles(path, proof):
    lanes, _ = ci_changed.classify_paths([path])

    assert lanes.support_proof == proof


@pytest.mark.parametrize(
    ("path", "proof"),
    [("backend/app/schemas/boards.py", True), ("frontend/src/router.tsx", False)],
)
def test_an_unreadable_driver_selects_the_proof_only_for_application_changes(
    replay_tree, path, proof
):
    (replay_tree / "verification/support/replay_other.py").write_text("def unfinished(:\n")

    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes.support_proof == proof


def test_a_proof_change_adds_no_other_test_lane_and_no_local_lean_target():
    lanes, unknown = ci_changed.classify_paths(["verification/support/Joint.lean"])

    assert unknown == []
    assert lanes == ci_changed.LaneSelection(support_proof=True, docs_prose=True)
    assert lanes.make_targets() == "ci-doc-style"


@pytest.mark.parametrize(
    ("path", "targets"),
    [
        ("scripts/ops/deploy.sh", ["test-tooling"]),
        ("scripts/check_doc_style.py", ["test-tooling"]),
        (".githooks/pre-commit", ["test-tooling"]),
        (".github/workflows/coverage.yml", ["test-tooling"]),
        ("make/gates.mk", ["test-tooling"]),
        ("docker/frontend/nginx.conf", ["test-tooling"]),
        ("docker-compose.prod.yml", ["test-tooling"]),
        ("infra/alpha/bootstrap-host.sh", ["test-tooling"]),
        ("backend/pyproject.toml", ["test-tooling"]),
        ("backend/docker-entrypoint.sh", ["test-tooling"]),
        ("backend/tests/test_ops_deploy.py", ["test-tooling"]),
        ("backend/tests/ops_host_fixtures.py", ["test-tooling"]),
        ("backend/tests/ci_shards.py", ["test-tooling"]),
        ("backend/tests/conftest.py", ["test-tooling"]),
        ("backend/app/services/boards.py", ["test-tooling-tree"]),
        ("backend/tests/test_runs_api.py", ["test-tooling-tree"]),
        ("frontend/src/router.tsx", ["test-tooling-tree"]),
        ("docs/contracts/fixtures/golden/openapi.json", ["test-tooling-tree"]),
        ("frontend/package.json", []),
        ("docs/architecture.md", []),
        ("scripts/doc-style-exempt.txt", []),
    ],
)
def test_the_slow_tooling_tests_run_for_their_own_inputs_only(path, targets):
    lanes, _ = ci_changed.classify_paths([path])

    assert lanes.tooling_targets() == targets


@pytest.mark.parametrize(
    ("path", "journey"),
    [
        ("frontend/e2e/runs.spec.ts", True),
        ("frontend/src/main.tsx", True),
        ("frontend/src/router.tsx", True),
        ("frontend/src/providers/auth-provider.tsx", True),
        ("frontend/src/components/session-boundary.tsx", True),
        ("frontend/src/components/workspace-app-shell.tsx", True),
        ("frontend/src/lib/api/auth-session.ts", True),
        ("backend/tests/browser_journey.py", True),
        ("frontend/e2e/README.md", False),
        ("frontend/src/features/runs/runs-view.tsx", False),
        ("backend/app/main.py", False),
    ],
)
def test_the_app_shell_and_its_specs_select_the_browser_journey(path, journey):
    assert ci_job_inputs.selects_browser_journey([path]) == journey


def test_every_named_tooling_and_browser_input_exists():
    named = (*ci_job_inputs.TOOLING_INPUTS, *ci_job_inputs.BROWSER_JOURNEY_INPUTS)
    tracked = subprocess.check_output(["git", "ls-files"], cwd=ci_changed.REPO_ROOT, text=True)

    assert [
        name for name in named if not any(p.startswith(name) for p in tracked.splitlines())
    ] == []


def test_an_unchecked_document_selects_only_the_doc_style_lane():
    lanes, unknown = ci_changed.classify_paths(["CODE_OF_CONDUCT.md"])

    assert unknown == []
    assert lanes.make_targets() == "ci-doc-style"


@pytest.mark.parametrize(
    "path",
    [
        "docs/architecture.md",
        "docs/ops/deploy-production.md",
        "frontend/README.md",
        "scripts/doc-style-exempt.txt",
    ],
)
def test_a_checked_document_selects_the_doc_link_check(path):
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
        ("backend/sample-data/v3/company_history_preview/manifest.jsonl", True),
        ("backend/uv.lock", True),
        ("backend/app/services/boards.py", True),
        ("frontend/package.json", False),
        ("frontend/vitest.config.ts", False),
        ("docs/architecture.md", False),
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
        "scripts/ci_sensitive.py",
        "scripts/frontend_import_graph.py",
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
        "scripts/ops/pg-restore-rehearsal.sh",
        "scripts/ops/invariant-probes.sql",
        "scripts/ops/delete-personal-data.sql",
        "scripts/ops/export-personal-data.sql",
        "scripts/ops/personal-data-subject.sql",
        "scripts/ops/deploy.sh",
        "scripts/ops/stale-images.sh",
        "infra/alpha/bootstrap-host.sh",
        "docs/run-bundle-pandas.md",
    ],
)
def test_a_script_tested_by_the_backend_suite_selects_only_the_backend_lane(path):
    lanes, unknown = ci_changed.classify_paths([path])

    assert unknown == []
    assert lanes.backend
    assert not lanes.frontend
    assert ("ci-backend-docstyle" in lanes.make_targets().split()) == path.endswith(".py")


def test_an_untested_operations_script_selects_no_test_lane():
    lanes, unknown = ci_changed.classify_paths(["scripts/ops/maintenance-page-rehearsal.sh"])

    assert unknown == []
    assert not lanes.backend
    assert not lanes.frontend


@pytest.mark.parametrize(
    "path",
    [
        ".claude/skills/code-comments/SKILL.md",
        ".editorconfig",
        "README.md",
        ".env.example",
        "LICENSE",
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
        ("backend/docs/UPLOAD.md", False),
        ("docs/contracts/mcp/tools.json", False),
        ("docs/scientific-methods.md", False),
        ("docs/contracts/workspace-route-permissions.json", False),
        ("docs/contracts/fixtures/report-publications/manifest.json", True),
        (".gitignore", False),
        (".repo-gates.toml", False),
        ("verification/support/replay_closure.py", False),
        ("verification/support/replay_deletion.py", False),
        ("verification/support/replay_joint.py", False),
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


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("frontend/vitest.config.ts", {"frontend"}),
        ("frontend/e2e/runs.spec.ts", {"frontend", "browser_journey"}),
        ("verification/support/Joint.lean", {"support_proof"}),
        ("scripts/ops/maintenance-page-rehearsal.sh", {"tooling"}),
        ("backend/app/db/test_database.py", {"backend", "docstyle", "tooling_tree"}),
        (
            "frontend/eslint-rules/no-swallowed-errors.test.mjs",
            {"backend", "frontend", "tooling_tree"},
        ),
    ],
    ids=[
        "frontend-only",
        "browser-journey",
        "support-proof",
        "tooling-only",
        "backend-only",
        "shared-test-input",
    ],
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
    outputs = dict(line.split("=") for line in capsys.readouterr().out.splitlines())
    assert outputs == {
        name: str(name in expected).lower()
        for name in (*ci_changed.LANE_NAMES, "golden_openapi", "browser_journey")
    }


@pytest.mark.parametrize(
    ("path", "backend", "frontend", "tooling_tree"),
    [
        ("backend/app/services/boards.py", True, False, True),
        ("frontend/src/router.tsx", False, True, True),
        ("docs/overview.md", False, False, False),
        (".github/workflows/ci.yml", True, True, True),
    ],
    ids=["backend-only", "frontend-only", "docs-only", "ci-only"],
)
def test_a_pull_request_that_changes_one_side_skips_the_other(
    github_diff, tmp_path, monkeypatch, capsys, path, backend, frontend, tooling_tree
):
    base, head = github_diff(path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EVENT_NAME", "pull_request")
    monkeypatch.setenv("PR_BASE_SHA", base)
    monkeypatch.setenv("PR_HEAD_SHA", head)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT_PATH), "--github"])

    assert ci_changed.main() == 0
    outputs = dict(line.split("=") for line in capsys.readouterr().out.splitlines())
    assert outputs["backend"] == str(backend).lower()
    assert outputs["frontend"] == str(frontend).lower()
    assert outputs["tooling_tree"] == str(tooling_tree).lower()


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


def test_renaming_an_evidence_file_still_runs_the_doc_style_check(
    github_diff, git_repo, tmp_path, monkeypatch
):
    _, base = github_diff("docs/evidence/2026-01-01-load.md")
    git_repo(
        "mv",
        "docs/evidence/2026-01-01-load.md",
        "docs/evidence/2026-01-01-load-renamed.md",
    )
    git_repo("commit", "-q", "-m", "rename evidence")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("GITHUB_REF_NAME", f"train/{base}")

    paths = ci_changed.github_paths()
    assert paths is not None
    lanes, unknown = ci_changed.classify_paths(paths)

    assert unknown == []
    assert lanes.docs_prose
    assert lanes.make_targets() == "ci-doc-style"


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
        result.stdout.strip() == "backend=true\nfrontend=true\ndocstyle=true\nsynth=true\n"
        "support_proof=true\ntooling=true\ntooling_tree=true\n"
        "golden_openapi=false\nbrowser_journey=true"
    )
    assert mode.stdout.strip() == "mode=full\nready=false"


@pytest.mark.parametrize(
    ("draft", "expected"),
    [("true", {"mode": "fast"}), ("false", {"mode": "full", "ready": "true"})],
)
def test_only_a_draft_pull_request_takes_the_bounded_gate(tmp_path, github_diff, draft, expected):
    base, head = github_diff("backend/app/services/boards.py")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "PR_"))}
    env.update(EVENT_NAME="pull_request", PR_BASE_SHA=base, PR_HEAD_SHA=head, PR_DRAFT=draft)

    result = subprocess.run(
        [sys.executable, str(SCRIPT_PATH.parent / "test_changed.py"), "--github", "--mode"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    outputs = dict(line.split("=") for line in result.stdout.splitlines())
    assert {name: outputs.get(name) for name in expected} == expected
    assert outputs.get("ready", "false") == str(draft == "false").lower()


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
