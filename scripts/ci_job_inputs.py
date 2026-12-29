"""Decide which paths select the tooling and browser-journey CI jobs."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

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
