"""Reused catalogue evidence equals a fresh read and never outlives a catalogue write."""

import json
from contextlib import contextmanager
from typing import Any, cast

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session

from app.db.engines import create_utc_engine
from app.db.test_database import copy_test_database, drop_disposable_databases
from app.models.domain import MeasurementType, PilotCatalogueRegistration, Unit
from app.services import retained_catalogue
from app.services.catalogue_readiness import catalogue_snapshot, load_bounded_catalogue
from app.services.pilot_catalogue_plans import register_pilot_plan, registered_plan
from app.services.retained_catalogue import load_catalogue
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_catalog import read_catalog_epoch, scientific_catalog_fingerprint
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


@pytest.fixture
def registration_id(scalar_fixture):
    with Session(scalar_fixture.engine) as db:
        registration, _ = register_pilot_plan(
            db, plan=scalar_fixture.plan, operator="cache-test", activate=True
        )
        db.commit()
        return registration.id


@contextmanager
def _statements(engine):
    executed = []

    def record(_connection, _cursor, statement, *_):
        executed.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield executed
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _load(engine, plan):
    """Return the evidence as comparable bytes with the number of statements it took."""
    with _statements(engine) as executed, Session(engine, autoflush=False) as db:
        metrics, units, report, fingerprint, loaded, epoch = load_catalogue(db, plan)
    evidence = {
        "metrics": {str(key): _columns(row) for key, row in metrics.items()},
        "units": {
            str(key): [_columns(row), row.base_unit.symbol if row.base_unit else None]
            for key, row in units.items()
        },
        "report": report,
        "fingerprint": fingerprint,
        "plan": loaded.model_dump(mode="json"),
        "epoch": epoch,
    }
    return json.dumps(evidence, default=repr).encode(), len(executed)


def _columns(row):
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


def test_reused_evidence_is_byte_identical_to_a_fresh_read(
    scalar_fixture, registration_id, monkeypatch
):
    engine = scalar_fixture.engine
    fresh, read_statements = _load(engine, registration_id)
    reused, reuse_statements = _load(engine, registration_id)
    assert (reuse_statements, read_statements > 1) == (1, True)
    assert reused == fresh

    monkeypatch.setattr(retained_catalogue, "_snapshots", type(retained_catalogue._snapshots)())
    reread, reread_statements = _load(engine, registration_id)
    assert reread_statements == read_statements
    assert reread == fresh

    with Session(engine) as db:
        definitions = load_bounded_catalogue(db)
        source = {
            **catalogue_snapshot(*definitions),
            "plan_digest": json.loads(reused)["report"]["plan_digest"],
        }
        metrics, units, report, fingerprint, plan, epoch = load_catalogue(db, registration_id)
        assert report == source
        assert fingerprint == scientific_catalog_fingerprint(db)
        assert epoch == read_catalog_epoch(db)
        assert plan == scalar_fixture.plan
        assert [_columns(row) for row in metrics.values()] == [
            _columns(row) for row in definitions[0]
        ]
        assert {key: _columns(row) for key, row in units.items()} == {
            row.id: _columns(row) for row in definitions[1]
        }


