"""A response child under its production address-space cap still reaches its database."""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from app.workers.response_control import ClaimedAttempt
from app.workers.response_supervisor import CHILD_ADDRESS_SPACE_BYTES

pytestmark = [
    pytest.mark.core,
    pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_AS is enforced on Linux only"),
]

_CHILD = """
import socket
import sys

from app.workers import response_child


def resolve(_claimed, **_options):
    socket.getaddrinfo("localhost", 5432)
    return {"outcome": "resolved"}


sys.exit(response_child.main(run=resolve))
"""


def test_a_capped_child_resolves_its_database_host(tmp_path):
    """The real handshake applies the production cap before the work resolves a host name."""
    now = datetime.now(timezone.utc)
    claimed = ClaimedAttempt(
        attempt_id=uuid4(), token=uuid4(), job_id=uuid4(), workspace_id=uuid4(),
        experiment_id=uuid4(), run_id=uuid4(), response_id=uuid4(), spec_version_id=uuid4(),
        attempt_number=1, claimed_at=now, sql_deadline_at=now + timedelta(minutes=1),
        wall_deadline_at=now + timedelta(minutes=1), lease_seconds=30,
    )
    descriptor = {
        "attempt": claimed.as_dict(),
        "storage_root": str(tmp_path),
        "max_retained_bytes": 1,
        "address_space_bytes": CHILD_ADDRESS_SPACE_BYTES,
    }

    child = subprocess.run(
        [sys.executable, "-c", _CHILD],
        input=json.dumps(descriptor) + "\nGO\n",
        capture_output=True,
        text=True,
        timeout=60,
        cwd=Path(__file__).resolve().parents[1],
        env=os.environ.copy(),
        check=False,
    )

    assert child.returncode == 0, child.stderr
    assert json.loads(child.stdout.splitlines()[-1]) == {"outcome": "resolved"}
