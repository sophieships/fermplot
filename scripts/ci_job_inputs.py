"""Decide which paths select the tooling, browser-journey and synthetic-data CI jobs."""

from __future__ import annotations

import ast
import re
from functools import cache
from pathlib import Path, PurePosixPath

from backend_import_graph import imported_modules, module_name

REPO_ROOT = Path(__file__).resolve().parents[1]

# What the ``tooling`` tests check. A change to any other file that backend tests read runs
# only the ``tooling_tree`` subset, which reads the application, test and frontend sources.
TOOLING_INPUTS = (
    "Makefile",
    "make/",
    "scripts/",
    ".githooks/pre-commit",
    ".github/",
    "docker/",
    "docker-compose",
    ".env.prod.example",
    ".repo-gates.toml",
    "infra/",
    "backend/pyproject.toml",
    "backend/uv.lock",
    "backend/.python-version",
    "backend/ruff-",
    "backend/docker-entrypoint.sh",
    "backend/drop-owner-credentials.sh",
    "backend/scripts/test_audit/",
)
TOOLING_MARK = "pytest.mark.tooling"

# The app shell and what drives it; `browser-journey` runs on every full run anyway.
BROWSER_JOURNEY_INPUTS = (
    "frontend/e2e/",
    "frontend/playwright.config.ts",
    "frontend/src/main.tsx",
    "frontend/src/router.tsx",
    "frontend/src/components/session-boundary.tsx",
    "frontend/src/components/workspace-app-shell.tsx",
    "frontend/src/lib/api/auth-session.ts",
    "frontend/src/providers/auth-provider.tsx",
    "backend/tests/browser_journey.py",
    "make/browser-journey.mk",
)


def selects_tooling(path: str) -> bool:
    """Return whether a path is an input of the tooling tests, one of them, or a helper they load."""
    if path.startswith(TOOLING_INPUTS):
        return not path.endswith((".md", "doc-style-exempt.txt"))
    name = PurePosixPath(path)
    if name.parent != PurePosixPath("backend/tests") or name.suffix != ".py":
        return False
    if name.name.startswith("test_"):
        test = REPO_ROOT / path
        return test.is_file() and TOOLING_MARK in test.read_text()
    return name.stem == "conftest" or any(
        name.stem in source
        for test in (REPO_ROOT / "backend/tests").glob("test_*.py")
        if TOOLING_MARK in (source := test.read_text())
    )


def selects_browser_journey(paths: list[str]) -> bool:
    return any(path.startswith(BROWSER_JOURNEY_INPUTS) and not path.endswith(".md") for path in paths)


DEPENDENCY_FILES = (
    "backend/pyproject.toml",
    "backend/uv.lock",
)
# What the synthetic-data generator tests read besides the modules they import.
SYNTH_INPUTS = (
    *DEPENDENCY_FILES,
    "backend/app/core/data_generation.py",
    "backend/sample-data/",
    "backend/scripts/analysis_scoring/",
    "backend/scripts/synth_data/",
    "backend/tests/ci_shards.py",
    "backend/tests/conftest.py",
    "backend/tests/fixtures/scientific_regression/profile.json",
    "backend/tests/scientific_regression/profile.py",
    "backend/tests/synth-durations.json",
    "backend/tests/test_synth_",
)
PROPOSER_INPUTS = {
    "backend/scripts/proposer_score.py",
    "backend/scripts/proposer_cases.py",
    "backend/tests/synth_layout_fixtures.py",
    "backend/tests/layout_profile_fixtures.py",
    "backend/tests/workbook_fixtures.py",
}


@cache
def _synth_imports() -> tuple[str, ...]:
    """Return the backend modules that the generator, its tests and its scoring import directly."""
    sources = [REPO_ROOT / path for path in PROPOSER_INPUTS]
    for prefix in SYNTH_INPUTS:
        pattern = f"{prefix}**/*.py" if prefix.endswith("/") else f"{prefix}*.py"
        sources.extend(REPO_ROOT.glob(pattern))
    return tuple({
        f"{name}." for path in sources
        for name in imported_modules(path, ast.parse(path.read_text(), str(path)))
    })


def _names_synth_marker(path: str) -> bool:
    """Return whether an existing file that pytest collects names the marker, under any alias."""
    test = REPO_ROOT / path
    return (
        path.startswith("backend/tests/")
        and (test.match("test_*.py") or test.match("*_test.py"))
        and test.is_file()
        and re.search(r"\bsynth\b", test.read_text()) is not None
    )


def selects_synth(paths: list[str]) -> bool:
    """Select the generator tests on their inputs and on the modules they import directly.

    Following imports further reaches almost the whole application, so the nightly run in
    contract-conformance.yml covers the rest. An imported package counts with its submodules.
    """
    if any(
        path.startswith(SYNTH_INPUTS) or path in PROPOSER_INPUTS or _names_synth_marker(path)
        for path in paths
    ):
        return True
    changed = [name for path in paths if (name := module_name(REPO_ROOT / path))]
    return any(f"{name}.".startswith(_synth_imports()) for name in changed)
