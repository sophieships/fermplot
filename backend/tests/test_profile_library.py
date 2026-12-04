"""Every profile library entry reads its skeleton into the records the entry commits.

A skeleton keeps every blank row of its public export and as many table rows as fit, so
it reads with the export's excluded, unread and blank row counts and no more rows.
"""

import json

import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import select_series
from app.services import profile_library

FIELDS = (
    "row_index",
    "time_raw",
    "time_hours",
    "ts_utc",
    "value_raw",
    "value_numeric",
    "value_condition",
    "unit_raw",
)
UPDATE = "test-unit TEST_PATHS=tests/test_profile_library.py GOLDEN_UPDATE=1"
OUTCOMES = ("rows_excluded", "rows_unread", "blank_rows")
ENTRIES = profile_library.entries()


def _cell(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _records_document(records) -> str:
    channels: dict[str, dict] = {}
    for record in records:
        channel = channels.setdefault(
            record["column_name"], {"position": record["column_position"], "records": []}
        )
        channel["records"].append([_cell(record[field]) for field in FIELDS])
    lines = ["{", f'  "fields": {json.dumps(list(FIELDS))},', '  "channels": {']
    lines += [f"    {json.dumps(name)}: {json.dumps(body)}," for name, body in channels.items()]
    lines[-1] = lines[-1].rstrip(",")
    return "\n".join([*lines, "  }", "}"]) + "\n"


def _execute(entry, layout):
    data = (entry.directory / entry.entry.skeleton).read_bytes()
    result = execute(data, layout, timezone="UTC")
    assert result["success"], result
    return result


def test_the_library_holds_an_entry():
    assert ENTRIES


@pytest.mark.parametrize("entry", ENTRIES, ids=[entry.id for entry in ENTRIES])
def test_an_entry_reads_its_skeleton_into_its_records(entry, golden):
    result = _execute(entry, entry.profile.layout)
    golden(entry.directory / "records.json", _records_document(result["raw_records"]), UPDATE)


@pytest.mark.parametrize("entry", ENTRIES, ids=[entry.id for entry in ENTRIES])
def test_an_entry_reads_its_skeleton_as_its_public_export_reads(entry):
    read = _execute(entry, entry.profile.layout)["metadata"]["accounting"]
    export = entry.entry.origin.accounting.model_dump()

    assert {key: read[key] for key in OUTCOMES} == {key: export[key] for key in OUTCOMES}
    assert 0 < read["rows_read"] <= export["rows_read"]


@pytest.mark.parametrize("entry", ENTRIES, ids=[entry.id for entry in ENTRIES])
def test_every_rule_names_a_channel_the_skeleton_holds(entry):
    layout = entry.profile.layout
    labels = dict.fromkeys(layout.labels().values())
    layouts = [select_series(layout, label) for label in labels] if labels else [layout]
    channels = {
        record["column_name"]
        for selected in layouts
        for record in _execute(entry, selected)["raw_records"]
    }

    assert set(entry.profile.channels) - channels == set()
