"""The bulk-insert helper: one binary COPY per column pattern, never a statement per row."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from app.db.bulk import insert_models_in_batches
from app.db.database import SessionLocal
from app.models.domain import MeasurementChannel, MeasurementType, Workspace
from tests.upload_fixtures import ingested_channel_source, measurement_channel

pytestmark = pytest.mark.core


@pytest.fixture
def channels(guarded_database):
    """Yield a session, a channel row builder and a reader of the insert statements so far."""
    owner = create_engine(guarded_database.migration_database_url)
    with owner.begin() as connection:
        connection.execute(
            text("""
            CREATE TABLE channel_inserts (id serial, statement text, row_count bigint);
            CREATE FUNCTION record_channel_insert() RETURNS trigger
            LANGUAGE plpgsql SECURITY DEFINER AS $$
            BEGIN
              INSERT INTO public.channel_inserts (statement, row_count)
              SELECT current_query(), count(*) FROM added;
              RETURN NULL;
            END $$;
            CREATE TRIGGER record_channel_insert AFTER INSERT ON measurement_channels
            REFERENCING NEW TABLE AS added
            FOR EACH STATEMENT EXECUTE FUNCTION record_channel_insert();
            """)
        )
    try:
        with SessionLocal() as db:
            workspace = Workspace(id=uuid4(), slug=str(uuid4()), name="Bulk insert")
            metric = MeasurementType(id=uuid4(), code=f"bulk-{uuid4().hex}", name="Bulk metric")
            db.add_all([workspace, metric])
            db.flush()
            lineage = ingested_channel_source(db, workspace.id)

            def row(index: int, **changes) -> MeasurementChannel:
                return measurement_channel(
                    lineage, metric.id, **{"id": uuid4(), "chunk_no": index, **changes}
                )

            def inserts() -> list[tuple[str, int]]:
                db.commit()
                with owner.connect() as connection:
                    recorded = connection.execute(
                        text("SELECT statement, row_count FROM channel_inserts ORDER BY id")
                    )
                    return [(statement, count) for statement, count in recorded]

            yield db, row, inserts
    finally:
        with owner.begin() as connection:
            connection.execute(
                text(
                    "DROP TRIGGER record_channel_insert ON measurement_channels; "
                    "DROP FUNCTION record_channel_insert(); DROP TABLE channel_inserts"
                )
            )
        owner.dispose()


@pytest.mark.integration
def test_many_rows_are_one_binary_copy_not_one_statement_each(channels):
    db, row, inserts = channels

    insert_models_in_batches(db, [row(index) for index in range(2_001)])

    ((statement, count),) = inserts()
    assert statement.startswith("COPY ") and "FORMAT BINARY" in statement
    assert count == 2_001
    assert db.scalar(select(func.count()).select_from(MeasurementChannel)) == 2_001


@pytest.mark.integration
def test_rows_with_different_null_patterns_go_in_separate_copies(channels):
    """One COPY has one column list, so rows omitting different columns cannot share it."""
    db, row, inserts = channels
    # A JSON null would be a value here, so the omitted column must stay SQL NULL.
    flagged = row(0, flag_detail={"1": [{"rule": "spike", "severity": "warning"}]})

    insert_models_in_batches(db, [flagged, row(1), row(2)])

    with_detail, without_detail = inserts()
    assert '"flag_detail"' in with_detail[0] and '"flag_detail"' not in without_detail[0]
    assert (with_detail[1], without_detail[1]) == (1, 2)
    stored = db.execute(
        select(MeasurementChannel.flag_detail, MeasurementChannel.flag_detail.is_(None)).order_by(
            MeasurementChannel.chunk_no
        )
    ).all()
    assert [tuple(item) for item in stored] == [
        ({"1": [{"rule": "spike", "severity": "warning"}]}, False),
        (None, True),
        (None, True),
    ]


@pytest.mark.integration
def test_binary_copy_adapts_string_uuids_and_naive_timestamps(channels):
    db, row, _ = channels
    channel = row(
        0,
        ts_utc=[
            datetime(2026, 1, 1, hour, tzinfo=UTC).replace(tzinfo=None) for hour in (12, 13, 14)
        ],
        quality=[1, 0, 2],
        value_condition=[1, 0, 0],
    )
    channel_id, workspace_id = channel.id, channel.workspace_id
    channel.workspace_id = str(workspace_id)
    db.execute(text("SET LOCAL TIME ZONE 'America/Chicago'"))

    insert_models_in_batches(db, [channel])
    db.commit()

    stored = db.get_one(MeasurementChannel, channel_id)
    assert stored.workspace_id == workspace_id
    assert stored.ts_utc == [datetime(2026, 1, 1, hour, tzinfo=UTC) for hour in (12, 13, 14)]
    assert (stored.quality, stored.value_condition) == ([1, 0, 2], [1, 0, 0])
    assert stored.row_index == [0, 1, 2]


def test_nothing_to_insert_touches_no_connection():
    insert_models_in_batches(Session(), [])
