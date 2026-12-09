"""Tests for the HTTPException migration gate."""

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_http_exceptions.py"
SOURCE = "backend/app/api/things.py"
LISTED = """
class Things:
    async def create(self):
        if self.conflict:
            raise HTTPException(409)
        raise HTTPException(422)
"""


def _check(tmp_path, source, allowlist):
    path = tmp_path / SOURCE
    path.parent.mkdir(parents=True)
    path.write_text(source)
    (tmp_path / "backend/http-exception-allowlist.txt").write_text(allowlist)
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--root", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_listed_function_covers_all_its_raises(tmp_path):
    result = _check(
        tmp_path, LISTED, "# One line per function\nbackend/app/api/things.py::Things.create\n"
    )

    assert result.returncode == 0


@pytest.mark.parametrize(
    ("source", "scope"),
    [
        ("raise HTTPException(422)\n", "<module>"),
        ("def create():\n    raise fastapi.HTTPException(422)\n", "create"),
        (
            (
                "from fastapi import HTTPException as Failure\n"
                "def create():\n    err = Failure(422)\n    raise err\n"
            ),
            "create",
        ),
    ],
)
def test_an_unlisted_raise_fails(tmp_path, source, scope):
    result = _check(tmp_path, source, "")

    assert result.returncode == 1
    assert f"backend/app/api/things.py::{scope}" in result.stderr


def test_a_stale_allowlist_line_fails(tmp_path):
    result = _check(
        tmp_path,
        LISTED,
        "backend/app/api/things.py::Things.create\nbackend/app/api/things.py::old\n",
    )

    assert result.returncode == 1
    assert "backend/app/api/things.py::old: delete the stale allowlist line" in result.stderr
