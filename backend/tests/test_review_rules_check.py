"""Tests for the review-rules gate (scripts/check_review_rules.py)."""

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_review_rules.py"
SPEC = importlib.util.spec_from_file_location("check_review_rules", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
check_review_rules = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = check_review_rules
SPEC.loader.exec_module(check_review_rules)


def _check(tmp_path: Path, files: dict[str, str], allowlist: str = "") -> int:
    for relative, source in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    allowlist_path = tmp_path / "scripts/review-rules-allowlist.txt"
    allowlist_path.parent.mkdir(parents=True, exist_ok=True)
    allowlist_path.write_text(allowlist)
    return check_review_rules.main(["--root", str(tmp_path)])


@pytest.mark.parametrize(
    "assertion",
    [
        "assert UPLOAD_LIMIT == '10/minute'",
        "assert AuthMode.API_KEY.value == 'api_key'",
        "assert 'text/csv' in ALLOWED_MIME_TYPES",
        "assert set(RunUpdate.model_fields) == {'name', 'notes'}",
        "assert len(limits.CORPUS_FILES) == 10",
    ],
)
def test_a_test_restating_a_constant_fails(tmp_path, capsys, assertion):
    status = _check(tmp_path, {"backend/tests/test_things.py": f"def test_x():\n    {assertion}\n"})

    assert status == 1
    assert "constant-assert backend/tests/test_things.py::test_x" in capsys.readouterr().err


@pytest.mark.parametrize(
    "assertion",
    [
        "assert response.json()['limit'] == 10",
        "assert parse_limit(UPLOAD_LIMIT) == (10, 60)",
        "assert _CONFIG is not None",
        "assert response.status_code == HTTPStatus.OK",
        "assert Mode.API_KEY.value == configured.value",
    ],
)
def test_a_test_of_behaviour_passes(tmp_path, assertion):
    assert (
        _check(tmp_path, {"backend/tests/test_things.py": f"def test_x():\n    {assertion}\n"}) == 0
    )


def test_a_listed_site_passes_and_a_stale_line_fails(tmp_path, capsys):
    source = "class TestLimits:\n    def test_x(self):\n        assert LIMIT == 5\n"
    key = "constant-assert backend/tests/test_things.py::TestLimits.test_x\n"

    assert _check(tmp_path, {"backend/tests/test_things.py": source}, key) == 0
    assert _check(tmp_path, {"backend/tests/test_things.py": "def test_y():\n    pass\n"}, key) == 1
    assert "delete the stale line" in capsys.readouterr().err
