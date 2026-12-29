"""Exercise cancellation through the journey runner and the test-database CLI."""

import os
import pty
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

import pytest

from app.db.test_database import (
    TestDatabaseSafetyError as DatabaseSafetyError,
)
from app.db.test_database import (
    create_test_database,
    derive_worker_database_configs,
    drop_disposable_databases,
    list_disposable_databases,
    own_test_database,
)
from app.db.test_processes import Shutdown

BACKEND_ROOT = Path(__file__).resolve().parents[1]
GUARD = [sys.executable, "-m", "app.db.test_database", "run", "--reset", "--"]
UV_RUN = ["uv", "run", "--no-sync", "python"]
CONTROLLING_TTY = """
import fcntl, os, sys, termios
fcntl.ioctl(0, termios.TIOCSCTTY, 0)
os.execvp(sys.argv[1], sys.argv[1:])
"""
FAKE_JOURNEY = """
import os, sys
from tests import browser_journey
browser_journey._bootstrap = lambda password: None
sys.executable = os.environ['FAKE_WORKER']
from pathlib import Path
Path(os.environ['PROCESS_MARKERS'], 'journey.pid').write_text(str(os.getpid()))
sys.exit(browser_journey.run())
"""

CHILD_SETUP = """
import os, signal, subprocess, sys, time
from pathlib import Path
scratch = Path(os.environ['PROCESS_MARKERS'])
def mark(name, text=''):
    path = scratch / name
    pending = path.with_suffix(path.suffix + '.pending')
    pending.write_text(str(text))
    pending.replace(path)
def wait_for(name):
    while not (scratch / name).exists():
        time.sleep(0.02)
"""
OPEN_CONNECTION = """
import psycopg
from sqlalchemy.engine import make_url
connection = psycopg.connect(make_url(os.environ['DATABASE_URL']).set(drivername='postgresql')
                             .render_as_string(hide_password=False))
"""
STOP_WORKER = """
def stop(*_):
    mark('stopping')
    wait_for('release')
    sys.exit(0)
signal.signal(signal.SIGINT, signal.SIG_IGN)
signal.signal(signal.SIGTERM, stop)
mark('worker.pid', os.getpid())
time.sleep(60)
"""
STOP_SERVER = """
wait_for('worker.pid')
server = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)
def stop(*_):
    if 'STUCK_PLAYWRIGHT' in os.environ:
        mark('playwright-interrupted')
        return
    server.terminate()
    server.wait()
    mark('playwright-interrupted')
    sys.exit(0)
signal.signal(signal.SIGINT, stop)
mark('server.pid', server.pid)
time.sleep(60)
"""
UNREAPED_SERVER = """
server = subprocess.Popen([sys.executable, '-c', ''], start_new_session=True)
os.waitid(os.P_PID, server.pid, os.WEXITED | os.WNOWAIT)
signal.signal(signal.SIGINT, lambda *_: mark('playwright-interrupted'))
mark('server.pid', server.pid)
time.sleep(60)
"""
SLOW_STOP = """
def stop(signum, _frame):
    signal.signal(signum, signal.SIG_IGN)
    time.sleep(1.5)
    mark('probe-stopped', signum)
    sys.exit(0)
signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)
mark('probe.pid', os.getpid())
time.sleep(60)
"""


def _await_marker(path):
    deadline = time.monotonic() + 10
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert path.exists(), f"process did not reach {path.name}"
    return path.read_text()


