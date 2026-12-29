"""Tests for the HTTPException migration gate."""

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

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


def _check(tmp_path, source, allowlist, imports=None):
    for name, contents in {SOURCE: source, **(imports or {})}.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents)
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
            "import starlette.exceptions\nraise starlette.exceptions.HTTPException(422)\n",
            "<module>",
        ),
        (
            "from starlette import exceptions as errors\nraise errors.HTTPException(422)\n",
            "<module>",
        ),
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


def test_a_subclass_declaration_needs_its_own_key(tmp_path):
    result = _check(tmp_path, "class Refused(fastapi.HTTPException):\n    pass\n", "")

    assert result.returncode == 1
    assert "backend/app/api/things.py::Refused" in result.stderr


def test_a_raise_of_an_imported_indirect_subclass_needs_its_own_key(tmp_path):
    result = _check(
        tmp_path,
        "from app.api import failures as errors\nraise errors.Child(422)\n",
        "backend/app/api/base.py::Base\nbackend/app/api/failures.py::Child\n",
        {
            "backend/app/api/base.py": (
                "from starlette.exceptions import HTTPException as StarletteError\n"
                "class Base(StarletteError):\n    pass\n"
            ),
            "backend/app/api/failures.py": (
                "from .base import Base as Parent\nclass Child(Parent):\n    pass\n"
            ),
        },
    )

    assert result.returncode == 1
    assert "backend/app/api/things.py::<module>" in result.stderr


@pytest.mark.parametrize("annotation", ["HttpError", "'Child'"])
def test_a_call_to_an_imported_annotated_factory_needs_its_own_key(tmp_path, annotation):
    result = _check(
        tmp_path,
        "from .factories import refused as fail\ndef create():\n    raise fail()\n",
        "backend/app/api/factories.py::Child\n",
        {
            "backend/app/api/factories.py": (
                "from fastapi.exceptions import HTTPException as HttpError\n"
                "class Child(HttpError):\n    pass\n"
                f"def refused() -> {annotation}:\n    return Child(422)\n"
            ),
        },
    )

    assert result.returncode == 1
    assert "backend/app/api/things.py::create" in result.stderr


def test_a_call_to_an_annotated_method_needs_its_own_key(tmp_path):
    result = _check(
        tmp_path,
        "class Service:\n"
        "    def refused(self) -> fastapi.HTTPException:\n"
        "        return fastapi.HTTPException(422)\n"
        "    def create(self):\n"
        "        raise self.refused()\n",
        "",
    )

    assert result.returncode == 1
    assert "backend/app/api/things.py::Service.create" in result.stderr
