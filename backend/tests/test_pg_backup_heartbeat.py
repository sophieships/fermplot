"""The nightly backup script publishes its heartbeat only after a verified upload."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKUP_SCRIPT = REPO_ROOT / "scripts" / "ops" / "pg-backup-to-s3.sh"

STUB_DOCKER = """#!/bin/sh
if [ "${STUB_FAIL:-}" = dump ]; then
  echo "pg_dump: connection refused" >&2
  exit 1
fi
echo "-- PostgreSQL database dump"
"""

STUB_AWS = """#!/bin/sh
echo "$*" >> "$AWS_CALL_LOG"
if [ "$1" = "--version" ]; then
  echo "aws-cli/${STUB_AWS_VERSION:-2.34.54} Python/3.13.1 Linux"
fi
if [ "$1 $2" = "sts get-caller-identity" ]; then
  echo 123456789012
fi
if [ "$1 $2" = "s3api head-bucket" ]; then
  [ "${STUB_FAIL:-}" = owner ] && exit 254
fi
if [ "$1 $2" = "s3 cp" ]; then
  cat > /dev/null
  [ "${STUB_FAIL:-}" = upload ] && exit 1
fi
if [ "$1 $2" = "s3 ls" ]; then
  case "$3" in
    *.sql.gz) [ "${STUB_FAIL:-}" = verify ] && exit 1 ;;
  esac
  echo "2026-10-22 09:41:03   12.0 KiB 2026-10-22.sql.gz"
fi
exit 0
"""


def _run_backup(
    tmp_path: Path, failure: str | None, *, selected_version: str | None = None
) -> tuple[int, list[str]]:
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name, body in (("docker", STUB_DOCKER), ("aws", STUB_AWS)):
        stub = stubs / name
        stub.write_text(body)
        stub.chmod(0o755)
    deploy = tmp_path / "deploy"
    deploy.mkdir()
    (deploy / ".env.prod").write_text('POSTGRES_USER=fermplot\nPOSTGRES_DB="fermplot"\n')
    calls = tmp_path / "aws-calls.log"
    calls.touch()
    environment = {
        **os.environ,
        "PATH": f"{stubs}:{os.environ['PATH']}",
        "AWS_CALL_LOG": str(calls),
        "FERMPLOT_DEPLOY_DIR": str(deploy),
        "FERMPLOT_BACKUP_LOG": str(tmp_path / "backup.log"),
        "FERMPLOT_BACKUP_PREFIX": "alpha",
    }
    environment.pop("FERMPLOT_BACKUP_AWS", None)
    if selected_version is not None:
        selected_client = stubs / "aws-pq"
        (stubs / "aws").rename(selected_client)
        environment["FERMPLOT_BACKUP_AWS"] = str(selected_client)
        environment["STUB_AWS_VERSION"] = selected_version
    if failure:
        environment["STUB_FAIL"] = failure

    completed = subprocess.run(
        [str(BACKUP_SCRIPT)], env=environment, capture_output=True, text=True, check=False
    )

    return completed.returncode, calls.read_text().splitlines()


def test_a_verified_backup_publishes_one_heartbeat(tmp_path: Path):
    returncode, calls = _run_backup(tmp_path, failure=None)

    assert returncode == 0
    assert any(
        call.startswith("s3 cp - s3://fermplot-backups-123456789012/alpha/") for call in calls
    )
    heartbeats = [call for call in calls if call.startswith("cloudwatch put-metric-data")]
    assert heartbeats == [
        (
            "cloudwatch put-metric-data --region us-east-1 --namespace fermplot/capacity"
            " --metric-name backup_succeeded --dimensions Prefix=alpha --value 1 --unit Count"
        )
    ]


@pytest.mark.parametrize("failure", ["owner", "dump", "upload", "verify"])
def test_a_failed_backup_publishes_no_heartbeat(tmp_path: Path, failure: str):
    returncode, calls = _run_backup(tmp_path, failure=failure)

    assert returncode == 1
    assert not [call for call in calls if call.startswith("cloudwatch")]
    assert "FAILED" in (tmp_path / "backup.log").read_text()


def test_backup_accepts_a_supported_explicit_aws_cli(tmp_path: Path):
    returncode, calls = _run_backup(tmp_path, failure=None, selected_version="2.34.54")

    assert returncode == 0
    assert calls[0] == "--version"
    assert any(call.startswith("s3 cp - ") for call in calls)
    assert any(call.startswith("cloudwatch put-metric-data") for call in calls)


@pytest.mark.parametrize("version", ["1.22.34", "2.33.99", "2.34.53"])
def test_backup_rejects_an_unsupported_explicit_aws_cli(tmp_path: Path, version: str):
    returncode, calls = _run_backup(tmp_path, failure=None, selected_version=version)

    assert returncode == 1
    assert calls == ["--version"]
    assert "AWS CLI must be version 2.34.54" in (tmp_path / "backup.log").read_text()
