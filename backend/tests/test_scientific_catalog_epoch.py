"""Transactional catalogue publication identity and final shared-lock fencing."""

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.services.scientific_catalog import (
    CatalogueEpochChanged,
    fence_catalog_epoch,
    read_catalog_epoch,
)
from tests.postgres_session_barrier import PostgresSessionBarrier, SessionStep

pytestmark = pytest.mark.integration


@pytest.fixture
def catalog_engine(guarded_database):
    engine = create_engine(guarded_database.database_url)
    yield engine
    engine.dispose()


@pytest.mark.parametrize("table", ["measurement_types", "units", "unit_aliases"])
def test_catalogue_sql_writes_advance_transactionally(catalog_engine, table):
    with Session(catalog_engine) as db:
        before = read_catalog_epoch(db)
        for offset, statement in enumerate(
            (f"UPDATE {table} SET id=id", f"DELETE FROM {table} WHERE false"), start=1
        ):
            db.execute(text(statement))
            assert read_catalog_epoch(db) == before + offset
        db.rollback()
        assert read_catalog_epoch(db) == before
        db.execute(text(f"UPDATE {table} SET id=id"))
        db.commit()
        assert read_catalog_epoch(db) == before + 1


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM scientific_catalog_epoch",
        "TRUNCATE scientific_catalog_epoch",
        "UPDATE scientific_catalog_epoch SET revision=revision",
        "UPDATE scientific_catalog_epoch SET revision=revision+2",
        "UPDATE scientific_catalog_epoch SET id=2",
        "INSERT INTO scientific_catalog_epoch VALUES (1,0) ON CONFLICT (id) DO UPDATE SET revision=0",
    ],
)
def test_catalogue_epoch_cannot_reset_or_disappear(catalog_engine, statement):
    with Session(catalog_engine) as db:
        before = read_catalog_epoch(db)
        with pytest.raises(IntegrityError) as caught:
            db.execute(text(statement))
        assert caught.value.orig.sqlstate == "23514"
        db.rollback()
        assert read_catalog_epoch(db) == before


def test_catalogue_fence_rejects_intervening_committed_change(catalog_engine):
    steps = [
        SessionStep("reader", "read"),
        SessionStep("writer", "commit"),
        SessionStep("reader", "conflict"),
    ]
    with PostgresSessionBarrier(
        catalog_engine, session_names=["reader", "writer"], steps=steps
    ) as barrier:
        before = barrier.step("reader", "read", read_catalog_epoch)

        def write(db):
            db.execute(text("UPDATE units SET id=id WHERE false"))
            db.commit()

        barrier.step("writer", "commit", write)

        def conflict(db):
            with pytest.raises(CatalogueEpochChanged):
                fence_catalog_epoch(db, before)
            db.rollback()

        barrier.step("reader", "conflict", conflict)


def test_catalogue_final_fence_blocks_publication_until_reader_commits(catalog_engine):
    steps = [
        SessionStep("reader", "fence"),
        SessionStep("writer", "blocked"),
        SessionStep("reader", "commit"),
        SessionStep("writer", "commit"),
    ]
    with PostgresSessionBarrier(
        catalog_engine,
        session_names=["reader", "writer"],
        steps=steps,
        timeout_seconds=0.15,
    ) as barrier:

        def fence(db):
            before = read_catalog_epoch(db)
            fence_catalog_epoch(db, before)
            return before

        before = barrier.step("reader", "fence", fence)

        def blocked(db):
            with pytest.raises(DBAPIError) as caught:
                db.execute(text("UPDATE units SET id=id WHERE false"))
            assert caught.value.orig.sqlstate in {"55P03", "57014"}
            db.rollback()

        barrier.step("writer", "blocked", blocked)
        barrier.step("reader", "commit", lambda db: db.commit())

        def write(db):
            db.execute(text("UPDATE units SET id=id WHERE false"))
            db.commit()
            assert read_catalog_epoch(db) == before + 1

        barrier.step("writer", "commit", write)


def test_alias_insert_and_truncate_also_advance_epoch(catalog_engine):
    with Session(catalog_engine) as db:
        before = read_catalog_epoch(db)
        db.execute(
            text("""
            INSERT INTO unit_aliases (alias,unit_id)
            SELECT 'epoch-test-alias',id FROM units ORDER BY id LIMIT 1
        """)
        )
        assert read_catalog_epoch(db) == before + 1
        db.execute(text("TRUNCATE unit_aliases"))
        assert read_catalog_epoch(db) == before + 2
        db.rollback()
        assert read_catalog_epoch(db) == before


def test_rate_relation_statement_writes_advance_same_epoch_without_unit_changes(catalog_engine):
    from app.services.scientific_catalog import scientific_catalog_fingerprint

    with Session(catalog_engine) as db:
        epoch, fingerprint = read_catalog_epoch(db), scientific_catalog_fingerprint(db)
        statements = [
            "INSERT INTO scientific_rate_units(output_unit_id) SELECT id FROM units WHERE false",
            "UPDATE scientific_rate_units SET numerator_unit_id=numerator_unit_id",
            "DELETE FROM scientific_rate_units WHERE false",
            "TRUNCATE scientific_rate_units",
        ]
        for index, statement in enumerate(statements, start=1):
            db.execute(text(statement))
            assert read_catalog_epoch(db) == epoch + index
            assert scientific_catalog_fingerprint(db) == fingerprint
        db.rollback()
        assert read_catalog_epoch(db) == epoch
