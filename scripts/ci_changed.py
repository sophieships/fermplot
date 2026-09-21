#!/usr/bin/env python3
"""Select CI lanes from one Git diff, failing open when classification is unsafe."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

LANE_NAMES = ("backend", "frontend", "docstyle", "docs_models", "docs_build")


@dataclass
class LaneSelection:
    """Boolean lane outputs shared by GitHub Actions and local Make targets."""

    backend: bool = False
    frontend: bool = False
    docstyle: bool = False
    docs_models: bool = False
    docs_build: bool = False

    @classmethod
    def all(cls) -> LaneSelection:
        """Return the fail-open selection."""
        return cls(True, True, True, True, True)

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
        else:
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
        if path == "Makefile" or path == "scripts/ci_changed.py":
            lanes = LaneSelection.all()
        elif path.startswith(".github/workflows/"):
            lanes = LaneSelection.all()
        # The export image bundles shared frontend code; its Linux checks use the backend lane.
        elif path.startswith(
            (
                "frontend/src/export/",
                "frontend/src/lib/",
                "frontend/src/components/charts/",
                "frontend/src/features/experiments/lib/",
                "frontend/src/features/runs/types/",
            )
        ) or path in {
            "frontend/package.json",
            "frontend/bun.lock",
            "frontend/tsconfig.json",
        }:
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
        elif path.startswith("docs/") or path in {
            "AGENTS.md",
            "CLAUDE.md",
            "README.md",
        }:
            continue
        else:
            unknown.append(path)

    return (LaneSelection.all(), unknown) if unknown else (lanes, [])


def _git_changed_files(start: str, end: str, *, three_dot: bool) -> list[str] | None:
    separator = "..." if three_dot else ".."
    try:
        result = subprocess.run(
            [
                "git",
                "-c",
                "core.quotepath=off",
                "diff",
                "--name-only",
                f"{start}{separator}{end}",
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


def _github_paths() -> list[str] | None:
    event_name = os.environ.get("EVENT_NAME")
    if event_name == "pull_request":
        base = os.environ.get("PR_BASE_SHA", "")
        head = os.environ.get("PR_HEAD_SHA", "")
        return _git_changed_files(base, head, three_dot=True) if base and head else None
    if event_name == "push":
        before = os.environ.get("PUSH_BEFORE_SHA", "")
        current = os.environ.get("CURRENT_SHA", "")
        if not before or before == "0" * 40 or not current:
            return None
        return _git_changed_files(before, current, three_dot=False)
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
        paths = _github_paths()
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
