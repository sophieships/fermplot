"""Tests for the fake ORM migration gate."""

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_fake_db_doubles.py"
SOURCE = "backend/tests/nested/test_routes.py"
ALLOWLIST = "backend/fake-db-allowlist.txt"


def _write(root: Path, name: str, contents: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents)


def _check(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--root", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "source",
    [
        "class FakeRunDB: pass",
        "def fixture():\n    class _FakePhaseQuery: pass",
        "class FakeTestSession: pass",
        "class FakeTestDatabase: pass",
        "from tests.db_doubles import FakeQuery",
        "import db_doubles as doubles",
        "import tests.identity_doubles",
        "from identity_doubles import matches_criterion",
        "from tests import db_doubles as doubles",
        "from .. import identity_doubles as doubles",
    ],
)
def test_new_fake_orm_double_is_rejected(tmp_path, source):
    _write(tmp_path, SOURCE, source)
    _write(tmp_path, ALLOWLIST, "")

    result = _check(tmp_path)

    assert result.returncode == 1
    assert f"{SOURCE}: use PostgreSQL" in result.stderr


def test_listed_legacy_files_and_shared_modules_are_accepted(tmp_path):
    _write(tmp_path, SOURCE, "class FakeRunDB: pass")
    _write(tmp_path, "backend/tests/db_doubles.py", "class FakeQuery: pass")
    _write(tmp_path, "backend/tests/identity_doubles.py", "class FakeSession: pass")
    _write(tmp_path, ALLOWLIST, f"# Legacy sites\n\n{SOURCE}\n")

    assert _check(tmp_path).returncode == 0


def test_stale_entries_are_rejected(tmp_path):
    _write(tmp_path, SOURCE, "class FakeTransport: pass")
    _write(tmp_path, ALLOWLIST, f"{SOURCE}\n")

    result = _check(tmp_path)

    assert result.returncode == 1
    assert f"{SOURCE}: delete the stale allowlist entry" in result.stderr


def test_new_allowlist_paths_are_rejected_against_the_base(tmp_path):
    _write(tmp_path, ALLOWLIST, "# Existing allowlist\n")
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", ALLOWLIST], cwd=tmp_path, check=True)
    base = subprocess.check_output(["git", "write-tree"], cwd=tmp_path, text=True).strip()
    _write(tmp_path, SOURCE, "class FakeRunDB: pass")
    _write(tmp_path, ALLOWLIST, f"{SOURCE}\n")

    result = _check(tmp_path, "--base", base)

    assert result.returncode == 1
    assert f"{SOURCE}: delete the new allowlist entry" in result.stderr
