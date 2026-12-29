"""Tests for backup and restore rehearsal against stubbed Docker and AWS commands."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKUP_SCRIPT = REPO_ROOT / "scripts" / "ops" / "pg-backup-to-s3.sh"
RESTORE_SCRIPT = REPO_ROOT / "scripts" / "ops" / "pg-restore-rehearsal.sh"

BACKUP_LISTING = (
    "2026-12-07 12:15:00      12345 2026-12-07-pre-0157.sql.gz\n"
    "2026-12-07 09:41:03      12288 2026-12-07.sql.gz\n"
    "2026-12-07 13:00:00        100 notes.txt"
)

STUB_DATE = """#!/bin/sh
case "$2" in
  +%F) echo 2026-12-07 ;;
  *) echo 2026-12-07T09:41:03Z ;;
esac
"""

STUB_DOCKER = """#!/bin/sh
if [ "$1 $2" = "exec -i" ]; then
  cat > /dev/null
  exit 0
fi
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
  if [ "$3" != "-" ]; then
    printf '%s\n' '-- PostgreSQL database dump' | gzip > "$4"
    exit $?
  fi
  cat > /dev/null
  [ "${STUB_FAIL:-}" = upload ] && exit 1
  printf '%s\n' "$4" > "$AWS_UPLOADED"
fi
if [ "$1 $2" = "s3 ls" ]; then
  case "$3" in
    */) printf '%s\n' "$STUB_LISTING" ;;
    *)
      case "${STUB_FAIL:-}" in
        list) exit 254 ;;
        verify) exit 1 ;;
      esac
      uploaded="$(cat "$AWS_UPLOADED")"
      if [ "$3" = "$uploaded" ] && [ "${STUB_FAIL:-}" = verify-prefix ]; then
        printf '2026-12-07 09:41:03      12288 %s.old\n' "${3##*/}"
      elif [ "$3" = "$uploaded" ] || [ "${STUB_EXISTING:-}" = exact ]; then
        printf '2026-12-07 09:41:03      12288 %s\n' "${3##*/}"
      elif [ "${STUB_EXISTING:-}" = prefix ]; then
        printf '2026-12-07 09:41:03      12288 %s.old\n' "${3##*/}"
      else
        exit 1
      fi
      ;;
  esac
