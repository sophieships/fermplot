"""Tests for the type-check baseline gate (scripts/check_type_baseline.py)."""

import importlib.util
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_type_baseline.py"
SPEC = importlib.util.spec_from_file_location("check_type_baseline", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
check_type_baseline = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = check_type_baseline
SPEC.loader.exec_module(check_type_baseline)

ERROR = {"rule": "invalid-argument-type", "startColumn": 1, "endColumn": 9, "lineCount": 1}


def _check(
    tmp_path: Path,
    *,
    errors: dict[str, int],
    recorded: int,
    recorded_tests: int = 0,
    extra: tuple[str, ...] = (),
) -> int:
    baseline = tmp_path / check_type_baseline.BASELINE
    baseline.parent.mkdir(parents=True)
    files = {path: [ERROR] * count for path, count in errors.items()}
    baseline.write_text(json.dumps({"version": 0, "files": files}))
    metrics = tmp_path / check_type_baseline.RECORDED
    metrics.parent.mkdir(parents=True)
    metrics.write_text(
        json.dumps(
            {
                "metrics": {
                    "backend.type_errors": recorded,
                    "backend.test_type_errors": recorded_tests,
                }
            }
        )
    )
    return check_type_baseline.main(["--root", str(tmp_path), *extra])


def test_a_baseline_at_the_recorded_count_passes(tmp_path):
    assert (
        _check(tmp_path, errors={"app/a.py": 2, "tests/a.py": 3}, recorded=2, recorded_tests=3) == 0
    )


def test_a_baseline_with_fewer_errors_than_recorded_passes(tmp_path):
    assert _check(tmp_path, errors={"app/a.py": 1}, recorded=3) == 0


def test_a_baseline_that_grew_past_the_recorded_count_fails(tmp_path, capsys):
    assert _check(tmp_path, errors={"app/a.py": 4}, recorded=3, recorded_tests=2) == 1
    assert "holds 4 type errors for backend.type_errors" in capsys.readouterr().err


def test_a_test_baseline_that_grew_past_the_recorded_count_fails(tmp_path, capsys):
    assert _check(tmp_path, errors={"tests/a.py": 4}, recorded=2, recorded_tests=3) == 1
    assert "holds 4 type errors for backend.test_type_errors" in capsys.readouterr().err


def test_count_prints_the_number_of_errors_for_recording(tmp_path, capsys):
    assert (
        _check(
            tmp_path,
            errors={"app/a.py": 2, "app/b.py": 2, "tests/a.py": 3},
            recorded=0,
            extra=("--count",),
        )
        == 0
    )
    assert capsys.readouterr().out.splitlines() == [
        "backend.type_errors=4",
        "backend.test_type_errors=3",
    ]
