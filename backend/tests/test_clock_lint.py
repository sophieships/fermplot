"""The clock lint refuses every raw clock read in application code."""

import subprocess
import sys
from pathlib import Path

import pytest

CONFIG = Path(__file__).resolve().parents[1] / "ruff-clock.toml"

BANNED = [
    "from datetime import datetime, timezone\nx = datetime.now(timezone.utc)",
    "import datetime\nx = datetime.datetime.utcnow()",
    "from datetime import datetime\nx = datetime.today()",
    "from datetime import date\nx = date.today()",
    "import datetime as dt\nx = dt.date.today()",
    *(
        f"from sqlalchemy import func\nx = func.{name}()"
        for name in (
            "now",
            "current_timestamp",
            "localtimestamp",
            "statement_timestamp",
            "clock_timestamp",
            "transaction_timestamp",
        )
    ),
    "import sqlalchemy as sa\nx = sa.func.now()",
    "from sqlalchemy.sql import func\nx = func.clock_timestamp()",
    "from sqlalchemy.sql.expression import func\nx = func.statement_timestamp()",
    "from sqlalchemy.sql.functions import func\nx = func.clock_timestamp()",
    "from sqlalchemy.sql.functions import now\nx = now()",
]


def _lint(tmp_path: Path, source: str) -> subprocess.CompletedProcess:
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


@pytest.mark.parametrize("source", BANNED)
def test_a_raw_clock_read_is_refused(tmp_path, source):
    result = _lint(tmp_path, source)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "TID251" in result.stdout


def test_a_read_through_core_clock_passes(tmp_path):
    result = _lint(
        tmp_path,
        "from app.core.clock import database_now, statement_time, utc_now\n"
        "x = (utc_now(), statement_time(), database_now)",
    )

    assert result.returncode == 0, result.stdout + result.stderr
