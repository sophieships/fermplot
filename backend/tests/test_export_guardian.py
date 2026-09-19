"""Bounded guardian replies and cleanup after protocol refusal."""

import os
import subprocess
import sys
from time import monotonic
from types import SimpleNamespace

import pytest

from app.workers import export_guardian


_GUARDIAN = r"""
import os, select, shutil, sys, tempfile
from pathlib import Path
root, fault_stage, mode = sys.argv[1:]
os.write(1, b"ready\n")
if sys.stdin.buffer.readline() != b"START\n":
    raise SystemExit(0)
directory = Path(tempfile.mkdtemp(dir=root, prefix="export-test-"))

def reply(stage, content):
    if stage == fault_stage:
        if mode == "silent":
            sys.stdin.buffer.read()
            return False
        if mode == "partial":
            os.write(1, b"part")
            sys.stdin.buffer.read()
            return False
        if mode == "steady":
            while not select.select([0], [], [], 0.1)[0]:
                os.write(1, b"x")
            return False
        if mode == "oversize":
            os.write(1, b"x" * 1024 * 1024)
            return False
        if mode == "exit":
            raise SystemExit(0)
        if mode == "failure":
            raise RuntimeError("guardian failed")
    os.write(1, content + b"\n")
    return True

try:
    if reply("directory", os.fsencode(directory)):
        if sys.stdin.buffer.readline():
            reply("registration", b"registered")
        sys.stdin.buffer.read()
finally:
    shutil.rmtree(directory)
"""


@pytest.fixture
def guardian_process(tmp_path, monkeypatch):
    original_popen = subprocess.Popen
    processes = []

    def launch(stage="none", mode="valid"):
        process = original_popen(
            [sys.executable, "-c", _GUARDIAN, str(tmp_path), stage, mode],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            bufsize=0,
        )
        processes.append(process)
        ready, reason = export_guardian.FramedReader(process.stdout.fileno()).read(
            deadline=monotonic() + export_guardian.REPLY_SECONDS, limit=len(b"ready")
        )
        assert reason is None and ready == b"ready"

        def popen(_command, **_kwargs):
            process.stdin.write(b"START\n")
            process.stdin.flush()
            return process

        monkeypatch.setattr(export_guardian.subprocess, "Popen", popen)
        monkeypatch.setattr(
            export_guardian.os, "pidfd_open", lambda _pid: os.open(os.devnull, os.O_RDONLY),
            raising=False,
        )
        if mode != "valid":
            monkeypatch.setattr(export_guardian, "REPLY_SECONDS", 0.5)
        return processes

    yield launch
    for process in processes:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        process.stdin.close()
        process.stdout.close()


def _assert_cleaned(process, tmp_path):
    assert process.returncode is not None
    assert process.stdin.closed and process.stdout.closed
    assert list(tmp_path.iterdir()) == []


def test_valid_directory_and_registration_replies_share_one_binary_reader(
    guardian_process, tmp_path
):
    processes = guardian_process()
    with export_guardian.guard_attempt(
        tmp_path, prefix="export-test-", deadline=monotonic() + 5
    ) as guard:
        assert guard.path.is_dir()
        guard.register(SimpleNamespace(pid=123, start_ticks=456))
        assert not guard.process.text_mode
    _assert_cleaned(processes[0], tmp_path)


@pytest.mark.parametrize("stage", ["directory", "registration"])
@pytest.mark.parametrize(
    ("mode", "reason"),
    [
        ("silent", "frame_deadline_exceeded"),
        ("partial", "frame_deadline_exceeded"),
        ("steady", "frame_deadline_exceeded"),
        ("oversize", "frame_too_large"),
        ("exit", "invalid_reply"),
        ("failure", "invalid_reply"),
    ],
)
def test_refused_replies_close_pipes_and_allow_guardian_cleanup(
    guardian_process, tmp_path, stage, mode, reason
):
    processes = guardian_process(stage, mode)
    started = monotonic()
    with pytest.raises(RuntimeError) as caught:
        with export_guardian.guard_attempt(
            tmp_path, prefix="export-test-", deadline=started + 5
        ) as guard:
            guard.register(SimpleNamespace(pid=123, start_ticks=456))
    refusal = caught.value
    if "cleanup failed" in str(refusal):
        refusal = refusal.__context__
    assert reason in str(refusal)
    assert monotonic() - started < 3
    _assert_cleaned(processes[0], tmp_path)


@pytest.mark.parametrize("stage", ["directory", "registration"])
def test_reply_deadline_is_clamped_to_the_attempt_deadline(
    guardian_process, tmp_path, monkeypatch, stage
):
    processes = guardian_process(stage, "silent")
    monkeypatch.setattr(export_guardian, "REPLY_SECONDS", 5)
    started = monotonic()
    deadline = started + 5 if stage == "registration" else started - 1
    expected_deadline = deadline
    observed = []
    original_read = export_guardian.FramedReader.read

    def read(reader, **kwargs):
        observed.append(kwargs["deadline"])
        return original_read(reader, **kwargs)

    monkeypatch.setattr(export_guardian.FramedReader, "read", read)
    with pytest.raises(RuntimeError, match="frame_deadline_exceeded"):
        with export_guardian.guard_attempt(
            tmp_path, prefix="export-test-", deadline=deadline
        ) as guard:
            expected_deadline = monotonic() - 1
            guard.deadline = expected_deadline
            guard.register(SimpleNamespace(pid=123, start_ticks=456))
    assert len(observed) == (1 if stage == "directory" else 2)
    assert observed[-1] == expected_deadline
    _assert_cleaned(processes[0], tmp_path)


def test_pipes_close_even_when_guardian_exit_cannot_be_proven(
    guardian_process, tmp_path, monkeypatch
):
    processes = guardian_process()
    original_wait = None
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            with export_guardian.guard_attempt(
                tmp_path, prefix="export-test-", deadline=monotonic() + 5
            ) as guard:
                original_wait = guard.process.wait

                def unproven_exit(timeout):
                    raise subprocess.TimeoutExpired("guardian", timeout)

                monkeypatch.setattr(guard.process, "wait", unproven_exit)
        assert processes[0].stdin.closed and processes[0].stdout.closed
    finally:
        if original_wait is not None:
            monkeypatch.setattr(processes[0], "wait", original_wait)
            original_wait(timeout=5)
    _assert_cleaned(processes[0], tmp_path)
