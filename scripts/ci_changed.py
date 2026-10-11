#!/usr/bin/env python3
"""Select CI lanes from one Git diff, failing open when classification is unsafe."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import urllib.error
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ci_main import main_runs  # noqa: E402

LANE_NAMES = ("backend", "frontend", "docstyle", "docs_models", "docs_build", "scientific")
EXPORT_INPUTS = (
    "frontend/src/export/",
    "frontend/src/lib/",
    "frontend/src/components/charts/",
    "frontend/src/features/experiments/lib/",
    "frontend/src/features/runs/types/",
    "frontend/package.json",
    "frontend/bun.lock",
    "frontend/tsconfig.json",
)

# The files that decide what CI runs: a change to one runs every lane.
GATE_DEFINITION = (
    "Makefile",
    ".github/workflows/",
    "scripts/ci_changed.py",
    "scripts/test_changed.py",
    "scripts/ci_gate.py",
)
# Root scripts whose tests are backend unit tests.
BACKEND_SCRIPTS = (
    "scripts/ci_attest.py",
    "scripts/ci_evidence.py",
    "scripts/ci_main.py",
    "scripts/ci_timing.py",
    "scripts/check-worker-compose.py",
)

# Contract files the backend tests read; the rest of docs/ is prose no test reads.
TESTED_CONTRACTS = ("docs/contracts/mcp/", "docs/contracts/delegated-credentials.md")
INERT_PREFIXES = (
    ".claude/",
    ".codex/",
    ".githooks/",
    ".github/",
    "docs/",
    "docker/nginx/",
    "infra/",
    "scripts/ops/",
)
INERT_NAMES = {".coderabbit.yaml", ".editorconfig", ".gitignore", ".gitleaks.toml", ".gitleaksignore"}
CHECKED_ENV_EXAMPLES = {".env.prod.example", ".env.publish.example"}


def is_inert(path: str) -> bool:
    """Return whether no CI lane reads ``path``."""
    name = PurePosixPath(path).name
    return (
        path.startswith(INERT_PREFIXES)
        or (path.endswith(".md") and not path.startswith("backend/docs/"))
        or name in INERT_NAMES
        or name.startswith("LICENSE")
        or (name.startswith(".env") and name.endswith(".example") and path not in CHECKED_ENV_EXAMPLES)
    )


# A pull request touching one of these runs its full lanes before merge; every other
# pull request runs the fast gate and is fully validated on main.
SENSITIVE: dict[str, tuple[str, ...]] = {
    "migrations": ("backend/alembic/",),
    "database layer": ("backend/app/db/", "backend/app/models/"),
    "auth": (
        "backend/app/core/auth.py",
        "backend/app/core/authorization.py",
        "backend/app/core/delegated_",
        "backend/app/core/passwords.py",
        "backend/app/core/tokens.py",
        "backend/app/middleware/",
        "backend/app/api/endpoints/auth.py",
        "backend/app/api/endpoints/api_tokens.py",
        "backend/app/services/delegated_credentials.py",
        "backend/app/services/password_reset.py",
        "backend/app/services/sessions.py",
    ),
    "shared fixtures": (
        "backend/tests/conftest.py",
        "frontend/vitest.config.ts",
        "frontend/src/features/runs/__tests__/setup.ts",
    ),
    "dependencies": (
        "backend/pyproject.toml",
        "backend/uv.lock",
        "frontend/package.json",
        "frontend/bun.lock",
    ),
    "CI config": (*GATE_DEFINITION, "docker/", "docker-compose"),
    "worker containment": ("backend/app/workers/", "frontend/src/export/"),
    "scientific algorithms": (
        "backend/app/core/calculations.py",
        "backend/app/core/exact_ratio.py",
        "backend/app/db/corpus/",
        "backend/app/schemas/scientific_specs.py",
        "backend/app/services/analysis_methods.py",
        "backend/app/services/derived_metrics.py",
        "backend/app/services/scientific_",
        "backend/app/services/unit_conversion.py",
        "backend/app/services/unit_resolution.py",
        "backend/tests/fixtures/scientific_regression/",
        "backend/tests/scientific_regression/",
        "sample-data/",
    ),
}


def sensitive_reasons(paths: list[str]) -> list[str]:
    """Return why a diff must run its full lanes before merge, or an empty list."""
    return sorted(
        {
            f"{reason}: {path}"
            for path in paths
            for reason, prefixes in SENSITIVE.items()
            if path.startswith(prefixes)
        }
    )


@dataclass
class LaneSelection:
    """Boolean lane outputs shared by GitHub Actions and local Make targets."""

    backend: bool = False
    frontend: bool = False
    docstyle: bool = False
    docs_models: bool = False
    docs_build: bool = False
    # Whether the diff can change a scientific result; the backend lane always checks them.
    scientific: bool = False

    @classmethod
    def all(cls) -> LaneSelection:
        """Return the fail-open selection."""
        return cls(True, True, True, True, True, True)

    def enable(self, *names: str) -> None:
        """Enable named lanes."""
        for name in names:
            setattr(self, name, True)

    def outputs(self) -> str:
        """Render GitHub output-file assignments."""
        return "\n".join(f"{name}={str(getattr(self, name)).lower()}" for name in LANE_NAMES)

    def make_targets(self) -> str:
        """Render canonical Make targets in full-gate order."""
        targets: list[str] = []
        if self.backend:
            targets.extend(("ci-backend-unit", "ci-compose"))
        if self.docstyle:
            targets.append("ci-backend-docstyle")
        if self.docs_models:
            targets.append("ci-backend-docs-validate")
        if self.frontend:
            targets.append("ci-frontend")
        if self.docs_build:
            targets.append("ci-docs")
        if self.backend:
            targets.extend(
                ("ci-integration", "ci-response-containment", "ci-export-containment", "ci-security")
            )
        elif self.scientific:
            targets.append("ci-scientific")
        return " ".join(targets)


def classify_paths(paths: list[str]) -> tuple[LaneSelection, list[str]]:
    """Classify repository paths and return any unsafe unknown paths."""
    if not paths:
        return LaneSelection.all(), []

    lanes = LaneSelection()
    unknown: list[str] = []
    for raw_path in paths:
        path = PurePosixPath(raw_path.strip()).as_posix()
        if not path or path == ".":
            continue
        if path.startswith(SENSITIVE["scientific algorithms"]):
            lanes.enable("scientific")
        if path.startswith(GATE_DEFINITION):
            lanes = LaneSelection.all()
        elif path in BACKEND_SCRIPTS or path.startswith(
            ("docker/db/", "docker/export/", "docker-compose")
        ) or path == ".env.prod.example":
            lanes.enable("backend")
        elif path.startswith("docs/contracts/fixtures/"):
            lanes.enable("backend", "frontend")
        elif path.startswith(TESTED_CONTRACTS) or (
            path.startswith("docs/contracts/") and path.endswith(".json")
        ):
            lanes.enable("backend")
        elif is_inert(path) or path.startswith("sample-data/"):
            continue
        # The export image bundles shared frontend code; its Linux checks use the backend lane.
        elif path.startswith(EXPORT_INPUTS):
            lanes.enable("backend", "frontend")
        elif path.startswith(("frontend/", "docker/frontend/")) or path in {
            ".env.publish.example",
            "scripts/check-next-public-args.sh",
        }:
            lanes.enable("frontend")
        elif path.startswith("backend/app/models/"):
            lanes.enable("backend", "docstyle", "docs_models", "docs_build")
        elif path.startswith("backend/app/db/"):
            lanes.enable("backend", "docstyle", "docs_build")
        elif path.startswith("backend/app/"):
            lanes.enable("backend", "docstyle")
        elif path.startswith("backend/alembic/versions/"):
            lanes.enable("backend", "docstyle", "docs_build")
        elif path.startswith("backend/docs/"):
            lanes.enable("backend", "docs_build")
        elif path == "backend/pyproject.toml":
            lanes.enable("backend", "docstyle", "docs_build")
        elif path == "backend/uv.lock":
            lanes.enable("backend", "docs_build")
        elif path.startswith(("backend/tests/", "backend/scripts/")):
            lanes.enable("backend", "docstyle")
        elif path.startswith(("backend/", "docker/backend/")):
            lanes.enable("backend")
        else:
            unknown.append(path)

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
            ["git", "-c", "core.quotepath=off", "diff", "--name-only", base],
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


def last_green_main_sha() -> str | None:
    """Return the head commit of main's newest green push run, or None if unknown."""
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo or not os.environ.get("GITHUB_TOKEN"):
        return None
    try:
        runs = main_runs(repo)
    except (urllib.error.URLError, OSError, ValueError) as error:
        print(f"ci_changed: could not read main's runs: {error!r}", file=sys.stderr)
        return None
    return next((run["head_sha"] for run in runs if run["conclusion"] == "success"), None)