def _await_exit(pid):
    """Wait until init has also reaped a killed orphan, which answers signal 0 until then."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.02)
    pytest.fail(f"process {pid} is still present")


class _Environment(dict):
    """A child-process environment that pytest prints without its values."""

    def __repr__(self) -> str:
        return f"<environment of {len(self)} variables>"


@pytest.fixture
def process_tree(tmp_path):
    running = []
    environment = _Environment(os.environ, PROCESS_MARKERS=str(tmp_path))
    environment.pop("FERMPLOT_TEST_DATABASE_OWNER", None)
    environment["PATH"] = f"{tmp_path}{os.pathsep}{environment.get('PATH', '')}"

    def executable(name, script):
        path = tmp_path / name
        path.write_text(f"#!{sys.executable}\n{CHILD_SETUP}\n{script}")
        path.chmod(0o755)
        return str(path)

    def start(command, env=environment, *, tty: int | None = None):
        process = subprocess.Popen(
            command,
            cwd=BACKEND_ROOT,
            env=env,
            stdin=tty,
            stdout=tty,
            stderr=tty,
            start_new_session=True,
        )
        running.append(process)
        return process

    try:
        yield executable, start, environment
    finally:
        (tmp_path / "release").touch()
        for marker in tmp_path.glob("*.pid"):
            with suppress(ProcessLookupError):
                os.kill(int(marker.read_text()), signal.SIGKILL)
        for process in running:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=3)


@pytest.fixture
def journey_database(guarded_database):
    config = guarded_database.for_sibling_database(f"fermplot_test_cancel_{uuid4().hex[:12]}")
    try:
        yield config
    finally:
        base = config.target.database
        names = [name for name, _ in list_disposable_databases(config) if name.startswith(base)]
        drop_disposable_databases(config, names)


@pytest.mark.integration
def test_terminal_ctrl_c_reaches_the_uv_child(process_tree, journey_database, tmp_path):
    _, start, env = process_tree
    master, slave = pty.openpty()
    try:
        process = start(
            [
                sys.executable,
                "-c",
                CONTROLLING_TTY,
                *UV_RUN,
                *GUARD[1:],
                *UV_RUN,
                "-c",
                CHILD_SETUP + OPEN_CONNECTION + SLOW_STOP,
            ],
            journey_database.child_environment(env),
            tty=slave,
        )
        _await_marker(tmp_path / "probe.pid")
        os.write(master, b"\x03")
        assert process.wait(timeout=5) == 130
        stopped = tmp_path / "probe-stopped"
        assert stopped.exists(), "probe did not finish shutdown"
        assert int(stopped.read_text()) == signal.SIGINT
    finally:
        os.close(master)
        os.close(slave)


@pytest.mark.integration
def test_one_group_sigterm_gives_the_uv_child_time_to_stop(
    process_tree, journey_database, tmp_path
):
    _, start, env = process_tree
    process = start(
        [*UV_RUN, *GUARD[1:], *UV_RUN, "-c", CHILD_SETUP + OPEN_CONNECTION + SLOW_STOP],
        journey_database.child_environment(env),
    )
    _await_marker(tmp_path / "probe.pid")
    os.killpg(process.pid, signal.SIGTERM)
    assert process.wait(timeout=5) == 143
    stopped = tmp_path / "probe-stopped"
    assert stopped.exists(), "probe did not finish shutdown"
    assert int(stopped.read_text()) == signal.SIGTERM


@pytest.mark.integration
@pytest.mark.parametrize("second_signal", [False, True])
def test_journey_keeps_the_lease_while_the_worker_stops(
    process_tree, journey_database, tmp_path, second_signal
):
    executable, start, env = process_tree
    executable("make", "sys.exit(0)")
    executable("node", STOP_SERVER)
    env["FAKE_WORKER"] = executable("worker", OPEN_CONNECTION + STOP_WORKER)
    guard = start(
        [*GUARD, sys.executable, "-c", FAKE_JOURNEY], journey_database.child_environment(env)
    )
    server = int(_await_marker(tmp_path / "server.pid"))
    worker = int(_await_marker(tmp_path / "worker.pid"))
    journey = int(_await_marker(tmp_path / "journey.pid"))
    os.killpg(journey, signal.SIGINT)
    _await_marker(tmp_path / "playwright-interrupted")
    _await_marker(tmp_path / "stopping")
    with pytest.raises(DatabaseSafetyError, match="already has an active run"):
        with own_test_database(journey_database):
            pytest.fail("the guarded database was available during worker shutdown")
    os.kill(worker, 0)
    if second_signal:
        os.kill(journey, signal.SIGTERM)
    else:
        (tmp_path / "release").touch()
    assert guard.wait(timeout=5) == 130
    for pid in (journey, worker, server):
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    with own_test_database(journey_database):
        assert guard.returncode == 130


@pytest.mark.integration
def test_guard_cancellation_reaches_the_migration_group(process_tree, journey_database, tmp_path):
    executable, start, env = process_tree
    migration = executable("alembic", OPEN_CONNECTION + STOP_WORKER)
    executable(
        "make",
        f"""
signal.signal(signal.SIGTERM, signal.SIG_IGN)
mark('make.pid', os.getpid())
child = subprocess.Popen([{migration!r}])
sys.exit(child.wait())
""",
    )
    guard = start(
        [*GUARD, "uv", "run", "--no-sync", "python", "-m", "tests.browser_journey", "run"],
        journey_database.child_environment(env),
    )
    migration_pid = int(_await_marker(tmp_path / "worker.pid"))
    make_pid = int(_await_marker(tmp_path / "make.pid"))
    guard.terminate()
    _await_marker(tmp_path / "stopping")
    with pytest.raises(DatabaseSafetyError, match="already has an active run"):
        with own_test_database(journey_database):
            pytest.fail("the guarded database was available during migration shutdown")
    (tmp_path / "release").touch()
    assert guard.wait(timeout=5) == 143
    for pid in (migration_pid, make_pid):
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


@pytest.mark.integration
@pytest.mark.parametrize("cancel", [False, True])
def test_failed_run_prunes_only_its_new_siblings(process_tree, journey_database, tmp_path, cancel):
    _, start, env = process_tree
    config = journey_database
    worker, template = derive_worker_database_configs(config, "gw0")
    _, old_template = derive_worker_database_configs(config, "gw1")
    other = config.for_sibling_database(f"{config.target.database}_other_gw0")
    for sibling in (template, old_template, other):
        create_test_database(sibling)
    child = f"""
