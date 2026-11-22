"""Elapsed time written as a date and time from an epoch, and as a decimal count of days."""

import json
from datetime import UTC, datetime, time

import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import parse_profile
from app.core.layout_profile.refusal import LayoutRefusal
from tests.layout_profile_fixtures import DAYS, HOURS, document, timestamp, value
from tests.workbook_fixtures import one_sheet, read_ok, refusal, sheet_profile

FIND = ["Inoculation Time", "pH"]


def _clock(form: str = "iso8601", epoch: object = "1899-12-30") -> dict:
    return {"role": "time", "time": {"kind": "elapsed_date", "epoch": epoch, "format": form}}


def _profile(form: str = "iso8601"):
    return parse_profile(json.dumps(document(FIND, [_clock(form), value()], units="none")))


def _csv(*times: str) -> bytes:
    rows = [",".join(FIND), *(f"{text},7.0" for text in times)]
    return "\n".join(rows).encode()


@pytest.mark.parametrize(
    ("form", "text", "hours"),
    [
        ("iso8601", "1899-12-30 20:51:19", 20 + 51 / 60 + 19 / 3600),
        ("iso8601", "1899-12-31T01:00:00", 25.0),
        ("iso8601", "1899-12-29 23:00", -1.0),
        ("dd.mm.yyyy hh:mm:ss", "30.12.1899 01:30:00", 1.5),
        ("mm/dd/yyyy hh:mm", "12/30/1899 02:15", 2.25),
        ("mm/dd/yyyy hh:mm:ss am/pm", "1/1/1900 12:00:00 AM", 48.0),
    ],
)
def test_an_elapsed_date_cell_is_the_hours_from_its_epoch(form, text, hours):
    result = execute(_csv(text), _profile(form), timezone=None)

    assert result["success"], result.get("error")
    record = result["raw_records"][0]
    assert record["time_hours"] == pytest.approx(hours)
    assert record["ts_utc"] is None
    assert result["metadata"]["origin_provenance"] == "relative_frame"


def test_a_declared_origin_projects_an_elapsed_date_record():
    origin = datetime(2026, 11, 1, 8, tzinfo=UTC)

    result = execute(
        _csv("1899-12-30 02:00:00"),
        _profile(),
        timezone=None,
        origin_ts_utc=origin,
        origin_kind="declared",
    )

    assert result["raw_records"][0]["ts_utc"] == datetime(2026, 11, 1, 10, tzinfo=UTC)
    assert result["raw_records"][0]["time_source"] == "projected"


@pytest.mark.parametrize(
    ("form", "text", "rule"),
    [
        ("iso8601", "1899-12-30T01:00:00+01:00", "carries an offset"),
        ("dd.mm.yyyy hh:mm:ss", "1899-12-30 01:00:00", "dd.mm.yyyy"),
        ("iso8601", "0.0430556", ""),
    ],
)
def test_an_elapsed_date_cell_outside_its_format_refuses_at_its_cell(form, text, rule):
    result = execute(_csv(text), _profile(form), timezone=None)

    assert result["error_code"] == "timestamp_format_invalid"
    assert result["error_context"]["row"] == 2
    assert result["error_context"]["field"] == "time_hours"
    assert rule in result["error_context"]["rule"]


@pytest.mark.parametrize("epoch", ["1899-12-30T00:00", "30.12.1899", 0, None])
def test_an_epoch_that_is_not_a_date_refuses_the_profile(epoch):
    with pytest.raises(LayoutRefusal) as caught:
        parse_profile(json.dumps(document(FIND, [_clock(epoch=epoch), value()])))

    assert caught.value.code == "layout_profile_invalid"
    assert "epoch" in str(caught.value.context)


@pytest.mark.parametrize(
    ("first", "holds"),
    [
        (HOURS, "elapsed time"),
        (timestamp(), "timestamps"),
        (_clock(epoch="1904-01-01"), "elapsed time from 1904-01-01"),
    ],
    ids=["elapsed", "timestamp", "other_epoch"],
)
def test_an_elapsed_date_clock_shares_a_profile_only_with_clocks_of_its_epoch(first, holds):
    find = ["Duration", "Inoculation Time", "pH", "DO"]

    parse_profile(json.dumps(document(find, [_clock(), _clock(), value(0), value(1)])))
    with pytest.raises(LayoutRefusal) as caught:
        parse_profile(json.dumps(document(find, [first, _clock(), value(0), value(1)])))

    assert caught.value.context["problems"][0]["message"] == (
        f"Value error, time column 0 'Duration' holds {holds} and time column 1 "
        "'Inoculation Time' holds elapsed time from 1899-12-30, which share no zero"
    )


@pytest.mark.parametrize(
    "cell",
    [datetime.fromisoformat("1900-01-01T12:00"), time(12), 1.5],
    ids=["date_and_time", "time_of_day", "number"],
)
def test_a_typed_workbook_cell_is_refused_and_text_is_read(cell):
    layout = sheet_profile(FIND, [_clock(), value()], units="none")

    code, context = refusal(one_sheet([FIND, [cell, 7.0]]), layout)
    records = read_ok(one_sheet([FIND, ["1899-12-31 12:00:00", 7.0]]), layout)["raw_records"]

    assert (code, context["cell"]) == ("layout_cell_type_mismatch", "'Vessel 1'!A2")
    assert "written as text" in context["rule"]
    assert records[0]["time_hours"] == 36.0


def test_a_duration_in_days_reads_an_exponent_a_leading_point_and_padding():
    layout = parse_profile(
        json.dumps(
            document(
                ["Duration", "pH"],
                [{"role": "time", "time": DAYS}, value()],
                delimiter="semicolon",
                units="none",
            )
        )
    )
    data = b'"Duration";"pH"\n 1.38888888888889E-03;7.0\n .0430555555555556;7.1\n1;7.2\n'

    result = execute(data, layout, timezone=None)

    assert [r["time_hours"] for r in result["raw_records"]] == pytest.approx(
        [1 / 30, 1 + 1 / 30, 24.0], abs=1e-6
    )
