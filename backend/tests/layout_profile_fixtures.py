"""Hand-written layout profiles and readouts shared by the layout profile tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.core.layout_profile.grammar import LayoutProfile, parse_profile

STRESS_FIXTURES = Path(__file__).parent / "fixtures" / "intake_stress"
HOURS = {"role": "time", "time": {"kind": "elapsed", "unit": "h"}}
SERIES_KEY = {"role": "series_key"}
TAG = {"role": "tag"}
DAYS = {"kind": "elapsed", "unit": "d"}
HMS = {"kind": "elapsed_hms"}
_LONG = {"shape": "long", "units": "none"}


def value(time_column: int = 0) -> dict[str, Any]:
    """Return a value column read against the time column at ``time_column``."""
    return {"role": "value", "time_column": time_column}


def timestamp(form: str = "iso8601") -> dict[str, Any]:
    """Return a timestamp time column in ``form``."""
    return {"role": "time", "time": {"kind": "timestamp", "format": form}}


def document(
    find: list[str],
    columns: list[dict[str, Any]],
    *,
    encoding: str = "utf-8",
    delimiter: str = "comma",
    units: str = "in_header",
    decimal: str = ".",
    missing: tuple[str, ...] = (),
    shape: str = "wide",
    series: str | None = None,
) -> dict[str, Any]:
    """Return a grammar 1 profile document."""
    return {
        "grammar_version": 1,
        "container": {"kind": "delimited", "encoding": encoding, "delimiter": delimiter},
        "header": {"find": find},
        "units": units,
        "number": {"decimal": decimal, "missing": list(missing)},
        "columns": columns,
        "shape": shape,
        "series": None if series is None else {"select": series},
        "target": "timeseries",
    }


def profile(find: list[str], columns: list[dict[str, Any]], **fields: Any) -> LayoutProfile:
    """Return the parsed profile of :func:`document`."""
    return parse_profile(json.dumps(document(find, columns, **fields)))


CONTROLLER_GERMAN = document(
    ["Datum", "Temp (°C)", "pH", "DO (%)"],
    [timestamp("dd.mm.yyyy hh:mm:ss"), value(), value(), value()],
    encoding="cp1252",
    delimiter="semicolon",
    decimal=",",
)
PREAMBLE_UNITS_ROW = document(
    ["Time", "Temperature", "DO", "Comment"],
    [HOURS, value(), value(), {"role": "unread", "reason": "comment"}],
    units="row_below_header",
    missing=("--",),
)
LONG_VESSELS = document(
    ["Timestamp", "Vessel", "Tag", "Value", "Unit"],
    [timestamp(), SERIES_KEY, TAG, value(), {"role": "unit"}],
    shape="long",
    units="none",
    series="V2",
)


def _stress_answers() -> dict[str, tuple[LayoutProfile, ...]]:
    temp = "Temperature (°C)"
    tidy = profile(["Time (h)", temp], [HOURS, value()])
    three = ["Time (h)", temp, "DO (%)"]
    long = profile(["timestamp", "tag name", "value"], [timestamp(), TAG, value()], **_LONG)
    vessels = ["Time (h)", "Vessel", temp]
    vendor = ["Time (h)", "pO2", "DO.PV", "STIRR [rpm]", "Temp.PV [°C]", "pH.Value"]
    return {
        "control_tidy.csv": (tidy,),
        "decimal_comma_partial.csv": (profile(three, [HOURS, value(), value()], decimal=","),),
        "elapsed_decimal_days.csv": (
            profile(["Time (d)", temp], [{"role": "time", "time": DAYS}, value()]),
        ),
        "elapsed_hms.csv": (profile(["Time (h)", temp], [{"role": "time", "time": HMS}, value()]),),
        "elapsed_hms_partial.csv": (),
        "long_distinct_times.csv": (long,),
        "long_same_time.csv": (long,),
        "metadata_6_lines.csv": (tidy,),
        "metadata_6_rectangular.csv": (profile(three, [HOURS, value(), value()]),),
        "semicolon_decimal_comma.csv": (
            profile(["Time (h)", temp], [HOURS, value()], delimiter="semicolon", decimal=","),
        ),
        "several_vessels_numeric.csv": tuple(
            profile(vessels, [HOURS, SERIES_KEY, value()], series=key) for key in ("1", "2")
        ),
        "several_vessels_relative.csv": tuple(
            profile(vessels, [HOURS, SERIES_KEY, value()], series=key) for key in ("V1", "V2")
        ),
        "several_vessels_timestamp.csv": tuple(
            profile(["timestamp", "Vessel", temp], [timestamp(), SERIES_KEY, value()], series=key)
            for key in ("V1", "V2")
        ),
        "side_by_side.csv": (
            profile(["Time (h)", temp, "Time (h)", "DO (%)"], [HOURS, value(0), HOURS, value(2)]),
        ),
        "timestamp_german.csv": (
            profile(["timestamp", temp], [timestamp("dd.mm.yyyy hh:mm:ss"), value()]),
        ),
        "timestamp_us_ampm.csv": (
            profile(["timestamp", temp], [timestamp("mm/dd/yyyy hh:mm:ss am/pm"), value()]),
        ),
        "units_row.csv": (
            profile(
                ["Time (h)", "Temperature", "DO"],
                [HOURS, value(), value()],
                units="row_below_header",
            ),
        ),
        "utf8_tab.csv": (profile(["Time (h)", temp], [HOURS, value()], delimiter="tab"),),
        "utf16le_bom_tab.csv": (
            profile(["Time (h)", temp], [HOURS, value()], delimiter="tab", encoding="utf-16"),
        ),
        "vendor_headers.csv": (profile(vendor, [HOURS, *(value() for _ in vendor[1:])]),),
    }


def stress_bytes(name: str) -> bytes:
    """Return the bytes of one text intake stress fixture."""
    return (STRESS_FIXTURES / name).read_bytes()


def readings(result: dict[str, Any]) -> list[tuple[Any, ...]]:
    """Return each record as (row index, channel, unit, hours, UTC instant, value)."""
    return [
        (
            record["row_index"],
            record["column_name"],
            record["unit_raw"],
            record["time_hours"],
            None if record["ts_utc"] is None else record["ts_utc"].isoformat(),
            record["value_numeric"],
        )
        for record in result["raw_records"]
    ]


STRESS_ANSWERS = _stress_answers()
