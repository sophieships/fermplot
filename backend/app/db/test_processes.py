"""Supervise the subprocesses of disposable database runs."""

import ctypes
import os
import signal
import subprocess
import sys
import time
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager, suppress
from pathlib import Path

_POLL_INTERVAL = 0.05
_ESCALATION_GRACE = 0.5
_DUPLICATE_SIGNAL_WINDOW = 0.25
_REAP_GRACE = 5
_TERMINATION_SIGNALS = (signal.SIGINT, signal.SIGTERM)


def _process_table() -> list[tuple[int, int, int]]:
    output = subprocess.check_output(["ps", "-axo", "pid=,ppid=,pgid="], text=True)
    return [
        (int(pid), int(parent), int(group))
        for pid, parent, group in map(str.split, output.splitlines())
    ]


def _descendant_groups(pid: int) -> set[int]:
    groups = set()
    parents = [pid]
    processes = _process_table()
    for parent in parents:
        for child, child_parent, group in processes:
            if child_parent == parent:
                parents.append(child)
                groups.add(group)
    return groups


def _only_zombies_remain(group: int) -> bool:
    """Return whether macOS refused a signal because every group member has already exited."""
    if sys.platform != "darwin":
        return False
    output = subprocess.check_output(["ps", "-axo", "pgid=,stat="], text=True)
    members = (line.split() for line in output.splitlines())
    return all("Z" in state for member_group, state in members if int(member_group) == group)


def _kill_group(group: int, signum: int) -> None:
    try:
        os.killpg(group, signum)
    except ProcessLookupError:
        pass
    except PermissionError:
        if not _only_zombies_remain(group):
            raise


def _await_group_exit(group: int) -> None:
    """Wait for a killed group to be reaped; zombies left at the deadline hold no resources."""
    deadline = time.monotonic() + _REAP_GRACE
    while True:
        zombies = False
        try:
            os.killpg(group, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            if not _only_zombies_remain(group):
                raise
            zombies = True
        if time.monotonic() >= deadline:
            if zombies:
                return
            raise TimeoutError(f"process group {group} survived SIGKILL")
        time.sleep(_POLL_INTERVAL)


def _reap_orphans() -> None:
    children = Path(f"/proc/self/task/{os.getpid()}/children")
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            try:
                adopted = [int(child) for child in children.read_text().split()]
            except FileNotFoundError:
                adopted = [child for child, parent, _ in _process_table() if parent == os.getpid()]
            for child in adopted:
                with suppress(ProcessLookupError):
                    os.kill(child, signal.SIGKILL)
            time.sleep(_POLL_INTERVAL)


@contextmanager
def reap_detached_children() -> Generator[None]:
    """Reap descendants that outlive the managed commands."""
    if sys.platform != "linux":
        yield
        return
    libc = ctypes.CDLL(None, use_errno=True)
    previous = ctypes.c_int()
    pr_set_child_subreaper = 36
    pr_get_child_subreaper = 37
    if libc.prctl(pr_get_child_subreaper, ctypes.byref(previous), 0, 0, 0) == -1:
        raise OSError(ctypes.get_errno(), "Cannot read child subreaper status")
    # Playwright and Chromium can leave the command's process group.
    if libc.prctl(pr_set_child_subreaper, 1, 0, 0, 0) == -1:
        raise OSError(ctypes.get_errno(), "Cannot become a child subreaper")
    try:
        yield
    finally:
        _reap_orphans()
        libc.prctl(pr_set_child_subreaper, previous.value, 0, 0, 0)


class Shutdown:
    """Record termination requests across startup, child waits, and cleanup."""

    def __init__(self) -> None:
        self._first_signal: tuple[int, float] | None = None
        self._escalate = False

    @property
    def signum(self) -> int | None:
        """Return the signal that requested shutdown."""
        return self._first_signal[0] if self._first_signal is not None else None

    def _record(self, signum: int, _frame: object) -> None:
        now = time.monotonic()
        if self._first_signal is None:
            self._first_signal = (signum, now)
            return
        first_signum, first_time = self._first_signal
        # A group signal can reach the guard directly and through uv.
        if signum != first_signum or now - first_time >= _DUPLICATE_SIGNAL_WINDOW:
            self._escalate = True

    def exit_status(self, returncode: int) -> int:
        """Use the original signal if cancelled and normalize signal exits."""
        if self.signum is not None:
            return 128 + self.signum
        return 128 - returncode if returncode < 0 else returncode

    @contextmanager
    def background(
        self, command: Sequence[str], *, env: Mapping[str, str], grace: float = 10
    ) -> Generator[None]:
        """Keep a background command running until the context ends."""
        with self._child(command, env=env, grace=grace):
            yield

    @contextmanager
    def _child(
        self,
        command: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        cwd: Path | None = None,
        pass_fds: Sequence[int] = (),
        grace: float,
    ) -> Generator[tuple[subprocess.Popen[bytes], set[int]]]:
        child = subprocess.Popen(
            command, env=env, cwd=cwd, pass_fds=pass_fds, start_new_session=True
        )
        groups = {child.pid}
        try:
            yield child, groups
        finally:
            self._wait(
                child, groups, grace, signal.SIGTERM, group_signals=_TERMINATION_SIGNALS, stop=True
            )
            for group in groups:
                _kill_group(group, signal.SIGKILL)
            if sys.platform != "linux":
                for group in groups:
                    _await_group_exit(group)

    def run(
        self,
        command: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        cwd: Path | None = None,
        pass_fds: Sequence[int] = (),
        grace: float = 10,
        interrupt: signal.Signals | None = None,
        group_signals: tuple[int, ...] = _TERMINATION_SIGNALS,
    ) -> int:
        """Run a command to completion, with bounded waits after cancellation."""
        if self.signum is not None:
            return self.exit_status(0)
        with self._child(command, env=env, cwd=cwd, pass_fds=pass_fds, grace=grace) as (
            child,
            groups,
        ):
            returncode = self._wait(
                child, groups, grace, interrupt, group_signals=group_signals, stop=False
            )
        return self.exit_status(returncode)

    def _wait(
        self,
        child: subprocess.Popen[bytes],
        groups: set[int],
        grace: float,
        interrupt: signal.Signals | None,
        *,
        group_signals: tuple[int, ...],
        stop: bool,
    ) -> int:
        deadline = None
        while child.poll() is None:
            if deadline is None and (stop or self.signum is not None):
                first = interrupt or self.signum or signal.SIGTERM
                if sys.platform != "linux":
                    groups.update(_descendant_groups(child.pid))
                if first in group_signals:
                    _kill_group(child.pid, first)
                else:
                    child.send_signal(first)
                deadline = time.monotonic() + grace
            if deadline is not None:
                now = time.monotonic()
                if self._escalate:
                    deadline = min(deadline, now + _ESCALATION_GRACE)
                if now >= deadline:
                    if sys.platform != "linux":
                        groups.update(_descendant_groups(child.pid))
                    for group in groups:
                        _kill_group(group, signal.SIGKILL)
                    break
            with suppress(subprocess.TimeoutExpired):
                return child.wait(timeout=_POLL_INTERVAL)
        return child.wait()


@contextmanager
def handle_shutdown() -> Generator[Shutdown]:
    """Keep SIGINT and SIGTERM handlers installed for the full run."""
    shutdown = Shutdown()
    previous = {sig: signal.signal(sig, shutdown._record) for sig in _TERMINATION_SIGNALS}
    try:
        yield shutdown
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
