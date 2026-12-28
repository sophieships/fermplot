"""Tests for formula-safe CSV cell rendering and its export call sites."""

import json
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from uuid import uuid4

import pytest

from app.api.endpoints.audit import _stream_csv
from app.models.domain import AuditLog
from app.services.csv_safety import SafeCsvWriter, safe_cell

FORMULA_CELLS = json.loads(
    (
        Path(__file__).resolve().parents[2] / "docs/contracts/fixtures/csv-formula-cells.json"
    ).read_text()
)


@pytest.mark.parametrize("row", FORMULA_CELLS, ids=lambda row: repr(row["cell"]))
def test_cells_are_prefixed_as_the_shared_table_says(row):
    expected = f"'{row['cell']}" if row["prefixed"] else row["cell"]

    assert safe_cell(row["cell"]) == expected


def test_non_string_values_are_rendered_without_escaping():
    assert safe_cell(None) == ""
    assert safe_cell(-42) == "-42"
    assert safe_cell(-4.5) == "-4.5"
    assert safe_cell({"b": 1, "a": 2}) == '{"a": 2, "b": 1}'
    assert safe_cell(["=1", 2]) == '["=1", 2]'


def test_safe_csv_writer_escapes_every_field():
    buffer = StringIO()
    writer = SafeCsvWriter(buffer)

    writer.writerow(["time_hours", "note"])
    writer.writerow([-1.5, "=HYPERLINK(1)"])

    assert buffer.getvalue().splitlines() == [
        "time_hours,note",
        "-1.5,'=HYPERLINK(1)",
    ]


def _audit_log(**overrides) -> AuditLog:
    values = {
        "id": 1,
        "event_time": datetime(2026, 8, 16, 12, 0, tzinfo=timezone.utc),
        "actor": "=cmd|' /C calc'!A0",
        "action": "create",
        "target_type": "run",
        "target_id": None,
        "before_json": None,
        "after_json": {"name": "=1+1"},
        "request_id": None,
        "ip_address": None,
        "user_agent": None,
        "workspace_id": uuid4(),
        "principal_id": None,
        "receipt_id": None,
    }
    values.update(overrides)
    return AuditLog(**values)


def test_audit_csv_export_escapes_formula_cells():
    payload = "".join(_stream_csv(iter([[_audit_log()]])))

    header, row = payload.splitlines()[:2]
    assert header.startswith("id,event_time,actor")
    assert ",'=cmd|' /C calc'!A0," in row
    assert '"{""name"": ""=1+1""}"' in row


def test_audit_csv_export_keeps_empty_and_numeric_columns_plain():
    payload = "".join(_stream_csv(iter([[_audit_log(actor="operator", target_id="-1")]])))

    row = payload.splitlines()[1]
    assert row.startswith("1,2026-08-16T12:00:00+00:00,operator,create,run,-1,,")
