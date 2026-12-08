"""Exercise event-kind backfill against a populated pre-revision database."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration


def test_backfill_classifies_known_labels_and_preserves_every_source_label(guarded_database):
    previous = "system_identity_20261205_01"
    target = prepared_target(guarded_database, "event_kinds", previous)
    engine = create_engine(target.migration_database_url)
    source_mode = "\u00a0CONTINUOUſ\u00a0"
    expected = {
        "Harvest": "final_harvest",
        "induction": "induction",
        "production_start": "induction",
        " FEED_START ": "feed_start",
        "inoculation": "inoculation",
        "temperature_shift": "temperature_shift",
        "Other": "unassigned",
    }
    try:
        with engine.begin() as connection:
            run_id = connection.scalar(
                text("""
                INSERT INTO runs (workspace_id, name, metadata)
                SELECT id, 'Known mode', jsonb_build_object('operation_mode', CAST(:mode AS text))
                FROM workspaces ORDER BY slug LIMIT 1 RETURNING id
            """),
                {"mode": source_mode},
            )
            connection.execute(
                text("""
                    INSERT INTO runs (workspace_id, name, metadata)
                    SELECT id, 'Unknown mode', '{"operation_mode":"custom regime"}'
                    FROM workspaces ORDER BY slug LIMIT 1
                """)
            )
            connection.execute(
                text("INSERT INTO run_events (run_id, event_type) VALUES (:run_id, :label)"),
                [{"run_id": run_id, "label": label} for label in expected],
            )
        upgraded = _alembic(target, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            events = connection.execute(
                text("SELECT event_type, event_kind, kind_origin FROM run_events")
            ).all()
            assert {label: kind for label, kind, _ in events} == expected
            for label, _, origin in events:
                assert origin == {
                    "kind": "default_rule",
                    "rule_id": "event_kind_from_label",
                    "version": 1,
                    "source_label": label,
                }
            modes = connection.execute(
                text("SELECT operation_mode, operation_mode_origin FROM runs ORDER BY name")
            ).all()
            assert modes == [
                (
                    "continuous",
                    {"kind": "source", "source": "corpus_manifest", "source_label": source_mode},
                ),
                (None, None),
            ]
        downgraded = _alembic(target, "downgrade", previous)
        assert downgraded.returncode == 0, downgraded.stderr
        with engine.connect() as connection:
            assert (
                set(connection.scalars(text("SELECT event_type FROM run_events")))
                == expected.keys()
            )
            assert (
                connection.scalar(
                    text("SELECT metadata->>'operation_mode' FROM runs WHERE name = 'Known mode'")
                )
                == source_mode
            )
    finally:
        engine.dispose()


def test_production_start_downgrade_restores_catalog_order(guarded_database):
    previous = "volumetric_gas_rate_20261207"
    target = prepared_target(guarded_database, "production_start", previous)
    engine = create_engine(target.migration_database_url)
    catalog = text("SELECT code, position FROM event_kinds ORDER BY position")
    try:
        with engine.connect() as connection:
            original = connection.execute(catalog).all()

        upgraded = _alembic(target, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            with_production = connection.execute(catalog).all()

        downgraded = _alembic(target, "downgrade", previous)
        assert downgraded.returncode == 0, downgraded.stderr
        with engine.connect() as connection:
            restored = connection.execute(catalog).all()
        assert restored[:-1] == original
        assert restored[-1].code == "production_start"

        upgraded = _alembic(target, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            assert connection.execute(catalog).all() == with_production
    finally:
        engine.dispose()
