"""Lab installation checks that run before any credentials or volumes are created."""

import shutil
from pathlib import Path

import pytest

from tests.ops_host_fixtures import OPS, run_script, stub_host

pytestmark = pytest.mark.tooling


@pytest.mark.parametrize(
    ("setting", "value", "remedy"),
    [
        ("ENGINE", "24.0.9", "Upgrade Docker Engine"),
        ("COMPOSE", "2.9.0", "Upgrade Docker Compose"),
        ("CPU", "linux/386", "amd64 or arm64"),
        ("RAM", "2000000000", "4 GB of memory"),
        ("BUSY", "1", "port 8123 is busy"),
        ("SPACE", "500000", "on Docker's disk"),
    ],
)
def test_lab_install_explains_what_to_fix(tmp_path: Path, setting: str, value: str, remedy: str):
    host = stub_host(tmp_path)
    installer = host / "deploy" / "fermplot"
    shutil.copy(OPS / "fermplot", installer)
    (host / "state" / "free-kb").write_text("12000000")
    (host / "bin" / "docker").write_text(
        """#!/bin/bash
case "$*" in
    version*Arch*) echo "${CPU:-linux/arm64}" ;;
    version*) echo "${ENGINE:-28.0.0}" ;;
    compose*) echo "${COMPOSE:-2.35.0}" ;;
    info*) echo "${RAM:-8000000000}" ;;
    run*)
        [[ ${BUSY:-0} == 0 ]] || exit 125
        echo "overlay 15000000 0 ${SPACE:-15000000} 0% /" ;;
    *) exit 2 ;;
esac
"""
    )

    result = run_script(host, installer, "install", "8123", **{setting: value})

    assert result.returncode == 1
    assert remedy in result.stderr
    assert not list((installer.parent / ".fermplot").iterdir())
