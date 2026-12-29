"""Host bootstrap makes Docker wait for the alpha data volume before it starts."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

REPO_ROOT = Path(__file__).resolve().parents[2]
BOOTSTRAP_SCRIPT = REPO_ROOT / "infra" / "alpha" / "bootstrap-host.sh"
DROP_IN = "/etc/systemd/system/docker.service.d/require-data-volume.conf"

STUB_SUDO = """#!/bin/sh
echo "$*" >> "$SUDO_CALL_LOG"
if [ "$1" = tee ]; then
  mkdir -p "$(dirname "$HOST_ROOT$2")"
  cat > "$HOST_ROOT$2"
fi
exit 0
"""

# The device never appears, so the wait loop ends at once and the script stops there.
STUB_SEQ = "#!/bin/sh\nexit 0\n"


def _run_bootstrap(tmp_path: Path) -> subprocess.CompletedProcess[str]:
    stubs = tmp_path / "bin"
    stubs.mkdir(exist_ok=True)
    for name, body in (("sudo", STUB_SUDO), ("seq", STUB_SEQ)):
        stub = stubs / name
        stub.write_text(body)
        stub.chmod(0o755)
    environment = {
        **os.environ,
        "PATH": f"{stubs}:{os.environ['PATH']}",
        "SUDO_CALL_LOG": str(tmp_path / "sudo-calls.log"),
        "HOST_ROOT": str(tmp_path / "host"),
    }
    return subprocess.run(
        ["bash", str(BOOTSTRAP_SCRIPT), "vol-0123456789abcdef0"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def test_bootstrap_requires_the_data_volume_mount_for_docker_before_waiting_for_the_volume(
    tmp_path: Path,
):
    completed = _run_bootstrap(tmp_path)

    assert completed.returncode == 1
    assert "data volume vol-0123456789abcdef0 is not attached" in completed.stderr
    drop_in = tmp_path / "host" / DROP_IN.lstrip("/")
    assert drop_in.read_text() == "[Unit]\nRequiresMountsFor=/srv/fermplot\n"
    calls = (tmp_path / "sudo-calls.log").read_text().splitlines()
    assert calls.index("systemctl daemon-reload") > calls.index(f"tee {DROP_IN}")


def test_a_second_bootstrap_leaves_the_same_drop_in(tmp_path: Path):
    _run_bootstrap(tmp_path)
    _run_bootstrap(tmp_path)

    drop_in = tmp_path / "host" / DROP_IN.lstrip("/")
    assert drop_in.read_text() == "[Unit]\nRequiresMountsFor=/srv/fermplot\n"
