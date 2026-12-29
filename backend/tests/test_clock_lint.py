"""Smoke test that ruff-clock.toml loads and flags raw clock reads while allowing app.core.clock."""

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

CONFIG = Path(__file__).resolve().parents[1] / "ruff-clock.toml"


def _lint(tmp_path: Path, source: str) -> subprocess.CompletedProcess[str]:
    module = tmp_path / "module.py"
    module.write_text(source + "\n")
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--no-cache",
            "--config",
            str(CONFIG),
            "--output-format",
            "concise",
            str(module),
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def test_raw_clock_reads_are_refused(tmp_path: Path) -> None:
    result = _lint(
        tmp_path,
        "from datetime import datetime, timezone\n"
        "import sqlalchemy as sa\n"
        "a = datetime.now(timezone.utc)\n"
        "b = sa.func.now()",
    )

    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.count("TID251") == 2


def test_a_read_through_core_clock_passes(tmp_path: Path) -> None:
    result = _lint(
        tmp_path,
        "from app.core.clock import database_now, statement_time, utc_now\n"
        "x = (utc_now(), statement_time(), database_now)",
    )

    assert result.returncode == 0, result.stdout + result.stderr
