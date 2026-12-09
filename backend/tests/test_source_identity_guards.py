"""Database enforcement of source kind and interpretation identity."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.source_interpretation import SourceInterpretation
from tests.migration_fixtures import _refused, postgres_error
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration


def test_source_kind_defaults_to_timeseries_and_is_immutable(migrated_engine):
    engine = migrated_engine
    with engine.begin() as connection:
        workspace_id = connection.execute(
            text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
        ).scalar_one()
        run_id = connection.execute(
            text(
                """
                INSERT INTO runs (workspace_id, name)
                VALUES (:workspace_id, 'Source kind run')
                RETURNING id
                """
            ),
            {"workspace_id": workspace_id},
        ).scalar_one()
        source = connection.scalar(
            text("""
                INSERT INTO data_sources (workspace_id, run_id, source_type, source_name)
                VALUES (:workspace, :run, 'csv_upload', 'Defaulted source') RETURNING id
            """),
            {"workspace": workspace_id, "run": run_id},
        )
        assert (
            connection.scalar(
                text("SELECT source_kind FROM data_sources WHERE id = :id"), {"id": source}
            )
            == "timeseries"
        )

    with pytest.raises(IntegrityError) as rejected:
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    UPDATE data_sources SET source_kind = 'proteomics'
                    WHERE id = :id
                    """
                ),
                {"id": source},
            )
    assert postgres_error(rejected.value).sqlstate == "23514"
    assert "source_kind is immutable" in str(rejected.value.orig)

    with pytest.raises(IntegrityError) as null_kind:
        with engine.begin() as connection:
            connection.execute(
                text("UPDATE data_sources SET source_kind = NULL WHERE id = :id"),
                {"id": source},
            )
    assert postgres_error(null_kind.value).sqlstate == "23514"
    assert "source_kind is immutable" in str(null_kind.value.orig)


def test_source_interpretation_identifies_equal_bytes_and_is_immutable(migrated_engine):
    engine = migrated_engine
    with engine.begin() as connection:
        workspace_id = connection.execute(
            text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
        ).scalar_one()
        run_id = connection.execute(
            text(
                """
                INSERT INTO runs (workspace_id, name)
                VALUES (:workspace_id, 'Interpretation identity run')
                RETURNING id
                """
            ),
            {"workspace_id": workspace_id},
        ).scalar_one()

        variants = (
            SourceInterpretation(kind="timeseries", timezone="UTC"),
            SourceInterpretation(kind="assay", timezone="UTC"),
            SourceInterpretation(kind="timeseries", timezone="America/Los_Angeles"),
            SourceInterpretation(
                kind="timeseries",
                timezone="UTC",
                parser_version="fermplot_csv_v4",
            ),
        )
        inserted: list[tuple[object, SourceInterpretation]] = []
        for index, profile in enumerate(variants):
            source_id, fingerprint = connection.execute(
                text(
                    """
                    INSERT INTO data_sources
                        (workspace_id, run_id, source_type, source_kind,
                         interpretation_timezone, timestamp_policy, parser_version,
                         source_name, checksum)
                    VALUES
                        (:workspace_id, :run_id, 'csv_upload', :kind,
                         :timezone, :policy, :parser, :name, :checksum)
                    RETURNING id, interpretation_fingerprint
                    """
                ),
                {
                    "workspace_id": workspace_id,
                    "run_id": run_id,
                    "kind": profile.kind,
                    "timezone": profile.timezone,
                    "policy": profile.timestamp_policy,
                    "parser": profile.parser_version,
                    "name": f"variant-{index}",
                    "checksum": "a" * 64,
                },
            ).one()
            assert fingerprint == profile.fingerprint
            inserted.append((source_id, profile))

    with engine.connect() as connection:
        profile = variants[0]
        with pytest.raises(IntegrityError) as duplicate:
            connection.execute(
                text(
                    """
                    INSERT INTO data_sources
                        (workspace_id, run_id, source_type, source_kind,
                         interpretation_timezone, timestamp_policy, parser_version,
                         source_name, checksum)
                    VALUES
                        (:workspace_id, :run_id, 'csv_upload', :kind,
                         :timezone, :policy, :parser, 'duplicate', :checksum)
                    """
                ),
                {
                    "workspace_id": workspace_id,
                    "run_id": run_id,
                    "kind": profile.kind,
                    "timezone": profile.timezone,
                    "policy": profile.timestamp_policy,
                    "parser": profile.parser_version,
                    "checksum": "a" * 64,
                },
            )
    assert (
        postgres_error(duplicate.value).diag.constraint_name
        == "ix_data_sources_run_checksum_interpretation"
    )

    with pytest.raises(IntegrityError) as immutable:
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    UPDATE data_sources SET interpretation_timezone = 'Europe/London'
                    WHERE id = :id
                    """
                ),
                {"id": inserted[0][0]},
            )
    assert (
        postgres_error(immutable.value).diag.constraint_name
        == "data_source_interpretation_immutable"
    )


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


def test_interpretation_options_distinguish_sources_and_are_immutable(migrated_engine):
    engine = migrated_engine
    ids, csv_id = _insert_csv_source(engine)
    assert _fingerprint(engine, csv_id) == CSV_PROFILE.fingerprint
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
