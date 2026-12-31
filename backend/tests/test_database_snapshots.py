"""Every test starts from its own copy of exactly one starting state."""

from collections import OrderedDict
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.domain import Unit
from tests import database_snapshots
from tests.database_snapshots import StartingState, only_state, prepared


def _adds(symbol, *, fails=False):
    def build(bench, built):
        with Session(bench.engine) as db:
            db.add(Unit(id=uuid4(), symbol=symbol, name=symbol, unit_type="concentration"))
            db.commit()
        (bench.root / symbol).write_text("as built")
        if fails:
            raise RuntimeError("build failed")
        return [*(built or []), symbol]

    return build


FIRST = StartingState(("first",), _adds("first"))
SECOND = StartingState(("second",), _adds("second"), parent=FIRST)
OTHER = StartingState(("other",), _adds("other"), parent=FIRST)


def test_a_test_starts_from_the_state_that_extends_the_others():
    assert only_state([]) is None
    assert only_state([FIRST, SECOND]) is only_state([SECOND, FIRST]) is SECOND


def test_a_test_cannot_start_from_two_states_that_hold_different_data():
    with pytest.raises(pytest.UsageError, match="other.*second"):
        only_state([FIRST, SECOND, OTHER])


@pytest.fixture
def contents(guarded_database, reset_guarded_database, monkeypatch, tmp_path_factory):
    """Return a function that starts from a snapshot and reads its units, files and built value."""
    monkeypatch.setattr(database_snapshots, "_snapshots", OrderedDict())
    engine = create_engine(guarded_database.database_url)

    def read(snapshot, change=None):
        reset_guarded_database(snapshot.database)
        root = tmp_path_factory.mktemp("restored")
        snapshot.copy_files(root)
        with Session(engine) as db:
            symbols = select(Unit.symbol).where(Unit.symbol.in_(["first", "second", "other"]))
            rows = sorted(db.scalars(symbols))
            files = {path.name: path.read_text() for path in root.iterdir()}
            if change:
                change(db, root, snapshot.built)
        engine.dispose()
        return rows, files, snapshot.built

    yield read
    engine.dispose()
    database_snapshots.drop_all()


@pytest.mark.integration
def test_a_restored_state_drops_what_the_last_test_changed(request, contents):
    def change(db, root, built):
        db.query(Unit).filter(Unit.symbol == "first").delete()
        db.add(Unit(id=uuid4(), symbol="other", name="other", unit_type="concentration"))
        db.commit()
        (root / "first").write_text("changed")
        (root / "second").unlink()
        built.append("changed")

    as_built = (
        ["first", "second"],
        {"first": "as built", "second": "as built"},
        ["first", "second"],
    )
    assert contents(prepared(request, SECOND), change) == as_built
    assert contents(prepared(request, SECOND)) == as_built
    assert contents(prepared(request, FIRST)) == (["first"], {"first": "as built"}, ["first"])


@pytest.mark.integration
def test_a_failed_build_leaves_nothing_for_the_next_one(request, contents):
    failing = StartingState(OTHER.key, _adds("second", fails=True), parent=FIRST)
    with pytest.raises(RuntimeError, match="build failed"):
        prepared(request, failing)
    rows, files, built = contents(prepared(request, OTHER))
    assert rows == sorted(files) == built == ["first", "other"]


@pytest.mark.integration
def test_the_snapshot_used_longest_ago_is_dropped_and_built_again(request, contents, monkeypatch):
    monkeypatch.setattr(database_snapshots, "KEPT_SNAPSHOTS", 2)
    second = prepared(request, SECOND)
    prepared(request, FIRST)
    prepared(request, OTHER)
    assert not second.files.exists()
    assert contents(prepared(request, SECOND))[0] == ["first", "second"]
