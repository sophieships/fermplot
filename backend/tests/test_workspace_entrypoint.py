"""Fail-closed tests for development workspace enforcement startup."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = BACKEND_ROOT / "docker-entrypoint.sh"


def _failing_python(tmp_path: Path) -> Path:
    executable = tmp_path / "python"
    executable.write_text(
        """#!/bin/sh
if [ "$1" = "-m" ] && [ "$2" = "alembic" ]; then
  exit 17
fi
exit 0
"""
    )
    executable.chmod(0o755)
    return executable


@pytest.mark.parametrize(
    ("enforcement", "expected_returncode"),
    (("true", 17), ("TRUE", 17), ("false", 0), ("invalid", 1)),
)
def test_entrypoint_migration_failure_respects_enforcement(
    tmp_path: Path,
    enforcement: str,
    expected_returncode: int,
):
    _failing_python(tmp_path)
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "MIGRATION_DATABASE_URL": "postgresql://migration.test/fermplot",
        "WORKSPACE_ENFORCEMENT_ENABLED": enforcement,
    }

    completed = subprocess.run(
        [str(ENTRYPOINT), "true"],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == expected_returncode
    if enforcement == "invalid":
        assert "must be 'true' or 'false'" in completed.stderr