def _is_ancestor(commit: str, head: str) -> bool:
    return subprocess.run(
        ["git", "merge-base", "--is-ancestor", commit, head], capture_output=True
    ).returncode == 0


def github_paths() -> list[str] | None:
    """Return the paths the Actions event must validate, or None to validate everything."""
    event_name = os.environ.get("EVENT_NAME")
    if event_name == "pull_request":
        base = os.environ.get("PR_BASE_SHA", "")
        head = os.environ.get("PR_HEAD_SHA", "")
        return _git_changed_files(base, head) if base and head else None
    if event_name == "push":
        # Since the last green run, not the last push: a coalesced run covers several
        # merges, and a red run's changes stay unvalidated until a run goes green.
        base = last_green_main_sha()
        if base and _is_ancestor(base, "HEAD"):
            return _git_changed_files(base, "HEAD")
    return None


def main() -> int:
    """Run the shared classifier."""
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--github", action="store_true")
    source.add_argument("--paths-from-stdin", action="store_true")
    parser.add_argument("--base-ref", default="origin/main")
    parser.add_argument("--format", choices=("outputs", "targets"), default="outputs")
    args = parser.parse_args()

    if args.paths_from_stdin:
        paths: list[str] | None = [path for line in sys.stdin for path in [line.strip()] if path]
    elif args.github:
        paths = github_paths()
    else:
        paths = worktree_changed_files(args.base_ref)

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

    print(lanes.outputs() if args.format == "outputs" else lanes.make_targets())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
