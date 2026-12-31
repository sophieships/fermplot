"""Starting states: prepared databases a pytest worker keeps so later tests restore them.

A fixture declares the state it needs with ``starts_from``. Before any other fixture of a test
runs, ``start`` builds that state unless this process already has it, then gives the test, the
first one included, its own copy of the database. A snapshot belongs to the process that took it,
so parallel workers never share one.
"""

from __future__ import annotations

import os
import shutil
from collections import OrderedDict
from collections.abc import Callable, Collection, Iterator
from copy import deepcopy
from dataclasses import dataclass
from itertools import takewhile
from pathlib import Path
from time import perf_counter
from typing import Any

import pytest
from sqlalchemy import Engine, text

from app.db.test_database import (
    TestDatabaseConfig as DatabaseConfig,
)
from app.db.test_database import copy_test_database, drop_disposable_databases

# A copy takes about 20 MB, and rebuilding an Effects study can cost 15 response jobs.
KEPT_SNAPSHOTS = 40
_STARTED = pytest.StashKey["Snapshot"]()


@dataclass(frozen=True)
class Workbench:
    """What a build works with: the working database, a file root, and patches undone after it."""

    request: pytest.FixtureRequest
    engine: Engine
    root: Path
    patch: pytest.MonkeyPatch

    def client(self, principal):
        return self.request.getfixturevalue("api_client")(principal=principal, lifespan=False)


@dataclass(frozen=True)
class StartingState:
    """A database and file tree that tests start from.

    ``build`` continues from ``parent``, given what the parent's build returned, and returns the
    plain data a fixture needs to find the rows and files again. ``key`` names that one step, so
    only states whose whole ``path`` of keys agrees are the same. ``kept=False`` stores the state
    only for tests that start from it, not on the way to a state that extends it.
    """

    key: tuple[Any, ...]
    build: Callable[[Workbench, Any], Any]
    parent: StartingState | None = None
    kept: bool = True

    def lineage(self) -> Iterator[StartingState]:
        """Yield this state, then each state it extends."""
        state: StartingState | None = self
        while state is not None:
            yield state
            state = state.parent

    @property
    def path(self) -> tuple[tuple[Any, ...], ...]:
        """The key of this state, then of each state it extends."""
        return tuple(state.key for state in self.lineage())


@dataclass(frozen=True)
class Snapshot:
    """The stored copy of a state."""

    state: StartingState
    database: DatabaseConfig
    files: Path
    _built: Any

    @property
    def built(self) -> Any:
        """A private copy of what the build returned."""
        return deepcopy(self._built)

    def copy_files(self, root: Path) -> None:
        shutil.copytree(self.files, root, dirs_exist_ok=True)


_snapshots: OrderedDict[tuple[Any, ...], Snapshot] = OrderedDict()
_taken = 0


def starts_from(choose: Callable[[pytest.FixtureRequest], StartingState | None]):
    """Declare, below ``@pytest.fixture``, the state a fixture starts from.

    ``choose`` returns None for a test whose parameters the fixture must build from scratch.
    """

    def declare(fixture):
        fixture.starting_state = choose
        return fixture

    return declare


def parameters(request) -> dict[str, Any]:
    """Return the fixture parameters of the test."""
    return request.node.callspec.params if hasattr(request.node, "callspec") else {}


def start(request) -> None:
    """Reset the working database to the state the test's fixtures declare, or to the template."""
    state = _declared(request)
    snapshot = prepared(request, state) if state else None
    began = perf_counter()
    request.getfixturevalue("reset_guarded_database")(snapshot.database if snapshot else None)
    if snapshot:
        request.node.stash[_STARTED] = snapshot
        _record(request, snapshot.state, "restored", perf_counter() - began)


def restored(request, state: StartingState) -> Snapshot | None:
    """Return the snapshot the test started from if it holds ``state``, else None to build it."""
    snapshot = request.node.stash.get(_STARTED, None)
    if snapshot and state.path in (held.path for held in snapshot.state.lineage()):
        return snapshot
    _record(request, state, "built in test")
    return None


