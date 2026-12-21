"""Every profile library entry reads its skeleton into the records the entry commits.

A skeleton keeps every blank row of its public export and as many table rows as fit, so
it reads with the export's excluded, unread and blank row counts and no more rows.
"""

import json

import pytest

from app.core.layout_profile import (
    MAX_RECORDS,
    execute,
    preview_samples,
    read_samples,
    select_series,
)
from app.services import profile_library
from tests.profile_library_fixtures import skeleton_layout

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


def _samples_document(rows) -> str:
    samples = {}
    assays = []
    for row in rows:
        samples.setdefault(row.sample_code, [_cell(row.sample_ts_utc), row.sample_time_hours])
        assays.append(
            [row.row_number, row.sample_code, row.analyte, row.value, row.unit, row.censoring]
        )
    return "\n".join(
        [
            "{",
            '  "sample_fields": ["sample_ts_utc", "sample_time_hours"],',
            '  "samples": {',
            ",\n".join(
                f"    {json.dumps(code)}: {json.dumps(sample)}" for code, sample in samples.items()
            ),
            "  },",
            '  "assay_fields": ["row_number", "sample_code", "metric", "value", "unit", "censoring"],',
            '  "assay_results": [',
            ",\n".join(f"    {json.dumps(assay)}" for assay in assays),
            "  ]",
            "}",
            "",
        ]
    )


def _execute(data, layout):
    result = (
        preview_samples(data, layout, "UTC", limit=MAX_RECORDS)
        if layout.target == "samples"
        else execute(data, layout, timezone="UTC")
    )
    assert result["success"], result
    return result


def _skeleton(entry):
    data = (entry.directory / entry.entry.skeleton).read_bytes()
    return data, skeleton_layout(data, entry.profile.layout)


def test_the_library_holds_an_entry():
    assert ENTRIES


@pytest.mark.parametrize("entry", ENTRIES, ids=[entry.id for entry in ENTRIES])
def test_an_entry_reads_its_skeleton_into_its_records(entry, golden):
    data, layout = _skeleton(entry)
    if layout.target == "samples":
        document = _samples_document(read_samples(data, layout, timezone="UTC").rows)
    else:
        document = _records_document(_execute(data, layout)["raw_records"])
    golden(entry.directory / "records.json", document, UPDATE)


@pytest.mark.parametrize("entry", ENTRIES, ids=[entry.id for entry in ENTRIES])
def test_an_entry_reads_its_skeleton_as_its_public_export_reads(entry):
    read = _execute(*_skeleton(entry))["metadata"]["accounting"]
    export = entry.entry.origin.accounting.model_dump()

    assert {key: read[key] for key in OUTCOMES} == {key: export[key] for key in OUTCOMES}
    assert 0 < read["rows_read"] <= export["rows_read"]


@pytest.mark.parametrize(
    "entry", [entry for entry in ENTRIES if entry.profile.channels], ids=lambda entry: entry.id
)
def test_every_rule_names_a_channel_the_skeleton_holds(entry):
    data, layout = _skeleton(entry)
    labels = dict.fromkeys(layout.labels().values())
    layouts = [select_series(layout, label) for label in labels] if labels else [layout]
    channels = {
        record["column_name"]
        for selected in layouts
        for record in _execute(data, selected)["raw_records"]
    }

    assert set(entry.profile.channels) - channels == set()
