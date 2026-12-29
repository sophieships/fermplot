#!/usr/bin/env python3
"""Select CI lanes from one Git diff, failing open when classification is unsafe."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from backend_import_graph import module_name, source_closure
from ci_job_inputs import selects_browser_journey, selects_tooling

REPO_ROOT = Path(__file__).resolve().parents[1]
LANE_NAMES = (
    "backend", "frontend", "docstyle", "synth", "support_proof", "tooling", "tooling_tree",
)
FRONTEND_SOURCE_SUFFIXES = (".ts", ".tsx", ".js", ".jsx")
GOLDEN_OPENAPI = "docs/contracts/fixtures/golden/openapi.json"
OPENAPI_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}

GATE_DEFINITION = (
    "Makefile",
    "make/",
    ".github/actions/check-changed-api/",
    ".github/workflows/",
    "scripts/ci_changed.py",
    "scripts/check_changed_api.py",
    "scripts/test_changed.py",
    "scripts/backend_import_graph.py",
    "scripts/frontend_import_graph.py",
    "scripts/test_sets.py",
    "scripts/ci_gate.py",
    "scripts/ci_job_inputs.py",
    "scripts/ci_sensitive.py",
)
RELEASE_SCRIPTS = {
    "scripts/ops/alpha-deploy.sh",
    "scripts/ops/deploy-lock.sh",
    "scripts/ops/deploy.sh",
    "scripts/ops/detached.sh",
    "scripts/ops/stale-images.sh",
    "scripts/ops/undo-migration.sh",
}
# Root scripts and script directories whose tests are backend unit tests.
BACKEND_SCRIPTS = (
    "scripts/check-worker-compose.py",
    "scripts/check_scientific_versions.py",
    "scripts/check_session_commits.py",
    "scripts/check_http_exceptions.py",
    "scripts/check_string_refusals.py",
    "scripts/check_review_rules.py",
    "scripts/review-rules-allowlist.txt",
    "scripts/check_type_baseline.py",
    "scripts/layout_skeleton/",
    "scripts/pack_ambr_station.py",
    "scripts/ops/alpha-slot.sh",
    "scripts/ops/pg-backup-to-s3.sh",
    *RELEASE_SCRIPTS,
)

# Files outside backend/ that backend tests read; a change to one runs Backend.
CONFIG_TESTS = {
    ".gitignore": "backend/tests/test_operator_database.py",
    ".repo-gates.toml": "backend/tests/test_review_rules_check.py",
    "docs/run-bundle-pandas.md": "backend/tests/test_run_bundle_pandas.py",
    "infra/alpha/bootstrap-host.sh": "backend/tests/test_alpha_bootstrap_host.py",
    "verification/support/replay_closure.py": "backend/tests/test_ci_changed.py",
    "verification/support/replay_deletion.py": "backend/tests/test_ci_changed.py",
    "verification/support/replay_joint.py": "backend/tests/test_ci_changed.py",
}
BACKEND_TEST_INPUTS = {
    *CONFIG_TESTS,
    "docs/ops/canonical-unit-plan-20260905.json",
    "docs/ops/canonical-unit-plan-20261027.json",
    "scripts/check-conflict-markers.sh",
    "scripts/check_doc_style.py",
    "scripts/ops/delete-personal-data.sql",
    "scripts/ops/export-personal-data.sql",
    "scripts/ops/invariant-probes.sql",
    "scripts/ops/personal-data-subject.sql",
    "scripts/ops/pg-restore-rehearsal.sh",
    "scripts/ops/stuck-states-to-cloudwatch.sh",
    "scripts/ops/stuck_states_metrics.py",
    "scripts/reformat-branch",
}

# Changes to these files select backend tests even for a doc-only diff.
SCIENTIFIC_SPECIFICATIONS = "docs/scientific-methods.md"
TESTED_CONTRACTS = (
    "docs/contracts/mcp/",
    SCIENTIFIC_SPECIFICATIONS,
)
SUPPORT_PROOF = "verification/support/"
INERT_PREFIXES = (
    ".claude/",
    ".codex/",
    ".githooks/",
    ".github/",
    "docs/",
    "docker/nginx/",
    "infra/",
    "scripts/ops/",
    SUPPORT_PROOF,
)
INERT_NAMES = {
    ".editorconfig",
    ".gitignore",
    ".repo-gates.toml",
    "doc-style-exempt.txt",
}
CHECKED_ENV_EXAMPLES = {".env.prod.example"}


def is_inert(path: str) -> bool:
    """Return whether paths without an explicit lane can be ignored."""
    name = PurePosixPath(path).name
    return (
        path.startswith(INERT_PREFIXES)
        or (path.endswith(".md") and not path.startswith("backend/docs/"))
        or name in INERT_NAMES
        or name.startswith("LICENSE")
        or (name.startswith(".env") and name.endswith(".example") and path not in CHECKED_ENV_EXAMPLES)
    )


DEPENDENCY_FILES = (
    "backend/pyproject.toml",
    "backend/uv.lock",
)
# What can change the support proof's result besides the files `selects_support_proof` derives.
SUPPORT_PROOF_INPUTS = (
    SUPPORT_PROOF,
    ".github/actions/toolchain/",
    "backend/.python-version",
    "backend/app/services/design_planner/",
    "backend/app/services/balance/evaluator/closure.py",
    "backend/app/services/balance/evaluator/projection.py",
    "backend/tests/test_reactor_stoichiometric_closure.py",
    SCIENTIFIC_SPECIFICATIONS,
    "docs/statistical-methods.md",
    *DEPENDENCY_FILES,
)


def selects_support_proof(paths: list[str]) -> bool:
    """Select the proof on transitive replay inputs or when imports cannot be resolved."""
    if any(path.startswith(SUPPORT_PROOF_INPUTS) for path in paths):
        return True
    changed = {
        name
        for path in paths
        if path.startswith("backend/") and (name := module_name(REPO_ROOT / path))
    }
    try:
        return bool(changed and changed.intersection(source_closure(REPO_ROOT / SUPPORT_PROOF)))
    except (ImportError, OSError, SyntaxError, ValueError) as error:
        print(f"Cannot read the support proof's imports; selecting it: {error}", file=sys.stderr)
        return True


# What a scientific-regression case reads besides application code; the code that can
# change a result is derived from imports (`scientific_modules` in scripts/test_sets.py).
SCIENTIFIC_CASE_INPUTS = (
    "backend/app/db/corpus/",
    "backend/tests/fixtures/scientific_regression/",
    "backend/tests/scientific_regression/",
    "backend/sample-data/",
)

# What the synthetic-data generator tests read besides the application code they import.
SYNTH_INPUTS = (
    "backend/sample-data/",
    "backend/scripts/analysis_scoring/",
    "backend/scripts/synth_data/",
    "backend/tests/test_synth_",
)
PROPOSER_INPUTS = {
    "backend/scripts/proposer_score.py",
    "backend/scripts/proposer_cases.py",
    "backend/tests/synth_layout_fixtures.py",
    "backend/tests/layout_profile_fixtures.py",
    "backend/tests/workbook_fixtures.py",
}

@dataclass
class LaneSelection:
    """Select CI lanes. GitHub Actions schedules the documentation link check separately."""

    backend: bool = False
    frontend: bool = False
    docstyle: bool = False
    synth: bool = False
    support_proof: bool = False
    tooling: bool = False
    tooling_tree: bool = False
    docs_prose: bool = False

    @classmethod
    def all(cls) -> LaneSelection:
        """Return the fail-open selection."""
        return cls(
            backend=True,
            frontend=True,
            docstyle=True,
            synth=True,
            support_proof=True,
            tooling=True,
            tooling_tree=True,
            docs_prose=True,
        )

    def enable(self, *names: str) -> None:
        """Enable named lanes."""
        for name in names:
            setattr(self, name, True)

    def outputs(self) -> str:
        """Render GitHub output-file assignments."""
        return "\n".join(f"{name}={str(getattr(self, name)).lower()}" for name in LANE_NAMES)

    def tooling_targets(self) -> list[str]:
        """Return the one Make target that covers the selected tooling tests, if any."""
        if self.tooling:
            return ["test-tooling"]
        return ["test-tooling-tree"] if self.tooling_tree else []

    def make_targets(self) -> str:
        """Render canonical Make targets in full-gate order, without the Lean support proof."""
        targets: list[str] = []
        if self.docs_prose:
            targets.append("ci-doc-style")
        if self.backend:
            targets.extend(("ci-backend-unit", "ci-compose"))
        targets.extend(self.tooling_targets())
        if self.synth:
            targets.append("test-synth")
        if self.docstyle:
            targets.append("ci-backend-docstyle")
        if self.frontend:
            targets.append("ci-frontend")
        if self.backend:
            targets.extend(("ci-integration", "ci-security"))
        return " ".join(targets)


def is_action_manifest(path: str) -> bool:
    return path.startswith(".github/actions/") and path.endswith(("/action.yml", "/action.yaml"))


def classify_paths(paths: list[str]) -> tuple[LaneSelection, list[str]]:
    """Classify repository paths and return any unsafe unknown paths."""
    if not paths:
        return LaneSelection.all(), []

    # Checked docs link outside the checked set, so any rename or delete can break a link.
    lanes = LaneSelection(docs_prose=True)
    if selects_support_proof([path.strip() for path in paths]):
        lanes.enable("support_proof")
    unknown: list[str] = []
    for raw_path in paths:
        repo_path = PurePosixPath(raw_path.strip())
        path = repo_path.as_posix()
        if not path or path == ".":
            continue
        # Backend integration runs the scientific profile and verifies it complete.
        if path.startswith(SCIENTIFIC_CASE_INPUTS):
            lanes.enable("backend")
        if path.startswith(SYNTH_INPUTS) or path in PROPOSER_INPUTS:
            lanes.enable("synth")
        if path.startswith("scripts/") and repo_path.suffix == ".py":
            lanes.enable("backend", "docstyle")
        if selects_tooling(path):
            lanes.enable("tooling")
        if path.startswith(GATE_DEFINITION):
            lanes = LaneSelection.all()
        elif path.startswith(BACKEND_SCRIPTS) or path.startswith(
            ("docker/db/", "docker-compose")
        ) or path == ".env.prod.example":
            lanes.enable("backend")
        elif path.startswith("docs/contracts/fixtures/") and not path.endswith(".md"):
            lanes.enable("backend", "frontend")
        elif path.startswith(TESTED_CONTRACTS) or (
            path.startswith("docs/contracts/") and path.endswith(".json")
        ):
            lanes.enable("backend")
        elif path in BACKEND_TEST_INPUTS or is_action_manifest(path):
            lanes.enable("backend")
        elif is_inert(path):
            continue
        elif path.startswith(("frontend/", "docker/frontend/")):
            lanes.enable("frontend")
            # test_test_changed.py and test_golden_fixture_selection.py build the real
            # frontend import graph, and test_changed_test_file_selection.py names an ESLint test.
            if (
                path in {
                    "frontend/eslint-rules/no-swallowed-errors.test.mjs",
                    "frontend/src/globals.css",
                }
                or (
                    path.startswith("frontend/src/")
                    and repo_path.suffix in FRONTEND_SOURCE_SUFFIXES
                )
            ):
                lanes.enable("backend")
        elif path.startswith((
            "backend/app/", "backend/alembic/", "backend/tests/", "backend/scripts/"
        )) or path in {"backend/pyproject.toml", "backend/ruff-clock.toml", "backend/ruff-engines.toml"}:
            lanes.enable("backend", "docstyle")
        elif path.startswith(("backend/", "docker/backend/")):
            lanes.enable("backend")
        else:
            unknown.append(path)

    lanes.tooling_tree = lanes.backend
    return (LaneSelection.all(), unknown) if unknown else (lanes, [])


def _git_changed_files(start: str, end: str) -> list[str] | None:
    try:
        result = subprocess.run(
            [
                "git",
                "-c",
                "core.quotepath=off",
                "diff",
                "--name-only",
                # A rename can remove a path a test still reads.
                "--no-renames",
                f"{start}...{end}",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError:
        return None
    return [path for path in result.stdout.splitlines() if path]


def worktree_changed_files(base_ref: str, cwd: Path | None = None) -> list[str] | None:
    """Return paths that differ from the merge base, uncommitted and untracked included."""
    try:
        base = subprocess.run(
            ["git", "merge-base", base_ref, "HEAD"],
            cwd=cwd,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        committed = subprocess.run(
            ["git", "-c", "core.quotepath=off", "diff", "--name-only", "--no-renames", base],
            cwd=cwd,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()
        untracked = subprocess.run(
            ["git", "-c", "core.quotepath=off", "ls-files", "--others", "--exclude-standard"],
            cwd=cwd,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()
    except subprocess.CalledProcessError:
        return None
    return sorted({path for path in committed + untracked if path})


def github_paths() -> list[str] | None:
    """Return changed paths for a pull request or train batch, failing open to None."""
    event = os.environ.get("EVENT_NAME")
    if event == "workflow_dispatch":
        train = re.fullmatch(r"train/([0-9a-f]{40})", os.environ.get("GITHUB_REF_NAME", ""))
        return _git_changed_files(train[1], "HEAD") if train else None
    if event != "pull_request":
        return None
    base, head = _pull_request_refs()
    return _git_changed_files(base, head) if base and head else None


def _pull_request_refs() -> tuple[str, str]:
    return os.environ.get("PR_BASE_SHA", ""), os.environ.get("PR_HEAD_SHA", "")


def resolve_openapi_ref(document: dict, ref: str) -> dict:
    """Read a JSON Pointer in the self-contained golden document."""
    if not ref.startswith("#/"):
        raise ValueError(f"Expected a local OpenAPI reference, got {ref!r}")
    target = document
    for part in unquote(ref[2:]).split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        target = target[int(key)] if isinstance(target, list) else target[key]
    return target


def _reachable_refs(document: dict, roots: list) -> dict:
    refs: dict = {}
    pending = roots.copy()
    while pending:
        value = pending.pop()
        if isinstance(value, list):
            pending.extend(value)
        if not isinstance(value, dict):
            continue
        pending.extend(value.values())
        ref = value.get("$ref")
        if ref is None or ref in refs:
            continue
        target = resolve_openapi_ref(document, ref)
        refs[ref] = target
        pending.append(target)
    return refs


def _operation_contracts(document: dict) -> dict:
    contracts = {}
    for path, item in document["paths"].items():
        for method in OPENAPI_METHODS & item.keys():
            operation = item[method]
            roots = [
                operation,
                item.get("parameters"),
                operation.get("servers", item.get("servers", document.get("servers"))),
                operation.get("security", document.get("security")),
            ]
            contracts[method, path] = (roots, _reachable_refs(document, roots))
    return contracts


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True)


def diff_sides(path: str, base_ref: str, *, github: bool) -> tuple[str | None, str]:
    """Return a path's text at the merge base, None when absent there, and at the head.

    The head is the pull request's head commit with ``github``, else the worktree.
    """
    start, end = _pull_request_refs() if github else (base_ref, "HEAD")
    base = _git("merge-base", start, end).strip()
    before = _git("show", f"{base}:{path}") if _git("ls-tree", base, "--", path) else None
    return before, _git("show", f"{end}:{path}") if github else Path(path).read_text()


def changed_openapi_operations(
    base_ref: str, *, github: bool
) -> tuple[dict, list[tuple[str, str]]]:
    """Return the new golden and its added or changed operations sorted by method and path."""
    if github and os.environ.get("EVENT_NAME") != "pull_request":
        return {}, []
    paths = github_paths() if github else worktree_changed_files(base_ref)
    if paths is None:
        raise ValueError("Cannot resolve the diff for the changed OpenAPI case check")
    if GOLDEN_OPENAPI not in paths:
        return {}, []

    base, head = diff_sides(GOLDEN_OPENAPI, base_ref, github=github)
    before = {"paths": {}} if base is None else json.loads(base)
    after = json.loads(head)
    old = _operation_contracts(before)
    changed = sorted(
        key for key, contract in _operation_contracts(after).items() if old.get(key) != contract
    )
    return after, changed


def main() -> int:
    """Run the shared classifier."""
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--github", action="store_true")
    source.add_argument("--paths-from-stdin", action="store_true")
    parser.add_argument("--base-ref", default="origin/main")
    parser.add_argument(
        "--format", choices=("outputs", "targets", "dependencies", "operations"), default="outputs"
    )
    args = parser.parse_args()

    if args.format == "operations":
        if args.paths_from_stdin:
            parser.error("operation selection requires a Git diff")
        _, operations = changed_openapi_operations(args.base_ref, github=args.github)
        for method, path in operations:
            print(f"{method.upper()} {path}")
        return 0

    if args.paths_from_stdin:
        paths: list[str] | None = [path for line in sys.stdin for path in [line.strip()] if path]
    elif args.github:
        paths = github_paths()
    else:
        paths = worktree_changed_files(args.base_ref)

    if args.format == "dependencies":
        changed = os.environ.get("EVENT_NAME") == "pull_request" and (
            paths is None or any(path.startswith(DEPENDENCY_FILES) for path in paths)
        )
        print(f"dependencies={str(changed).lower()}")
        return 0

    if paths is None or not paths:
        print("CI diff was empty or unresolvable; running every lane.", file=sys.stderr)
        lanes = LaneSelection.all()
    else:
        lanes, unknown = classify_paths(paths)
        if unknown:
            print(
                "Unclassified CI paths; running every lane: " + ", ".join(unknown),
                file=sys.stderr,
            )

    if args.format == "outputs":
        print(lanes.outputs())
        check_api = not args.github or os.environ.get("EVENT_NAME") == "pull_request"
        golden_changed = check_api and (paths is None or GOLDEN_OPENAPI in paths)
        print(f"golden_openapi={str(golden_changed).lower()}")
        browser = paths is None or selects_browser_journey(paths)
        print(f"browser_journey={str(browser).lower()}")
    else:
        print(lanes.make_targets())
        if lanes.support_proof:
            print("CI also runs `make ci-support-proof` for this diff; it needs Lean.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
