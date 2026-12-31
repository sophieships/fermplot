"""Raw observation provenance shared by time-series ingestion and assay preview."""

from collections.abc import Sequence

from app.core.layout_profile.cells import When
from app.core.layout_profile.container import Table
from app.core.layout_profile.grammar import LayoutProfile
from app.core.layout_profile.workbook import SheetTable
from app.core.layout_profile.workbook_cells import Cell, cell_text
from app.core.record_producers import RawRecord, stated_unit
from app.core.strict_timestamp import ParsedTimestamp

FINITE_CONDITION = "finite"


def raw_record(
    profile: LayoutProfile,
    table: Table | SheetTable,
    index: int,
    cells: Sequence[Cell],
    position: int,
    time_position: int,
    when: When,
    name: str,
    unit: str | None,
    value: float | None,
) -> RawRecord:
    text = cell_text(cells[position])
    condition = FINITE_CONDITION
    if value is None:
        condition = "nan" if text.strip().casefold() in {"nan", "-nan"} else "invalid_lexical"
    record: RawRecord = {
        "row_index": index,
        "column_name": name,
        "column_position": position,
        "time_column_position": time_position,
        "coordinate_frame": "source_relative",
        "time_raw": cell_text(cells[time_position]),
        "time_hours": 0.0,
        "ts_utc": None,
        "value_raw": text,
        "value_numeric": value,
        "value_condition": condition,
        "unit_raw": stated_unit(unit),
        "raw_metadata": None,
        "channel_descriptor": {
            "header": profile.read_header()[position],
            "tag": name if profile.shape == "long" else None,
            "unit": unit,
            **table.descriptor(position),
        },
    }
    if isinstance(when, ParsedTimestamp):
        record["coordinate_frame"] = "absolute_utc"
        record["ts_utc"] = when.utc
        record["timestamp_timezone"] = when.timezone
        record["source_offset"] = when.source_offset
        record["raw_metadata"] = {
            "timestamp_timezone": when.timezone,
            "source_offset": when.source_offset,
        }
    else:
        record["time_hours"] = when
    return record
