"""The host proof reads PID namespace links and nsfs bind mounts from procfs text."""

import errno
import os
import sys

import pytest

from app.workers import stranded_release
from app.workers.stranded_release import (
    INITIAL_PID_NAMESPACE_INODE,
    ProcFs,
    namespace_link_inode,
    namespace_references,
    nsfs_mount_points,
)
from tests.response_fixtures import FakeProc

DEAD = 4026532456
HOST_MOUNTS = """\
22 1 0:21 / /proc rw,nosuid,nodev,noexec,relatime shared:12 - proc proc rw
25 1 259:2 / / rw,relatime shared:1 - ext4 /dev/nvme0n1p2 rw
"""
HELD_MOUNTS = HOST_MOUNTS + (
    f"612 25 0:4 pid:[{DEAD}] /run/holder/pid rw shared:1 - nsfs nsfs rw\n"
    "613 25 0:4 net:[4026532999] /run/holder/net rw shared:1 - nsfs nsfs rw\n"
    "614 25 0:4 pid:[4026532111] /run/other/pid rw - nsfs nsfs rw\n"
)


def test_a_namespace_link_names_its_inode_and_nothing_else_does():
    assert namespace_link_inode(f"pid:[{DEAD}]") == DEAD
    assert namespace_link_inode(f"pid:[{DEAD}]\n") == DEAD
    assert namespace_link_inode(f"net:[{DEAD}]") is None
    assert namespace_link_inode("pid:[]") is None
    assert namespace_link_inode("/proc/1/ns/pid") is None


def test_only_an_nsfs_mount_of_that_pid_namespace_counts():
    assert nsfs_mount_points(HELD_MOUNTS, DEAD) == ["/run/holder/pid"]
    assert nsfs_mount_points(HOST_MOUNTS, DEAD) == []
    assert nsfs_mount_points(HELD_MOUNTS, 4026532999) == []
    assert nsfs_mount_points("garbage\n\n12 1 0:1\n", DEAD) == []


def test_a_namespace_nothing_refers_to_has_no_references():
    proc = FakeProc({1: ("pid:[4026531836]", HOST_MOUNTS), 77: ("pid:[4026532001]", HOST_MOUNTS)})

    assert namespace_references(proc, DEAD) == []


def test_a_member_process_a_bind_mount_and_an_unreadable_process_each_refuse():
    proc = FakeProc({
        1: ("pid:[4026531836]", HELD_MOUNTS),
        40: (f"pid:[{DEAD}]", HELD_MOUNTS),
        41: (PermissionError(errno.EACCES, "Permission denied"), HOST_MOUNTS),
        42: (FileNotFoundError(errno.ENOENT, "gone"), HOST_MOUNTS),
    })

    assert namespace_references(proc, DEAD) == [
        "process 40 lives in it",
        "process 41 cannot be read (Permission denied)",
        "it is bind-mounted at /run/holder/pid (seen by process 1)",
    ]


def test_an_unreaped_process_is_judged_by_its_namespace_link_alone():
    unreaped = OSError(errno.EINVAL, "Invalid argument")
    proc = FakeProc({
        1: ("pid:[4026531836]", HOST_MOUNTS),
        50: ("pid:[4026532001]", unreaped),
        51: (f"pid:[{DEAD}]", unreaped),
        52: ("pid:[4026532001]", PermissionError(errno.EACCES, "Permission denied")),
    })

    assert namespace_references(proc, DEAD) == [
        "process 51 lives in it",
        "process 52 mount table cannot be read (Permission denied)",
    ]


def test_procfs_reads_links_and_mount_tables_under_its_root(tmp_path):
    for pid, link, table in ((1, "pid:[4026531836]", HOST_MOUNTS), (40, f"pid:[{DEAD}]", "")):
        (tmp_path / str(pid) / "ns").mkdir(parents=True)
        os.symlink(link, tmp_path / str(pid) / "ns" / "pid")
        (tmp_path / str(pid) / "mountinfo").write_text(table)
    (tmp_path / "self").mkdir()
    proc = ProcFs(tmp_path)

    assert proc.pids() == [1, 40]
    assert namespace_references(proc, DEAD) == ["process 40 lives in it"]


@pytest.mark.parametrize(
    ("euid", "own", "refusal"),
    [(1000, INITIAL_PID_NAMESPACE_INODE, "run as root"), (0, 4026532001, "run on the host")],
)
def test_the_command_runs_only_as_root_in_the_host_pid_namespace(
    monkeypatch, capsys, euid, own, refusal
):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://unused@localhost/unused")
    monkeypatch.setattr(sys, "argv", ["release", "--pid-namespace-inode", str(DEAD)])
    monkeypatch.setattr(stranded_release.os, "geteuid", lambda: euid)
    monkeypatch.setattr(stranded_release, "pid_namespace_inode", lambda: own)
    monkeypatch.setattr(stranded_release, "control_engine", pytest.fail)

    with pytest.raises(SystemExit):
        stranded_release.main()

    assert refusal in capsys.readouterr().err
