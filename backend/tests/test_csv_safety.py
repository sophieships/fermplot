"""Tests for formula-safe CSV cell rendering and its export call sites."""

from datetime import datetime, timezone
from io import StringIO
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.api.endpoints.audit import _serialize_csv
from app.services.csv_safety import SafeCsvWriter, safe_cell


@pytest.mark.parametrize(
    "value",
    [
        "=1+1",
        "+cmd|' /C calc'!A0",
        "-2+3+cmd|' /C calc'!A0",
        "@SUM(1:9)",
        "\t=1+1",
        " =cmd",
        "\r=1+1",
        "-",
        "+",
        # A trigger followed by digits is still a trigger: the numeric exemption
        # must not be reached by stripping the control character in front of it.
        "\t-5",
        "\r+1",
        "\t0",
        "-1,000",
        "-inf",
    ],
)
def test_formula_triggering_cells_are_prefixed(value):
    """Anything a spreadsheet would evaluate must be quoted out."""
    rendered = safe_cell(value)

    assert rendered == f"'{value}"


@pytest.mark.parametrize(
    "value",
    [
        "-5",
        "-3.14",
        "+1",
        "+1e-3",
        "-1E5",
        ".5",
        "-.5",
        "0",
        "plain text",
        "pH = 7.0",
        "od600",
        "",
        " ",
        "-5 ",
        " -5",
    ],
)
def test_legitimate_cells_are_untouched(value):
    """Negative numbers and plain text must survive escaping unchanged."""
    assert safe_cell(value) == value


def test_non_string_values_are_rendered_without_escaping():
    """Numbers, JSON payloads, and None render without a spurious prefix."""
    assert safe_cell(None) == ""
    assert safe_cell(-42) == "-42"
    assert safe_cell(-4.5) == "-4.5"
    assert safe_cell({"b": 1, "a": 2}) == '{"a": 2, "b": 1}'
    assert safe_cell(["=1", 2]) == '["=1", 2]'


def test_safe_csv_writer_escapes_every_field():
    """Every field of every row goes through the escaping rule."""
    buffer = StringIO()
    writer = SafeCsvWriter(buffer)

    writer.writerow(["time_hours", "note"])
    writer.writerow([-1.5, "=HYPERLINK(1)"])

    assert buffer.getvalue().splitlines() == [
        "time_hours,note",
        "-1.5,'=HYPERLINK(1)",
    ]


def _audit_log(**overrides):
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
        "hash_version": 2,
        "row_hash": "hash",
        "prev_hash": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_audit_csv_export_escapes_formula_cells():
    """The audit CSV export must not hand a spreadsheet an executable actor name."""
    payload = _serialize_csv([_audit_log()])

    header, row = payload.splitlines()[:2]
    assert header.startswith("id,event_time,actor")
    assert ",'=cmd|' /C calc'!A0," in row
    assert '"{""name"": ""=1+1""}"' in row


def test_audit_csv_export_keeps_empty_and_numeric_columns_plain():
    """Escaping must not add characters to blank or numeric audit columns."""
    payload = _serialize_csv([_audit_log(actor="operator", target_id="-1")])

    row = payload.splitlines()[1]
    assert row.startswith("1,2026-08-16T12:00:00+00:00,operator,create,run,-1,,")
