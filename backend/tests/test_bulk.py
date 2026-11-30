"""The bulk-insert helper: one COPY per column pattern, never a statement per row."""

from unittest.mock import MagicMock
from uuid import uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb

from app.db.bulk import insert_models_in_batches
from app.models.domain import MeasurementRaw


def _raw_row(index: int, **overrides):
    return MeasurementRaw(
        id=uuid4(),
        job_id=uuid4(),
        data_source_id=uuid4(),
        row_index=index,
        column_name="OD 600",
        **overrides,
    )


def _session_with_copy_capture():
    """A fake session whose DBAPI cursor records every COPY statement and row."""
    db = MagicMock()
    copies: list[tuple[str, list[tuple]]] = []

    def copy(statement):
        rows: list[tuple] = []
        copies.append((statement, rows))
        handle = MagicMock()
        handle.__enter__.return_value.write_row.side_effect = rows.append
        return handle

    cursor = MagicMock()
    cursor.__enter__.return_value.copy.side_effect = copy
    connection = MagicMock(spec=Connection)
    connection.cursor.return_value = cursor
    db.connection.return_value.connection.driver_connection = connection
    return db, copies


def test_many_rows_are_one_copy_not_one_statement_each():
    db, copies = _session_with_copy_capture()

    insert_models_in_batches(db, [_raw_row(index) for index in range(2_001)])

    assert len(copies) == 1
    statement, rows = copies[0]
    assert statement.startswith('COPY "measurements_raw" (') and statement.endswith("FROM STDIN")
    assert len(rows) == 2_001
    db.execute.assert_not_called()


def test_rows_with_different_null_patterns_go_in_separate_copies():
    """One COPY has one column list, so rows omitting different columns cannot share it."""
    db, copies = _session_with_copy_capture()

    insert_models_in_batches(db, [_raw_row(0, value_numeric=1.5), _raw_row(1), _raw_row(2)])

    assert len(copies) == 2
    with_value, without_value = copies
    assert '"value_numeric"' in with_value[0] and '"value_numeric"' not in without_value[0]
    assert [len(rows) for _, rows in copies] == [1, 2]


def test_jsonb_values_are_wrapped_for_copy():
    db, copies = _session_with_copy_capture()

    insert_models_in_batches(db, [_raw_row(0, raw_metadata={"source_column": "OD 600"})])

    ((statement, rows),) = copies
    names = statement.split("(", 1)[1].split(")", 1)[0].replace('"', "").split(", ")
    value = rows[0][names.index("raw_metadata")]
    assert isinstance(value, Jsonb)
    assert value.obj == {"source_column": "OD 600"}


def test_nothing_to_insert_touches_no_connection():
    db = MagicMock()

    insert_models_in_batches(db, [])

    db.connection.assert_not_called()
    db.execute.assert_not_called()
