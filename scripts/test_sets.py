"""Backend test sets the bounded gate chooses by rule rather than through the import graph."""

from __future__ import annotations

from pathlib import Path

from ci_changed import SCIENTIFIC_INPUTS

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND = REPO_ROOT / "backend"
CORE_MARK = "pytest.mark.core"
SCIENTIFIC_REGRESSION = "backend/tests/test_scientific_regression.py"


def script_tests(paths: list[str]) -> list[str]:
    """Return the backend tests that load a changed root ``scripts/`` file by name."""
    names = [Path(path).name for path in paths if path.startswith("scripts/")]
    if not names:
        return []
    return sorted(
        str(test.relative_to(REPO_ROOT))
        for test in (BACKEND / "tests").glob("test_*.py")
        if any(name in test.read_text() for name in names)
    )


def core_backend_tests() -> list[str]:
    """Return the test files that carry the ``core`` marker."""
    return sorted(
        str(path.relative_to(REPO_ROOT))
        for path in (BACKEND / "tests").rglob("test_*.py")
        if CORE_MARK in path.read_text()
    )


def scientific_regression_tests(paths: list[str]) -> list[str]:
    """Return the module that pins the scientific baselines when a diff can change them."""
    if any(path.startswith(SCIENTIFIC_INPUTS) for path in paths):
        return [SCIENTIFIC_REGRESSION]
    return []
