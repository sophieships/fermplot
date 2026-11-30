"""Revision interp_options_20261015_01 folds parser options into a source's identity."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text

from app.core.source_interpretation import SourceInterpretation
from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "value_condition_20261015_01"
OPTIONS_REVISION = "interp_options_20261015_01"

CHECKSUM = "c" * 64
CSV_PROFILE = SourceInterpretation(kind="timeseries", timezone="Europe/Berlin")
OPTIONS = '{"channels":["DO","pH"],"interval_s":30}'
OTHER_OPTIONS = '{"channels":["DO"],"interval_s":30}'
STATION_PROFILE = SourceInterpretation(
    kind="timeseries",
    timezone=None,
    timestamp_policy="strict_iso8601_v1",
    parser_version="ambr250_station_v1",
    options=OPTIONS,
)

_CATALOGUE = {
    "columns": """
        SELECT attname, format_type(atttypid, atttypmod), attnotnull, attgenerated::text,
               attacl::text, col_description(attrelid, attnum)
        FROM pg_attribute
        WHERE attrelid = 'public.data_sources'::regclass AND attnum > 0 AND NOT attisdropped
    """,
    "indexes": """
        SELECT c.relname, pg_get_indexdef(i.indexrelid), i.indisvalid, i.indisunique
        FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
        WHERE i.indrelid = 'public.data_sources'::regclass
    """,
    "constraints": """
        SELECT conname, conrelid::regclass::text, pg_get_constraintdef(oid), convalidated
        FROM pg_constraint
        WHERE conrelid = 'public.data_sources'::regclass
           OR confrelid = 'public.data_sources'::regclass
    """,
    "triggers": """
        SELECT tgname, pg_get_triggerdef(oid), tgenabled::text
        FROM pg_trigger
        WHERE tgrelid = 'public.data_sources'::regclass AND NOT tgisinternal
    """,
    "dependencies": """
        SELECT pg_describe_object(classid, objid, objsubid),
               pg_describe_object(refclassid, refobjid, refobjsubid), deptype::text
        FROM pg_depend
        WHERE (refclassid = 'pg_class'::regclass AND refobjid = 'public.data_sources'::regclass)
           OR (classid = 'pg_class'::regclass AND objid = 'public.data_sources'::regclass)
    """,
    "routines": """
        SELECT proname FROM pg_proc WHERE prosrc LIKE '%interpretation_fingerprint%'
    """,
}

_INSERT_SOURCE = text(
    """
    INSERT INTO data_sources
        (workspace_id, run_id, source_type, source_kind, interpretation_timezone,
         timestamp_policy, parser_version, interpretation_options, source_name, checksum)
    VALUES
        (:workspace_id, :run_id, 'csv_upload', :kind, :timezone,
         :policy, :parser, :options, :name, :checksum)
    RETURNING id
    """
)


def _catalogue(engine) -> dict[str, set[tuple]]:
    with engine.connect() as connection:
        return {
            name: {tuple(row) for row in connection.execute(text(query))}
            for name, query in _CATALOGUE.items()
        }


def _revision(engine) -> str:
    with engine.connect() as connection:
        return connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def _fingerprint(engine, source_id) -> str:
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT interpretation_fingerprint FROM data_sources WHERE id = :id"),
            {"id": source_id},
        ).scalar_one()


def _insert(connection, ids, profile: SourceInterpretation, name: str):
    return connection.execute(
        _INSERT_SOURCE,
        {
            **ids,
            "kind": profile.kind,
            "timezone": profile.timezone,
            "policy": profile.timestamp_policy,
            "parser": profile.parser_version,
            "options": profile.options,
            "name": name,
            "checksum": CHECKSUM,
        },
    ).scalar_one()


def _insert_csv_source(engine):
    with engine.begin() as connection:
        workspace_id = connection.execute(
            text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
        ).scalar_one()
        run_id = connection.execute(
            text(
                "INSERT INTO runs (workspace_id, name) "
                "VALUES (:workspace_id, 'Interpretation options run') RETURNING id"
            ),
            {"workspace_id": workspace_id},
        ).scalar_one()
        ids = {"workspace_id": workspace_id, "run_id": run_id}
        source_id = connection.execute(
            text(
                """
                INSERT INTO data_sources
                    (workspace_id, run_id, source_type, source_kind, interpretation_timezone,
                     timestamp_policy, parser_version, source_name, checksum)
                VALUES
                    (:workspace_id, :run_id, 'csv_upload', 'timeseries', :timezone,
                     :policy, :parser, 'existing.csv', :checksum)
                RETURNING id
                """
            ),
            {
                **ids,
                "timezone": CSV_PROFILE.timezone,
                "policy": CSV_PROFILE.timestamp_policy,
                "parser": CSV_PROFILE.parser_version,
                "checksum": CHECKSUM,
            },
        ).scalar_one()
    return ids, source_id


def _assert_upgrade_only_adds_the_options_column(before, after):
    for name in _CATALOGUE:
        assert before[name] <= after[name], name
    added = {name: after[name] - before[name] for name in _CATALOGUE}
    assert {row[0] for row in added["columns"]} == {"interpretation_options"}
    assert {row[0] for row in added["constraints"]} == {"chk_data_sources_interpretation_options"}
    assert added["indexes"] == added["triggers"] == added["routines"] == set()
    assert added["dependencies"]
    assert all(
        "interpretation_options" in f"{dependent} {referenced}"
        for dependent, referenced, _ in added["dependencies"]
    )


def test_options_join_the_fingerprint_without_changing_existing_rows(guarded_database):
    target = prepared_target(guarded_database, "interpretation_options", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        ids, csv_id = _insert_csv_source(engine)
        stored = _fingerprint(engine, csv_id)
        assert stored == CSV_PROFILE.fingerprint
        before = _catalogue(engine)

        upgrade = _alembic(target, "upgrade", OPTIONS_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _fingerprint(engine, csv_id) == stored
        _assert_upgrade_only_adds_the_options_column(before, _catalogue(engine))

        with engine.begin() as connection:
            station_id = _insert(connection, ids, STATION_PROFILE, "station.zip")
            _insert(
                connection,
                ids,
                SourceInterpretation(
                    kind="timeseries",
                    timezone=None,
                    parser_version=STATION_PROFILE.parser_version,
                    options=OTHER_OPTIONS,
                ),
                "station-subset.zip",
            )
        assert _fingerprint(engine, station_id) == STATION_PROFILE.fingerprint
        assert (
            STATION_PROFILE.fingerprint
            != SourceInterpretation(
                kind="timeseries", timezone=None, parser_version=STATION_PROFILE.parser_version
            ).fingerprint
        )

        duplicate = (
            "INSERT INTO data_sources (workspace_id, run_id, source_type, parser_version, "
            "interpretation_options, checksum) VALUES (:workspace_id, :run_id, 'csv_upload', "
            ":parser, :options, :checksum)"
        )
        assert _refused(
            engine,
            duplicate,
            {
                **ids,
                "parser": STATION_PROFILE.parser_version,
                "options": OPTIONS,
                "checksum": CHECKSUM,
            },
        ) == ("23505", "ix_data_sources_run_checksum_interpretation")
        assert _refused(
            engine,
            duplicate,
            {
                **ids,
                "parser": STATION_PROFILE.parser_version,
                "options": '["DO"]',
                "checksum": None,
            },
        ) == ("23514", "chk_data_sources_interpretation_options")

        immutable = ("23514", "data_source_interpretation_immutable")
        assert (
            _refused(
                engine,
                "UPDATE data_sources SET interpretation_options = :options WHERE id = :id",
                {"options": OTHER_OPTIONS, "id": station_id},
            )
            == immutable
        )
        assert (
            _refused(
                engine,
                "UPDATE data_sources SET interpretation_options = :options WHERE id = :id",
                {"options": OPTIONS, "id": csv_id},
            )
            == immutable
        )

        refused = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert refused.returncode != 0
        assert "2 data sources are identified by interpretation options" in refused.stderr
        assert _revision(engine) == OPTIONS_REVISION

        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM data_sources WHERE interpretation_options IS NOT NULL")
            )
        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        assert _revision(engine) == PREVIOUS_REVISION
        assert _fingerprint(engine, csv_id) == stored
        assert _catalogue(engine) == before
    finally:
        engine.dispose()
