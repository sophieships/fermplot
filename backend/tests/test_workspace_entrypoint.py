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
if [ -n "${PYTHON_CALL_LOG:-}" ]; then
  echo "$*" >> "$PYTHON_CALL_LOG"
fi
if [ "$1" = "-m" ] && [ "$2" = "alembic" ]; then
  exit 17
fi
if [ "$1" = "-m" ] && [ "$2" = "app.db.workspace_readiness" ]; then
  exit "${READINESS_EXIT:-0}"
fi
exit 0
"""
    )
    executable.chmod(0o755)
    return executable


@pytest.mark.parametrize(
    ("enforcement", "expected_returncode"),
    (("true", 17), ("TRUE", 17), ("false", 17), ("invalid", 1)),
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


def test_entrypoint_probes_application_database_after_migration(tmp_path: Path):
    executable = _failing_python(tmp_path)
    executable.write_text(executable.read_text().replace("exit 17", "exit 0"))
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "MIGRATION_DATABASE_URL": "postgresql://owner@migration-db/fermplot",
        "DATABASE_URL": "postgresql://app@app-db/fermplot",
        "WORKSPACE_ENFORCEMENT_ENABLED": "true",
        "READINESS_EXIT": "23",
    }

    completed = subprocess.run(
        [str(ENTRYPOINT), "true"],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 23
    assert "Validating workspace enforcement schema" in completed.stdout
    assert "Starting app" not in completed.stdout


def test_entrypoint_seeds_metric_catalog_before_runtime_readiness(tmp_path: Path):
    executable = _failing_python(tmp_path)
    executable.write_text(executable.read_text().replace("exit 17", "exit 0"))
    call_log = tmp_path / "python-calls.log"
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "MIGRATION_DATABASE_URL": "postgresql://owner@database/fermplot",
        "DATABASE_URL": "postgresql://app@database/fermplot",
        "WORKSPACE_ENFORCEMENT_ENABLED": "true",
        "ENV": "development",
        "PYTHON_CALL_LOG": str(call_log),
    }

    completed = subprocess.run(
        [str(ENTRYPOINT), "true"],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0
    calls = call_log.read_text().splitlines()
    # Readiness refuses an empty catalog, so the seed has to precede it.
    assert calls.index("-m app.db.seeds.runner metrics") < calls.index(
        "-m app.db.workspace_readiness"
    )
    assert calls.index("-m app.db.workspace_readiness") < calls.index(
        "-m app.db.seeds.runner development"
    )


@pytest.mark.parametrize("environment_name", ["production", "staging"])
def test_entrypoint_seeds_metric_catalog_outside_development(
    tmp_path: Path,
    environment_name: str,
):
    executable = _failing_python(tmp_path)
    executable.write_text(executable.read_text().replace("exit 17", "exit 0"))
    call_log = tmp_path / "python-calls.log"
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "MIGRATION_DATABASE_URL": "postgresql://owner@database/fermplot",
        "DATABASE_URL": "postgresql://app@database/fermplot",
        "WORKSPACE_ENFORCEMENT_ENABLED": "true",
        "ENV": environment_name,
        "PYTHON_CALL_LOG": str(call_log),
    }

    completed = subprocess.run(
        [str(ENTRYPOINT), "true"],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0
    calls = call_log.read_text().splitlines()
    assert calls == [
        "-",
        "-m alembic upgrade head",
        "-m app.db.seeds.runner metrics",
        "-m app.db.workspace_readiness",
    ]
    # Identity seeding stays development-only.
    assert "-m app.db.seeds.runner development" not in calls


def test_entrypoint_seeds_metric_catalog_without_workspace_enforcement(tmp_path: Path):
    executable = _failing_python(tmp_path)
    executable.write_text(executable.read_text().replace("exit 17", "exit 0"))
    call_log = tmp_path / "python-calls.log"
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "MIGRATION_DATABASE_URL": "postgresql://owner@database/fermplot",
        "DATABASE_URL": "postgresql://app@database/fermplot",
        "WORKSPACE_ENFORCEMENT_ENABLED": "false",
        "PYTHON_CALL_LOG": str(call_log),
    }

    completed = subprocess.run(
        [str(ENTRYPOINT), "true"],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0
    assert "-m app.db.seeds.runner metrics" in call_log.read_text().splitlines()


@pytest.mark.parametrize(
    ("profile", "corpus_calls"),
    [
        ("none", []),
        (
            "minimal",
            [
                "-m scripts.synth_data.demo_data bootstrap --profile sandbox "
                "--workspace development-sandbox --actor local-docker-startup"
            ],
        ),
        (
            "demo",
            [
                "-m scripts.synth_data.demo_data bootstrap --profile sandbox "
                "--workspace development-sandbox --actor local-docker-startup",
                "-m scripts.synth_data.demo_data bootstrap --profile company-preview "
                "--workspace fictional-company-history --actor local-docker-startup",
            ],
        ),
        (
            "scale",
            [
                "-m scripts.synth_data.demo_data bootstrap --profile sandbox "
                "--workspace development-sandbox --actor local-docker-startup",
                "-m scripts.synth_data.demo_data bootstrap --profile company-full "
                "--workspace fictional-company-history --actor local-docker-startup",
            ],
        ),
    ],
)
def test_entrypoint_runs_exact_development_data_profile(
    tmp_path: Path,
    profile: str,
    corpus_calls: list[str],
):
    executable = _failing_python(tmp_path)
    executable.write_text(executable.read_text().replace("exit 17", "exit 0"))
    call_log = tmp_path / "python-calls.log"
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "MIGRATION_DATABASE_URL": "postgresql://owner@database/fermplot",
        "DATABASE_URL": "postgresql://app@database/fermplot",
        "WORKSPACE_ENFORCEMENT_ENABLED": "true",
        "DEV_DATA_PROFILE": profile,
        "ENV": "development",
        "PYTHON_CALL_LOG": str(call_log),
    }

    completed = subprocess.run(
        [str(ENTRYPOINT), "true"],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0
    calls = call_log.read_text().splitlines()
    assert calls == [
        "-",
        "-m alembic upgrade head",
        "-m app.db.seeds.runner metrics",
        "-m app.db.workspace_readiness",
        "-m app.db.seeds.runner development",
        *corpus_calls,
    ]


@pytest.mark.parametrize("profile", ["minimal", "demo", "scale"])
def test_entrypoint_rejects_data_profiles_outside_development(
    tmp_path: Path,
    profile: str,
):
    _failing_python(tmp_path)
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "WORKSPACE_ENFORCEMENT_ENABLED": "true",
        "DEV_DATA_PROFILE": profile,
        "ENV": "production",
    }

    completed = subprocess.run(
        [str(ENTRYPOINT), "true"],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 1
    assert f"DEV_DATA_PROFILE={profile} requires development workspace enforcement" in (
        completed.stderr
    )


@pytest.mark.parametrize("profile", ["minimal", "demo", "scale"])
def test_entrypoint_requires_owner_dsn_for_data_profiles(tmp_path: Path, profile: str):
    _failing_python(tmp_path)
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "DATABASE_URL": "postgresql://owner@database/fermplot",
        "WORKSPACE_ENFORCEMENT_ENABLED": "true",
        "DEV_DATA_PROFILE": profile,
        "ENV": "development",
    }
    environment.pop("MIGRATION_DATABASE_URL", None)

    completed = subprocess.run(
        [str(ENTRYPOINT), "true"],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 1
    assert f"DEV_DATA_PROFILE={profile} requires MIGRATION_DATABASE_URL" in (
        completed.stderr
    )


@pytest.mark.parametrize("profile", ["", "sandbox", "TRUE", "full", "Demo"])
def test_entrypoint_rejects_unknown_data_profile_before_startup(
    tmp_path: Path,
    profile: str,
):
    _failing_python(tmp_path)
    call_log = tmp_path / "python-calls.log"
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "DEV_DATA_PROFILE": profile,
        "PYTHON_CALL_LOG": str(call_log),
    }

    completed = subprocess.run(
        [str(ENTRYPOINT), "true"],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 1
    assert "must be one of: none, minimal, demo, scale" in completed.stderr
    assert not call_log.exists()
