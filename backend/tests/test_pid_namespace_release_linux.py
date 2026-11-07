"""A real PID namespace: the release refuses while its process lives and releases after it exits.

It needs Linux and an unprivileged user namespace in which to create the PID namespace.
The integration lane runs it on hosts that allow one. `make ci-export-containment` runs it
under the export seccomp profile, which allows that, and sets PID_NAMESPACE_REQUIRED so a
missing capability fails there instead of skipping.
"""

import os
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import ResponseJobAttempt
from app.workers import response_control
from app.workers.stranded_release import NamespaceInUse, ProcFs, release_pid_namespace
from app.workers.process_identity import HostIdentity, host_boot_id
from tests.response_fixtures import _queued_jobs, claim_under, responses as responses

pytestmark = pytest.mark.integration

NAMESPACE_HOLDER = """
import os, sys
os.unshare(os.CLONE_NEWUSER | os.CLONE_NEWPID)
child = os.fork()
if child == 0:
    sys.stdin.read()
    os._exit(0)
print(child, flush=True)
os.waitpid(child, 0)
"""


class OwnProcesses(ProcFs):
    """Procfs limited to this user's processes, the ones a non-root test can read."""

    def pids(self) -> list[int]:
        owned = []
        for pid in super().pids():
            try:
                if (self.root / str(pid)).stat().st_uid == os.getuid():
                    owned.append(pid)
            except FileNotFoundError:
                continue
        return owned


def _pid_namespace_unavailable() -> str | None:
    if not sys.platform.startswith("linux"):
        return "needs Linux"
    probe = subprocess.run(
        [sys.executable, "-c", "import os; os.unshare(os.CLONE_NEWUSER | os.CLONE_NEWPID)"],
        capture_output=True, text=True, check=False,
    )
    if probe.returncode != 0:
        return "cannot create an unprivileged PID namespace: " + probe.stderr.strip().splitlines()[-1]
    return None


@pytest.fixture
def namespace_process():
    reason = _pid_namespace_unavailable()
    if reason is not None:
        if os.environ.get("PID_NAMESPACE_REQUIRED"):
            pytest.fail(reason)
        pytest.skip(reason)
    holder = subprocess.Popen(
        [sys.executable, "-c", NAMESPACE_HOLDER],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        member = int(holder.stdout.readline())
        yield holder, os.stat(f"/proc/{member}/ns/pid").st_ino
    finally:
        holder.kill()
        holder.wait()


def _state(pid: int) -> str:
    stat = open(f"/proc/{pid}/stat").read()
    return stat[stat.rindex(")") + 2]


@pytest.fixture
def unrelated_zombie():
    child = subprocess.Popen([sys.executable, "-c", ""])
    deadline = monotonic() + 10
    while _state(child.pid) != "Z":
        assert monotonic() < deadline, "the child never exited"
        sleep(0.05)
    try:
        yield child.pid
    finally:
        child.wait()


def test_release_waits_for_the_namespace_process_to_exit(
    namespace_process, responses, monkeypatch, unrelated_zombie
):
    client, engine, _actor, catalogue = responses
    holder, inode = namespace_process
    assert inode != os.stat("/proc/self/ns/pid").st_ino
    _queued_jobs(client, engine, catalogue, runs=1)
    monkeypatch.setattr(response_control, "ACTIVE_LIMIT_PER_WORKSPACE", 1)
    boot = host_boot_id()
    claimed = claim_under(engine, HostIdentity(boot, inode, uuid4()))

    with pytest.raises(NamespaceInUse, match="lives in it"):
        release_pid_namespace(engine, inode=inode, boot_id=boot, proc=OwnProcesses())
    with Session(engine) as db:
        assert db.get(ResponseJobAttempt, claimed.attempt_id).released_at is None

    holder.stdin.close()
    assert holder.wait(timeout=10) == 0
    result = release_pid_namespace(engine, inode=inode, boot_id=boot, proc=OwnProcesses())

    assert result["released"] == [{"family": "response", "attempt_id": str(claimed.attempt_id)}]
    assert _state(unrelated_zombie) == "Z"
    with Session(engine) as db:
        attempt = db.get(ResponseJobAttempt, claimed.attempt_id)
        assert attempt.released_at is not None
        assert attempt.terminal_reason == "supervisor_lost"
