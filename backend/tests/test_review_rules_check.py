"""Tests for the review-rules gate (scripts/check_review_rules.py)."""

import importlib.util
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_review_rules.py"
SPEC = importlib.util.spec_from_file_location("check_review_rules", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
check_review_rules = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = check_review_rules
SPEC.loader.exec_module(check_review_rules)

TEST_FILE = "backend/tests/test_things.py"
APPLICATION = """\
from enum import StrEnum as TextEnum
from pydantic import BaseModel as Schema
from typing import Final

UPLOAD_LIMIT: str = "10/minute"
ALLOWED_MIME_TYPES = ("text/csv",)
BOUND = -2
cutoff: Final[int] = 4

class AuthMode(TextEnum):
    API_KEY = "api_key"
    SESSION = "session"

class Update(Schema):
    name: str

class RunUpdate(Update):
    notes: str

class Job:
    API_KEY = object()
"""
IMPORTS = """\
import app.limits
from app import limits
import app.limits as app_limits
from app.limits import ALLOWED_MIME_TYPES, BOUND, AuthMode, Job, RunUpdate, cutoff
from app.reexports import LIMIT as upload_limit
"""


def _check(tmp_path: Path, source: str, allowlist: str = "", *args: str) -> int:
    files = {
        ".repo-gates.toml": (REPO_ROOT / ".repo-gates.toml").read_text(encoding="utf-8"),
        TEST_FILE: source,
        "backend/app/limits.py": APPLICATION,
        "backend/app/reexports/__init__.py": "from ..limits import UPLOAD_LIMIT as LIMIT\n",
        "scripts/review-rules-allowlist.txt": allowlist,
    }
    for relative, text in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return check_review_rules.main(["--root", str(tmp_path), *args])


@pytest.mark.parametrize(
    "assertion",
    [
        "assert upload_limit == '10/minute'",
        "assert app.limits.UPLOAD_LIMIT == '10/minute'",
        "assert len(limits.ALLOWED_MIME_TYPES) == 1",
        "assert app_limits.BOUND == -2",
        "assert cutoff == 4",
        "assert AuthMode.API_KEY.value != 'session'",
        "assert 'text/csv' in ALLOWED_MIME_TYPES",
        "assert BOUND in [-2, 2]",
        "assert set(RunUpdate.model_fields) == {'name', 'notes'}",
        "assert RunUpdate.model_fields.keys() == {'name', 'notes'}",
        "assert {mode.value for mode in AuthMode} == {'api_key', 'session'}",
        "assert [mode.value for mode in AuthMode] == ['api_key', 'session']",
        "assert frozenset(mode.value for mode in AuthMode) == {'api_key', 'session'}",
        "assert [AuthMode.API_KEY.value, AuthMode.SESSION.value] == ['api_key', 'session']",
        "assert (-2, '10/minute') == (BOUND, upload_limit)",
        "assert 1 == len(ALLOWED_MIME_TYPES) == observed",
        "assert observed == 1 and (BOUND == -2 and observed >= 0)",
    ],
)
def test_a_test_restating_a_constant_fails(tmp_path, capsys, assertion):
    assert _check(tmp_path, f"{IMPORTS}\ndef test_x():\n    {assertion}\n") == 1

    assert "constant-assert backend/tests/test_things.py::test_x" in capsys.readouterr().err


@pytest.mark.parametrize(
    "assertion",
    [
        "assert response.json()['limit'] == 10",
        "assert parse_limit(upload_limit) == (10, 60)",
        "assert response.status_code == HTTPStatus.OK",
        "assert AuthMode.API_KEY.value == configured.value",
        "assert Job.API_KEY.value == 'api_key'",
        "assert response.OK == 200",
        "assert run.model_fields == {'name'}",
        "assert [item.value for item in readings] == [1, 2]",
        "assert 'image/png' not in ALLOWED_MIME_TYPES",
        "assert observed == 1 or BOUND == -2",
        "assert upload_limit is not None",
        "assert len(ALLOWED_MIME_TYPES) == 1.0 + 0",
    ],
)
def test_a_test_of_behaviour_passes(tmp_path, assertion):
    assert _check(tmp_path, f"{IMPORTS}\ndef test_x():\n    {assertion}\n") == 0


def test_classes_defined_in_tests_are_ignored(tmp_path):
    source = """\
from enum import Enum
from pydantic import BaseModel

class LocalColor(Enum):
    RED = "red"

class LocalModel(BaseModel):
    name: str

def test_module_classes():
    assert LocalColor.RED.value == "red"
    assert {color.value for color in LocalColor} == {"red"}
    assert LocalModel.model_fields.keys() == {"name"}

def test_function_class():
    class Status(Enum):
        READY = "ready"

    assert Status.READY.value == "ready"
"""
    assert _check(tmp_path, source) == 0


def test_names_assigned_in_test_code_and_parameters_shadow_imports(tmp_path):
    source = f"""{IMPORTS}
from app.limits import BOUND as MODULE_VALUE

MODULE_VALUE = int(4)

def test_x(is_ready, AuthMode):
    AUC = sum([2.5, 5.0])
    assert AUC == 7.5 and is_ready
    assert AuthMode.API_KEY.value == 'api_key'
    assert MODULE_VALUE == 4

def test_y():
    BOUND = int(5)
    assert BOUND == 5

def test_z():
    other = 2
    def test_nested():
        assert other == 2
"""
    assert _check(tmp_path, source) == 0


def test_a_local_import_is_resolved_in_its_scope(tmp_path, capsys):
    source = """\
class TestLimits:
    def test_x(self):
        from app.limits import BOUND as limit
        assert limit == -2
"""
    assert _check(tmp_path, source, "", "--list") == 0

    assert capsys.readouterr().out.splitlines() == [
        "backend/tests/test_things.py:4: constant-assert backend/tests/test_things.py::TestLimits.test_x"
    ]


def test_generic_scopes_are_scanned(tmp_path, capsys):
    source = """\
from app.limits import BOUND

def test_outer[T](value: T):
    assert BOUND == -2

class TestLimits[T]:
    def test_inner[U](self, value: U):
        assert BOUND == -2
"""
    assert _check(tmp_path, source, "", "--list") == 0

    assert capsys.readouterr().out.splitlines() == [
        "backend/tests/test_things.py:4: constant-assert backend/tests/test_things.py::test_outer",
        "backend/tests/test_things.py:8: constant-assert backend/tests/test_things.py::TestLimits.test_inner",
    ]


def test_a_listed_site_passes_and_a_stale_line_fails(tmp_path, capsys):
    source = "from app.limits import BOUND\nassert BOUND == -2\n"
    key = "constant-assert backend/tests/test_things.py::<module>\n"

    assert _check(tmp_path, source, f"# Existing findings\n  \n{key}") == 0
    assert _check(tmp_path, source, key * 2) == 1

    assert "delete the stale line" in capsys.readouterr().err


@pytest.mark.parametrize(
    "line", [" {key}", "{key} ", "{key}\u2028{key}", "constant-assert invalid"]
)
@pytest.mark.parametrize("args", [(), ("--list",)])
def test_a_malformed_allowlist_entry_reports_its_line(tmp_path, capsys, line, args):
    source = "from app.limits import BOUND\nassert BOUND == -2\n"
    key = "constant-assert backend/tests/test_things.py::<module>"
    allowlist = f"# Existing findings\n{line.format(key=key)}\n"

    assert _check(tmp_path, source, allowlist, *args) == 1

    assert (
        "scripts/review-rules-allowlist.txt:2: invalid allowlist entry" in capsys.readouterr().err
    )


def test_tombstone_hasattr_on_imported_symbol_fails_while_local_instance_passes(tmp_path, capsys):
    bad = "from app import limits\n\ndef test_removed():\n    assert not hasattr(limits, 'OLD')\n"
    assert _check(tmp_path, bad) == 1
    assert "tombstone-assert backend/tests/test_things.py::test_removed" in capsys.readouterr().err

    good = "def test_instance():\n    obj = object()\n    assert not hasattr(obj, 'metrics')\n"
    assert _check(tmp_path, good) == 0


def test_test_files_are_capped_at_50kb(tmp_path, capsys):
    under = "def test_ok():\n    assert True\n" + ("# pad\n" * 5_500)
    assert len(under.encode()) > 20_000
    assert len(under.encode()) < 50_000
    assert _check(tmp_path, under) == 0

    over = "def test_big():\n    assert True\n" + ("# pad\n" * 9_000)
    assert len(over.encode()) > 50_000
    assert _check(tmp_path, over) == 1
    assert "exceeds the test file-size limit (50,000 bytes)" in capsys.readouterr().err
