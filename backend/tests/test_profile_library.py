"""Every profile library entry reads its skeleton into the records the entry commits."""

import json

import pytest

from app.core.layout_profile.executor import execute
from app.services import profile_library

FIELDS = (
    "row_index", "time_raw", "time_hours", "ts_utc",
    "value_raw", "value_numeric", "value_condition", "unit_raw",
)
UPDATE = "test-unit TEST_PATHS=tests/test_profile_library.py GOLDEN_UPDATE=1"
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


def _read(entry):
    data = (entry.directory / entry.entry.skeleton).read_bytes()
    result = execute(data, entry.profile.layout, timezone="UTC")
    assert result["success"], result
    return result["raw_records"]


def test_the_library_holds_an_entry():
    assert ENTRIES


@pytest.mark.parametrize("entry", ENTRIES, ids=[entry.id for entry in ENTRIES])
def test_an_entry_reads_its_skeleton_into_its_records(entry, golden):
    golden(entry.directory / "records.json", _records_document(_read(entry)), UPDATE)


@pytest.mark.parametrize("entry", ENTRIES, ids=[entry.id for entry in ENTRIES])
def test_every_rule_names_a_channel_the_skeleton_holds(entry):
    channels = {record["column_name"] for record in _read(entry)}

    assert set(entry.profile.channels) - channels == set()