def _record(request, state, event, seconds=0.0, size=0) -> None:
    """Attach the event to the test's report for JUnit and ``tests.starting_state_report``."""
    worker = os.getenv("PYTEST_XDIST_WORKER", "master")
    name = " ".join(map(str, state.key))
    request.node.user_properties.append(("starting_state", [name, event, worker, seconds, size]))


def _declared(request) -> StartingState | None:
    if request.node.get_closest_marker("cold_start"):
        return None
    # Only the definitions pytest resolved tell a fixture from another of the same name.
    definitions = request.node._fixtureinfo.name2fixturedefs
    declared = (
        getattr(definitions[name][-1].func, "starting_state", None)
        for name in request.fixturenames
        if name in definitions
    )
    return only_state([state for choose in declared if choose and (state := choose(request))])


def only_state(states: Collection[StartingState]) -> StartingState | None:
    """Return the state that extends all the others, refusing states that hold different data."""
    paths = {state.path for state in states}
    for state in states:
        if paths <= {held.path for held in state.lineage()}:
            return state
    if states:
        raise pytest.UsageError(
            f"a test cannot start from more than one of {sorted(map(str, paths))}"
        )
    return None


def prepared(request, state: StartingState) -> Snapshot:
    """Return the snapshot of ``state``, building it and the states it extends that are missing."""
    if state.path not in _snapshots:
        _build(request, state)
    _snapshots.move_to_end(state.path)
    return _snapshots[state.path]


def _build(request, state: StartingState) -> None:
    from app.db.database import engine as app_engine
    from app.db.engines import create_utc_engine

    missing = list(takewhile(lambda step: step.path not in _snapshots, state.lineage()))
    extended = missing[-1].parent
    base = prepared(request, extended) if extended else None
    app = request.getfixturevalue("production_app")
    working = request.getfixturevalue("guarded_database")
    make_directory = request.getfixturevalue("tmp_path_factory").mktemp
    request.getfixturevalue("reset_guarded_database")(base.database if base else None)
    root = make_directory("starting-state")
    if base:
        base.copy_files(root)
    built = base.built if base else None
    engine = create_utc_engine(working.database_url)
    try:
        with pytest.MonkeyPatch.context() as patch:
            # A client a build opens as its own actor must not stay signed in for the test.
            patch.setattr(app, "dependency_overrides", dict(app.dependency_overrides))
            for step in reversed(missing):
                began = perf_counter()
                built = step.build(Workbench(request, engine, root, patch), built)
                if step.kept or step is state:
                    with engine.connect() as connection:
                        size = connection.scalar(
                            text("SELECT pg_database_size(current_database())")
                        )
                    # PostgreSQL copies only a database with no other connection.
                    engine.dispose()
                    app_engine.dispose()
                    _take(step, working, root, make_directory("snapshot"), built)
                    _record(request, step, "built", perf_counter() - began, size)
    finally:
        engine.dispose()
        shutil.rmtree(root)


def _take(state, working, root, files, built) -> None:
    """Store a copy of the working database, dropping the snapshot used longest ago if one too many."""
    global _taken  # noqa: PLW0603 - numbers the copies of this process

    _taken += 1
    database = working.for_sibling_database(f"{working.target.database}_snapshot{_taken}")
    snapshot = Snapshot(state, database, files, deepcopy(built))
    shutil.copytree(root, files, dirs_exist_ok=True)
    # Last, because only a registered snapshot has its database dropped.
    copy_test_database(target=database, source=working)
    _snapshots[state.path] = snapshot
    if len(_snapshots) > KEPT_SNAPSHOTS:
        _drop(next(iter(_snapshots)))


def drop_all() -> None:
    """Drop every snapshot this process took."""
    for path in list(_snapshots):
        _drop(path)


def _drop(path) -> None:
    snapshot = _snapshots.pop(path)
    drop_disposable_databases(snapshot.database, [snapshot.database.target.database])
    shutil.rmtree(snapshot.files)