from app.db.test_database import create_test_database, derive_worker_database_configs
from app.db.test_database import reset_test_database, validate_test_database_environment
config = validate_test_database_environment()
worker, template = derive_worker_database_configs(config, 'gw0')
create_test_database(worker)
reset_test_database(template)
mark('ready')
{"time.sleep(60)" if cancel else "sys.exit(7)"}
"""
    guard = start(
        [*GUARD, sys.executable, "-c", CHILD_SETUP + child], config.child_environment(env)
    )
    _await_marker(tmp_path / "ready")
    if cancel:
        guard.terminate()
    assert guard.wait(timeout=5) == (143 if cancel else 7)
    with own_test_database(config):
        remaining = {name for name, _ in list_disposable_databases(config)}
        assert {item.target.database for item in (config, old_template, other)} <= remaining
        assert remaining.isdisjoint({worker.target.database, template.target.database})


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_journey_normalizes_a_playwright_signal_exit(process_tree, tmp_path, signum):
    executable, start, env = process_tree
    executable("make", "sys.exit(0)")
    executable(
        "node",
        f"wait_for('worker.pid'); signal.signal({int(signum)}, signal.SIG_DFL); "
        f"os.kill(os.getpid(), {int(signum)})",
    )
    env.update(
        TEST_DATABASE_URL="postgresql://test@localhost/test",
        TEST_MIGRATION_DATABASE_URL="postgresql://test@localhost/test",
        FAKE_WORKER=executable("worker", STOP_WORKER),
    )
    process = start([sys.executable, "-c", FAKE_JOURNEY])
    _await_marker(tmp_path / "stopping")
    (tmp_path / "release").touch()
    assert process.wait(timeout=5) == 128 + signum


@pytest.mark.parametrize("second_signal", [signal.SIGINT, signal.SIGTERM])
def test_second_signal_stops_an_unresponsive_playwright_tree(process_tree, tmp_path, second_signal):
    executable, start, env = process_tree
    executable("make", "sys.exit(0)")
    executable("node", STOP_SERVER)
    env.update(
        TEST_DATABASE_URL="postgresql://test@localhost/test",
        TEST_MIGRATION_DATABASE_URL="postgresql://test@localhost/test",
        FAKE_WORKER=executable("worker", STOP_WORKER),
        STUCK_PLAYWRIGHT="1",
    )
    process = start([sys.executable, "-c", FAKE_JOURNEY])
    server = int(_await_marker(tmp_path / "server.pid"))
    worker = int(_await_marker(tmp_path / "worker.pid"))
    process.terminate()
    _await_marker(tmp_path / "playwright-interrupted")
    if second_signal == signal.SIGTERM:
        time.sleep(0.5)
    process.send_signal(second_signal)
    assert process.wait(timeout=15) == 143
    for pid in (server, worker):
        _await_exit(pid)


def test_second_signal_stops_a_playwright_tree_that_holds_an_unreaped_server(
    process_tree, tmp_path
):
    executable, start, env = process_tree
    executable("make", "sys.exit(0)")
    executable("node", UNREAPED_SERVER)
    env.update(
        TEST_DATABASE_URL="postgresql://test@localhost/test",
        TEST_MIGRATION_DATABASE_URL="postgresql://test@localhost/test",
        FAKE_WORKER=executable("worker", STOP_WORKER),
    )
    process = start([sys.executable, "-c", FAKE_JOURNEY])
    server = int(_await_marker(tmp_path / "server.pid"))
    worker = int(_await_marker(tmp_path / "worker.pid"))
    process.terminate()
    _await_marker(tmp_path / "playwright-interrupted")
    process.send_signal(signal.SIGINT)
    assert process.wait(timeout=15) == 143
    for pid in (server, worker):
        _await_exit(pid)


def test_a_refused_signal_to_a_live_group_ends_the_run(monkeypatch, tmp_path):
    marker = tmp_path / "survivor.pid"
    leader = (
        "import subprocess, sys; from pathlib import Path; "
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"Path({str(marker)!r}).write_text(str(child.pid))"
    )

    def refuse(_group, _signum):
        raise PermissionError

    monkeypatch.setattr(os, "killpg", refuse)
    try:
        with pytest.raises(PermissionError):
            Shutdown().run([sys.executable, "-c", leader])
        os.kill(int(marker.read_text()), 0)
    finally:
        os.kill(int(marker.read_text()), signal.SIGKILL)