fi
exit 0
"""


def _run_script(
    tmp_path: Path,
    *args: str,
    failure: str | None = None,
    selected_version: str | None = None,
    existing: str = "",
    script: Path = BACKUP_SCRIPT,
    listing: str = "2026-12-07 09:41:03      12288 2026-12-07.sql.gz",
) -> tuple[int, list[str]]:
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name, body in (("docker", STUB_DOCKER), ("aws", STUB_AWS), ("date", STUB_DATE)):
        stub = stubs / name
        stub.write_text(body)
        stub.chmod(0o755)
    deploy = tmp_path / "deploy"
    deploy.mkdir()
    env_file = deploy / ".env.prod"
    env_file.write_text('POSTGRES_USER=fermplot\nPOSTGRES_DB="fermplot"\n')
    calls = tmp_path / "aws-calls.log"
    calls.touch()
    uploaded = tmp_path / "aws-uploaded"
    uploaded.touch()
    environment = {
        **os.environ,
        "PATH": f"{stubs}:{os.environ['PATH']}",
        "TMPDIR": str(tmp_path),
        "AWS_CALL_LOG": str(calls),
        "AWS_UPLOADED": str(uploaded),
        "STUB_EXISTING": existing,
        "STUB_FAIL": failure or "",
        "STUB_LISTING": listing,
        "FERMPLOT_DEPLOY_DIR": str(deploy),
        "FERMPLOT_ENV_FILE": str(env_file),
        "FERMPLOT_BACKUP_BUCKET": "",
        "FERMPLOT_BACKUP_LOG": str(tmp_path / "backup.log"),
        "FERMPLOT_BACKUP_METRIC_REGION": "us-east-1",
        "FERMPLOT_BACKUP_PREFIX": "alpha",
    }
    environment.pop("FERMPLOT_BACKUP_AWS", None)
    environment.pop("FERMPLOT_BACKUP_FILE", None)
    if selected_version is not None:
        selected_client = stubs / "aws-pq"
        (stubs / "aws").rename(selected_client)
        environment["FERMPLOT_BACKUP_AWS"] = str(selected_client)
        environment["STUB_AWS_VERSION"] = selected_version
    completed = subprocess.run(
        [str(script), *args], env=environment, capture_output=True, text=True, check=False
    )

    return completed.returncode, calls.read_text().splitlines()


def test_a_verified_backup_publishes_one_heartbeat(tmp_path: Path):
    returncode, calls = _run_script(tmp_path)

    assert returncode == 0
    assert (
        "s3 cp - s3://fermplot-backups-123456789012/alpha/2026-12-07.sql.gz --only-show-errors"
        in calls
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
    returncode, calls = _run_script(tmp_path, failure=failure)

    assert returncode == 1
    assert not [call for call in calls if call.startswith("cloudwatch")]
    assert "FAILED" in (tmp_path / "backup.log").read_text()


def test_backup_does_not_verify_a_longer_key(tmp_path: Path):
    returncode, calls = _run_script(tmp_path, failure="verify-prefix")

    assert returncode == 1
    assert any(call.startswith("s3 cp - ") for call in calls)
    assert not any(call.startswith("cloudwatch ") for call in calls)
    log = (tmp_path / "backup.log").read_text()
    assert "alpha/2026-12-07.sql.gz is not listed after upload" in log


def test_backup_refuses_an_existing_key(tmp_path: Path):
    returncode, calls = _run_script(tmp_path, existing="exact")

    assert returncode == 1
    assert "s3 ls s3://fermplot-backups-123456789012/alpha/2026-12-07.sql.gz" in calls
    assert not any(call.startswith("s3 cp ") for call in calls)
    assert "alpha/2026-12-07.sql.gz already exists" in (tmp_path / "backup.log").read_text()


def test_backup_refuses_to_upload_when_the_listing_fails(tmp_path: Path):
    returncode, calls = _run_script(tmp_path, failure="list")

    assert returncode == 1
    assert not any(call.startswith("s3 cp ") for call in calls)
    assert "cannot list" in (tmp_path / "backup.log").read_text()


@pytest.mark.parametrize("existing", ["", "prefix"])
def test_backup_uploads_to_the_suffixed_key(tmp_path: Path, existing: str):
    returncode, calls = _run_script(tmp_path, "--suffix", "pre-0157", existing=existing)

    assert returncode == 0
    assert (
        "s3 cp - s3://fermplot-backups-123456789012/alpha/2026-12-07-pre-0157.sql.gz --only-show-errors"
        in calls
    )


@pytest.mark.parametrize("suffix", ["pre/0157", "pre 0157", ""])
def test_backup_rejects_an_invalid_suffix_before_aws(tmp_path: Path, suffix: str):
    returncode, calls = _run_script(tmp_path, "--suffix", suffix)

    assert returncode == 1
    assert calls == []
    assert "--suffix must match" in (tmp_path / "backup.log").read_text()


def test_backup_accepts_a_supported_explicit_aws_cli(tmp_path: Path):
    returncode, calls = _run_script(tmp_path, selected_version="2.34.54")

    assert returncode == 0
    assert calls[0] == "--version"
    assert any(call.startswith("s3 cp - ") for call in calls)
    assert any(call.startswith("cloudwatch put-metric-data") for call in calls)


@pytest.mark.parametrize("version", ["1.22.34", "2.33.99", "2.34.53"])
def test_backup_rejects_an_unsupported_explicit_aws_cli(tmp_path: Path, version: str):
    returncode, calls = _run_script(tmp_path, selected_version=version)

    assert returncode == 1
    assert calls == ["--version"]
    assert "AWS CLI must be version 2.34.54" in (tmp_path / "backup.log").read_text()


def test_backup_logs_recent_dumps_in_modification_order(tmp_path: Path):
    returncode, _ = _run_script(tmp_path, listing=BACKUP_LISTING)

    assert returncode == 0
    recent = (tmp_path / "backup.log").read_text().split("recent backups:\n")[1]
    assert [line.split()[-1] for line in recent.splitlines()[:-1]] == [
        "2026-12-07.sql.gz",
        "2026-12-07-pre-0157.sql.gz",
    ]


def test_restore_rehearsal_downloads_the_most_recently_modified_dump(tmp_path: Path):
    returncode, calls = _run_script(tmp_path, script=RESTORE_SCRIPT, listing=BACKUP_LISTING)

    assert returncode == 0
    sources = [call.split()[2] for call in calls if call.startswith("s3 cp ")]
    assert sources == ["s3://fermplot-backups-123456789012/alpha/2026-12-07-pre-0157.sql.gz"]
