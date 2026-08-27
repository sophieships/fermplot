"""The bounded bulk-insert helper: statement count follows batches, not rows."""

from unittest.mock import MagicMock
from uuid import uuid4

from app.db.bulk import INSERT_BATCH_SIZE, insert_models_in_batches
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


def test_inserts_in_bounded_batches():
    """2,001 rows are three statements of 1,000, 1,000 and 1 — never one per row."""
    db = MagicMock()

    insert_models_in_batches(db, [_raw_row(index) for index in range(2 * INSERT_BATCH_SIZE + 1)])

    assert [len(call.args[1]) for call in db.execute.call_args_list] == [
        INSERT_BATCH_SIZE,
        INSERT_BATCH_SIZE,
        1,
    ]


def test_rows_with_different_null_patterns_go_in_separate_statements():
    """A nullable None is left out of its row so the column gets SQL NULL, not JSON null.

    One executemany needs one key set, so rows that omit different columns cannot share
    a statement.
    """
    db = MagicMock()

    insert_models_in_batches(db, [_raw_row(0, value_numeric=1.5), _raw_row(1), _raw_row(2)])

    key_sets = [frozenset(call.args[1][0]) for call in db.execute.call_args_list]
    assert len(key_sets) == 2
    assert "value_numeric" in key_sets[0] and "value_numeric" not in key_sets[1]
    assert [len(call.args[1]) for call in db.execute.call_args_list] == [1, 2]


def test_nothing_to_insert_touches_no_connection():
    db = MagicMock()

    insert_models_in_batches(db, [])

    db.execute.assert_not_called()
