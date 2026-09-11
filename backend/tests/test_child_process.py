"""Bounded byte framing shared by contained child protocols."""

import os
from time import monotonic

import pytest

from app.workers.child_process import FramedReader


@pytest.fixture
def pipe():
    read_fd, write_fd = os.pipe()
    try:
        yield FramedReader(read_fd), write_fd
    finally:
        os.close(read_fd)
        os.close(write_fd)


def test_coalesced_frames_and_partial_trailing_bytes_survive_reads(pipe):
    reader, write_fd = pipe
    os.write(write_fd, b"identity\nreport\ntail")
    assert reader.read(deadline=monotonic() + 1, limit=32) == (b"identity", None)
    assert reader.read(deadline=monotonic() + 1, limit=32) == (b"report", None)
    os.write(write_fd, b"end\n")
    assert reader.read(deadline=monotonic() + 1, limit=32) == (b"tailend", None)


def test_incomplete_eof_is_refused():
    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, b"partial")
        os.close(write_fd)
        assert FramedReader(read_fd).read(deadline=monotonic() + 1, limit=32) == (
            None, "frame_incomplete"
        )
    finally:
        os.close(read_fd)


def test_control_refusal_precedes_a_ready_complete_frame(pipe):
    reader, write_fd = pipe
    os.write(write_fd, b"complete\n")
    assert reader.read(
        deadline=monotonic() + 1, limit=32, poll=lambda: "cancelled"
    ) == (None, "cancelled")


def test_deadline_is_rechecked_after_control_poll(pipe, monkeypatch):
    reader, write_fd = pipe
    os.write(write_fd, b"complete\n")
    clock = [0.0]
    monkeypatch.setattr("app.workers.child_process.monotonic", lambda: clock[0])

    def poll():
        clock[0] = 2.0

    assert reader.read(deadline=1.0, limit=32, poll=poll) == (
        None, "frame_deadline_exceeded"
    )
