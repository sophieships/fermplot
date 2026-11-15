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
