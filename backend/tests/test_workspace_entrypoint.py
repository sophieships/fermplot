"""Fail-closed tests for the backend container entrypoint."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

BACKEND_ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = BACKEND_ROOT / "docker-entrypoint.sh"
PLANS = ("/plans/first.json", "/plans/second.json")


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


def test_entrypoint_stops_on_migration_failure(tmp_path: Path):
    _failing_python(tmp_path)
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "MIGRATION_DATABASE_URL": "postgresql://migration.test/fermplot",
    }

    completed = subprocess.run(
        [str(ENTRYPOINT), "true"],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 17


def test_entrypoint_probes_application_database_after_migration(tmp_path: Path):
    executable = _failing_python(tmp_path)
    executable.write_text(executable.read_text().replace("exit 17", "exit 0"))
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "MIGRATION_DATABASE_URL": "postgresql://owner@migration-db/fermplot",
        "DATABASE_URL": "postgresql://app@app-db/fermplot",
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


@pytest.mark.parametrize(
    ("environment_name", "lab_install"),
    [("production", False), ("production", True), ("staging", False)],
)
def test_entrypoint_seeds_metric_catalog_outside_development(
    tmp_path: Path,
    environment_name: str,
    lab_install: bool,
):
    executable = _failing_python(tmp_path)
    executable.write_text(executable.read_text().replace("exit 17", "exit 0"))
    call_log = tmp_path / "python-calls.log"
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "MIGRATION_DATABASE_URL": "postgresql://owner@database/fermplot",
        "DATABASE_URL": "postgresql://app@database/fermplot",
        "ENV": environment_name,
        "FERMPLOT_LAB_INSTALL": "1" if lab_install else "0",
        "DEV_CANONICAL_UNIT_PLANS": " ".join(PLANS),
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
        "-m app.db.seeds.runner metrics" + (" --starter" if lab_install else ""),
        "-m app.db.workspace_readiness",
    ]
    assert "-m app.db.seeds.runner development" not in calls


@pytest.mark.parametrize(
    ("profile", "corpus_calls"),
    [
        ("none", []),
        (
            "minimal",
            [
                (
                    "-m scripts.synth_data.demo_data bootstrap --profile sandbox "
                    "--workspace development-sandbox --actor local-docker-startup"
                )
            ],
        ),
        (
            "demo",
            [
                (
                    "-m scripts.synth_data.demo_data bootstrap --profile sandbox "
                    "--workspace development-sandbox --actor local-docker-startup"
                ),
                (
                    "-m scripts.synth_data.demo_data bootstrap --profile company-preview "
                    "--workspace fictional-company-history --actor local-docker-startup"
                ),
            ],
        ),
        (
            "scale",
            [
                (
                    "-m scripts.synth_data.demo_data bootstrap --profile sandbox "
                    "--workspace development-sandbox --actor local-docker-startup"
                ),
                (
                    "-m scripts.synth_data.demo_data bootstrap --profile company-full "
                    "--workspace fictional-company-history --actor local-docker-startup"
                ),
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
        "DEV_DATA_PROFILE": profile,
        "DEV_CANONICAL_UNIT_PLANS": " ".join(PLANS),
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
        "-m app.db.seeds.runner metrics --starter",
        "-m app.db.workspace_readiness",
        *(
            f"-m app.db.adopt_canonical_units --plan {plan} --actor Dev --apply --fill"
            for plan in PLANS
        ),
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
    assert f"DEV_DATA_PROFILE={profile} requires ENV=development" in (completed.stderr)


@pytest.mark.parametrize("profile", ["minimal", "demo", "scale"])
def test_entrypoint_requires_owner_dsn_for_data_profiles(tmp_path: Path, profile: str):
    _failing_python(tmp_path)
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "DATABASE_URL": "postgresql://owner@database/fermplot",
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
    assert f"DEV_DATA_PROFILE={profile} requires MIGRATION_DATABASE_URL" in (completed.stderr)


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


OWNER_NAMES = ("POSTGRES_USER", "POSTGRES_PASSWORD", "MIGRATION_DATABASE_URL")
DROP_OWNER_CREDENTIALS = BACKEND_ROOT / "drop-owner-credentials.sh"


def _owner_environment(tmp_path: Path) -> dict[str, str]:
    return {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "POSTGRES_USER": "fermplot",
        "POSTGRES_PASSWORD": "owner-secret",
        "MIGRATION_DATABASE_URL": "postgresql://fermplot:owner-secret@database/fermplot",
        "DATABASE_URL": "postgresql://app@database/fermplot",
    }


def _environment_lines(stdout: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in stdout.splitlines() if "=" in line)


@pytest.mark.parametrize("environment_name", ["production", "development"])
def test_entrypoint_starts_the_app_without_the_owner_credentials(
    tmp_path: Path, environment_name: str
):
    executable = _failing_python(tmp_path)
    executable.write_text(executable.read_text().replace("exit 17", "exit 0"))
    call_log = tmp_path / "python-calls.log"
    environment = _owner_environment(tmp_path) | {
        "ENV": environment_name,
        "PYTHON_CALL_LOG": str(call_log),
    }

    completed = subprocess.run(
        [str(ENTRYPOINT), "env"],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert "-m alembic upgrade head" in call_log.read_text().splitlines()
    started = _environment_lines(completed.stdout)
    assert not set(OWNER_NAMES) & started.keys()
    assert started["DATABASE_URL"] == "postgresql://app@database/fermplot"


def test_dropping_the_owner_credentials_execs_the_command_in_place(tmp_path: Path):
    process = subprocess.Popen(
        [str(DROP_OWNER_CREDENTIALS), "sh", "-c", 'echo "pid=$$"; env'],
        env=_owner_environment(tmp_path),
        stdout=subprocess.PIPE,
        text=True,
    )
    stdout, _ = process.communicate()

    assert process.returncode == 0
    started = _environment_lines(stdout)
    assert started["pid"] == str(process.pid)
    assert not set(OWNER_NAMES) & started.keys()
    assert started["DATABASE_URL"] == "postgresql://app@database/fermplot"
