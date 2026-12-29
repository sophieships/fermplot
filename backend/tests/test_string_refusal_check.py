"""Tests for the plain-string 422 gate (scripts/check_string_refusals.py)."""

import importlib.util
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_string_refusals.py"
SPEC = importlib.util.spec_from_file_location("check_string_refusals", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
check_string_refusals = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = check_string_refusals
SPEC.loader.exec_module(check_string_refusals)


def _check(tmp_path: Path, source: str, capsys) -> tuple[int, str]:
    path = tmp_path / "backend/app/api/endpoints/sample.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)
    status = check_string_refusals.main(["--root", str(tmp_path)])
    return status, capsys.readouterr().out


@pytest.mark.parametrize(
    "source",
    [
        'raise HTTPException(422, detail="Name is required")\n',
        'raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"Bad {x}")\n',
        'raise HTTPException(422, "Bad " + reason)\n',
        'raise Refusal(RefusalKind.INVALID, text="Name is required")\n',
        'raise Refusal(RefusalKind.INVALID, None, text="Name is required")\n',
    ],
)
def test_a_plain_string_422_fails_with_its_line(tmp_path, capsys, source):
    status, out = _check(tmp_path, "def handler():\n    " + source, capsys)

    assert status == 1
    assert out.startswith("backend/app/api/endpoints/sample.py:2: ")


@pytest.mark.parametrize(
    "source",
    [
        'raise HTTPException(422, detail={"code": "name_required"})\n',
        'raise HTTPException(409, detail="Busy")\n',
        'raise Refusal(RefusalKind.INVALID, "name_required", message="Name is required")\n',
        'raise Refusal(RefusalKind.RATE_LIMITED, text="Rate limit exceeded")\n',
        "raise HTTPException(422, detail=detail)\n",
    ],
)
def test_a_coded_422_or_another_status_passes(tmp_path, capsys, source):
    status, out = _check(tmp_path, "def handler():\n    " + source, capsys)

    assert (status, out) == (0, "")
