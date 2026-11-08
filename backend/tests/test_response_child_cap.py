"""Each contained child keeps its whole work budget once its address-space cap is set."""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from uuid import uuid4

import pytest

from app.schemas.response_preview import PreviewClaim, PreviewDescriptor
from app.workers.artifact_child import CHILD_WORK_ADDRESS_SPACE_BYTES as ARTIFACT_BUDGET
from app.workers.artifact_child import encode_claim
from app.workers.artifact_control import ArtifactClaim
from app.workers.preview_supervisor import PREVIEW_WORK_ADDRESS_SPACE_BYTES as PREVIEW_BUDGET
from app.workers.response_control import ClaimedAttempt
from app.workers.response_supervisor import CHILD_WORK_ADDRESS_SPACE_BYTES as RESPONSE_BUDGET

pytestmark = [
    pytest.mark.core,
    pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_AS is enforced on Linux only"),
]

_CHILD = """
import json
import resource
import socket
import sys

from {module} import main
{report_import}


def vm_size():
    with open("/proc/self/status") as status:
        return next(int(line.split()[1]) * 1024 for line in status if line.startswith("VmSize:"))


capped = {{}}
setrlimit = resource.setrlimit


def recording_setrlimit(which, limits):
    if which == resource.RLIMIT_AS:
        capped.update(baseline=vm_size(), cap=limits[0])
    setrlimit(which, limits)


resource.setrlimit = recording_setrlimit


def work(_claim, **_options):
    socket.getaddrinfo("localhost", 5432)
    preloaded = "_sqlite3" in sys.modules
    import sqlite3

    sqlite3.connect(":memory:").close()
    block = bytearray(128 * 1024**2)
    block[::4096] = b"\\x01" * (len(block) // 4096)
    print(json.dumps({{**capped, "sqlite_preloaded": preloaded}}), flush=True)
    return {report}


sys.exit(main(run=work))
"""


def _response(now, tmp_path):
    claimed = ClaimedAttempt(
        attempt_id=uuid4(), token=uuid4(), job_id=uuid4(), workspace_id=uuid4(),
        experiment_id=uuid4(), run_id=uuid4(), response_id=uuid4(), spec_version_id=uuid4(),
        attempt_number=1, claimed_at=now, sql_deadline_at=now + timedelta(minutes=1),
        wall_deadline_at=now + timedelta(minutes=1), lease_seconds=30,
    )
    return json.dumps({
        "attempt": claimed.as_dict(),
        "storage_root": str(tmp_path),
        "max_retained_bytes": 1,
        "work_address_space_bytes": RESPONSE_BUDGET,
        "wall_deadline_monotonic": monotonic() + 60,
    })


def _artifact(now, _tmp_path):
    claim = ArtifactClaim(
        request_id=uuid4(), attempt_id=uuid4(), attempt_number=1, token=uuid4(),
        workspace_id=uuid4(), artifact_id=uuid4(), target_version_id=uuid4(),
        expected_head_materialization_id=None, kind="figure", admission_id=uuid4(),
        intent={}, sql_deadline_at=now + timedelta(minutes=1),
        wall_deadline_at=now + timedelta(minutes=1),
    )
    return json.dumps({
        "claim": encode_claim(claim),
        "work_address_space_bytes": ARTIFACT_BUDGET,
        "wall_deadline_monotonic": monotonic() + 60,
    })


def _preview(now, tmp_path):
    claim = PreviewClaim(
        preview_id=uuid4(), admission_id=uuid4(), token=uuid4(), workspace_id=uuid4(),
        experiment_id=uuid4(), run_id=uuid4(), deadline_at=now + timedelta(minutes=1),
    )
    return PreviewDescriptor(
        claim=claim, storage_root=str(tmp_path), work_address_space_bytes=PREVIEW_BUDGET,
        deadline_monotonic=monotonic() + 60,
    ).model_dump_json()


@pytest.mark.parametrize("module,descriptor,budget,report_import,report", [
    ("app.workers.response_child", _response, RESPONSE_BUDGET, "", '{"outcome": "measured"}'),
    ("app.workers.artifact_child", _artifact, ARTIFACT_BUDGET, "", '{"outcome": "measured"}'),
    (
        "app.workers.preview_child", _preview, PREVIEW_BUDGET,
        "from app.schemas.response_preview import PreviewChildFailure",
        'PreviewChildFailure(code="preview_cancelled")',
    ),
])
def test_a_capped_child_keeps_its_work_budget_above_its_baseline(
    tmp_path, module, descriptor, budget, report_import, report
):
    """Under the real handshake's cap the work resolves a host, maps a new library and allocates."""
    script = _CHILD.format(module=module, report_import=report_import, report=report)

    child = subprocess.run(
        [sys.executable, "-c", script],
        input=descriptor(datetime.now(timezone.utc), tmp_path) + "\nGO\n",
        capture_output=True,
        text=True,
        timeout=60,
        cwd=Path(__file__).resolve().parents[1],
        env=os.environ.copy(),
        check=False,
    )

    assert child.returncode == 0, child.stderr
    measured = json.loads(next(line for line in child.stdout.splitlines() if "baseline" in line))
    assert measured["sqlite_preloaded"] is False
    assert measured["cap"] - measured["baseline"] >= budget