def test_a_reader_cannot_change_the_evidence_another_reader_gets(scalar_fixture, registration_id):
    before, _ = _load(scalar_fixture.engine, registration_id)
    with Session(scalar_fixture.engine) as db:
        metrics, units, report, _, plan, _ = load_catalogue(db, registration_id)
        next(iter(metrics.values())).name = "Changed by a reader"
        next(iter(units.values())).symbol = "changed"
        cast(Any, report["definitions"])["measurement_types"][0]["alternative_names"].append("x")
        plan.metrics.clear()
        assert not db.dirty
    assert _load(scalar_fixture.engine, registration_id) == (before, 1)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE measurement_types SET description = 'edited' WHERE code = 'ph'",
        "UPDATE units SET name = 'edited' WHERE symbol = 'U/mL'",
        "INSERT INTO unit_aliases (alias, unit_id) SELECT 'cache', min(id::text)::uuid FROM units",
        "UPDATE species SET name = 'edited' WHERE code = (SELECT min(code) FROM species)",
        "DELETE FROM species_parts WHERE ctid = (SELECT min(ctid) FROM species_parts)",
        "DELETE FROM scientific_rate_units",
    ],
    ids=["metric", "unit", "alias", "species", "species-part", "rate-unit"],
)
def test_a_catalogue_write_is_seen_by_the_next_read(scalar_fixture, registration_id, statement):
    engine = scalar_fixture.engine
    before = json.loads(_load(engine, registration_id)[0])
    with engine.begin() as connection:
        connection.execute(text(statement))

    after, statements = _load(engine, registration_id)

    assert statements > 1
    assert json.loads(after)["epoch"] == before["epoch"] + 1
    with Session(engine) as db:
        current = catalogue_snapshot(*load_bounded_catalogue(db))
        assert json.loads(after)["fingerprint"] == scientific_catalog_fingerprint(db)
    assert json.loads(after)["report"]["catalogue_digest"] == current["catalogue_digest"]
    changed = "scientific_rate_units" not in statement
    assert (current["catalogue_digest"] != before["report"]["catalogue_digest"]) is changed


def test_an_edit_to_an_approved_metric_refuses_the_next_read(scalar_fixture, registration_id):
    engine = scalar_fixture.engine
    _load(engine, registration_id)
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE measurement_types SET description = 'edited' WHERE code = 'glucose'")
        )
    with pytest.raises(RetainedStorageError, match="retained_catalogue_unapproved"):
        _load(engine, registration_id)


def test_another_registered_plan_is_never_served_the_first_plans_evidence(
    scalar_fixture, registration_id
):
    engine = scalar_fixture.engine
    first = json.loads(_load(engine, registration_id)[0])
    with Session(engine) as db:
        plan = scalar_fixture.plan.model_copy(update={"reviewer": "Second reviewer"})
        second, _ = register_pilot_plan(db, plan=plan, operator="cache-test", activate=True)
        db.commit()
        second_id, digest = second.id, second.plan_digest
        assert registered_plan(second) == plan

    after = json.loads(_load(engine, second_id)[0])

    assert after["epoch"] == first["epoch"]
    assert after["plan"]["reviewer"] == "Second reviewer"
    assert after["report"]["plan_digest"] == digest != first["report"]["plan_digest"]


def test_a_pending_edit_in_the_callers_session_is_seen(scalar_fixture, registration_id):
    _load(scalar_fixture.engine, registration_id)
    with Session(scalar_fixture.engine) as db:
        metric = db.scalars(select(MeasurementType).where(MeasurementType.code == "ph")).one()
        metric.description = "pending edit"
        metrics, *_ = load_catalogue(db, registration_id)
        assert metrics[metric.id].description == "pending edit"


def test_a_rolled_back_edit_is_not_served_when_its_epoch_number_is_reused(
    scalar_fixture, registration_id
):
    engine = scalar_fixture.engine
    rename = text("UPDATE units SET name = :name WHERE symbol = 'U/mL'")
    with Session(engine) as db:
        db.execute(rename, {"name": "rolled back"})
        _, units, *_, abandoned = load_catalogue(db, registration_id)
        assert "rolled back" in {unit.name for unit in units.values()}
        db.rollback()
    with Session(engine) as db:
        db.execute(rename, {"name": "committed"})
        db.commit()

        _, units, *_, epoch = load_catalogue(db, registration_id)

        assert epoch == abandoned
        assert db.scalar(select(Unit.name).where(Unit.symbol == "U/mL")) == "committed"
        assert "committed" in {unit.name for unit in units.values()}


def test_restored_rows_are_read_again_under_the_same_epoch_number(
    scalar_fixture, registration_id, guarded_database
):
    engine = scalar_fixture.engine
    before = json.loads(_load(engine, registration_id)[0])
    owner = create_utc_engine(guarded_database.migration_database_url)
    with owner.begin() as connection:
        connection.execute(text("UPDATE units SET name = 'restored' WHERE symbol = 'U/mL'"))
        # A restore writes the epoch without the guard that only lets it advance.
        connection.execute(text("ALTER TABLE scientific_catalog_epoch DISABLE TRIGGER USER"))
        connection.execute(text("UPDATE scientific_catalog_epoch SET revision = revision - 1"))
        connection.execute(text("ALTER TABLE scientific_catalog_epoch ENABLE TRIGGER USER"))
    owner.dispose()

    after = json.loads(_load(engine, registration_id)[0])

    assert after["epoch"] == before["epoch"]
    assert "restored" in {unit["name"] for unit, _ in after["units"].values()}


def test_a_recreated_database_is_read_again(scalar_fixture, registration_id, guarded_database):
    engine = scalar_fixture.engine
    before, read_statements = _load(engine, registration_id)
    engine.dispose()
    copy = guarded_database.for_sibling_database(f"{guarded_database.target.database}_recreated")
    try:
        copy_test_database(target=copy, source=guarded_database)
        copy_test_database(target=guarded_database, source=copy)
    finally:
        drop_disposable_databases(guarded_database, [copy.target.database])

    assert _load(engine, registration_id) == (before, read_statements)


def _change_approval(db, registration_id):
    registration = db.get_one(PilotCatalogueRegistration, registration_id)
    registration.plan["metrics"][0]["absent_unit"] = "adopt_canonical"
    return registration


def _change_metric(db, _registration_id):
    metric = db.scalars(select(MeasurementType).where(MeasurementType.code == "glucose")).one()
    metric.alternative_names.append("never written")
    return metric


@pytest.mark.parametrize("change", [_change_approval, _change_metric])
def test_an_edit_inside_loaded_json_never_reaches_the_evidence(
    scalar_fixture, registration_id, monkeypatch, change
):
    """SQLAlchemy does not see a change inside a JSON value, so nothing would write it."""
    engine = scalar_fixture.engine
    stored, _ = _load(engine, registration_id)
    monkeypatch.setattr(retained_catalogue, "_snapshots", type(retained_catalogue._snapshots)())
    with Session(engine) as db:
        edited = change(db, registration_id)
        assert edited in db and not db.dirty
        _, _, report, _, plan, _ = load_catalogue(db, registration_id)
        assert plan == scalar_fixture.plan
        assert "never written" not in json.dumps(report, default=repr)
        db.rollback()

    assert _load(engine, registration_id)[0] == stored


def _register(db, scalar_fixture):
    plan = scalar_fixture.plan.model_copy(update={"reviewer": "Uncommitted reviewer"})
    return register_pilot_plan(db, plan=plan, operator="cache-test", activate=True)[0].id


@pytest.mark.parametrize("savepoint", [False, True])
def test_an_uncommitted_registration_is_served_only_to_its_own_transaction(
    scalar_fixture, registration_id, savepoint
):
    engine = scalar_fixture.engine
    with Session(engine) as writer:
        if savepoint:
            with writer.begin_nested():
                pending = _register(writer, scalar_fixture)
        else:
            pending = _register(writer, scalar_fixture)
        for _ in range(2):
            with _statements(engine) as executed:
                *_, plan, _ = load_catalogue(writer, pending)
            assert plan.reviewer == "Uncommitted reviewer"
            assert len(executed) > 1, "evidence was kept before its registration committed"

        with pytest.raises(NoResultFound):
            _load(engine, pending)

        writer.rollback()

    with pytest.raises(NoResultFound):
        _load(engine, pending)


def test_a_snapshot_older_than_the_registration_does_not_find_it(scalar_fixture, registration_id):
    engine = scalar_fixture.engine
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with Session(connection, autoflush=False) as earlier:
            load_catalogue(earlier, registration_id)
            with Session(engine) as db:
                registered = _register(db, scalar_fixture)
                db.commit()
            _, read_statements = _load(engine, registered)
            _, reuse_statements = _load(engine, registered)
            assert (reuse_statements, read_statements > 1) == (1, True)

            with pytest.raises(NoResultFound):
                load_catalogue(earlier, registered)
