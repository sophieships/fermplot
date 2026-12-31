"""Raw observation provenance shared by time-series ingestion and assay preview."""

from collections.abc import Sequence
from datetime import datetime
from itertools import islice

from app.core.elapsed import elapsed_hours, project_instant
from app.core.layout_profile.across import AcrossTable
from app.core.layout_profile.cells import When, is_missing
from app.core.layout_profile.column_names import SAMPLE_NAME
from app.core.layout_profile.container import Table
from app.core.layout_profile.grammar import LayoutProfile
from app.core.layout_profile.numbers import header_parts
from app.core.layout_profile.refusal import cell_refusal, echo
from app.core.layout_profile.workbook import SheetTable
from app.core.layout_profile.workbook_cells import Cell, cell_text, shown
from app.core.parse_refusal_codes import TIME_NOT_NUMERIC
from app.core.record_producers import RawRecord, stated_unit
from app.core.strict_timestamp import ParsedTimestamp

FINITE_CONDITION = "finite"


class SampleLabels:
    """Index specimen labels by the same physical offset as the channel arrays."""

    def __init__(self, profile: LayoutProfile, table: Table | SheetTable) -> None:
        self.codes: dict[str, str] = {}
        self.column = None
        self.across = None
        positions = [
            p
            for p, name in enumerate(profile.read_header())
            if SAMPLE_NAME.fullmatch(name.strip())
            and profile.columns[p].role in {"unread", "identifier", "series_key"}
        ]
        if isinstance(table, AcrossTable):
            left = table.source.left
            rows = [
                row
                for row in table.source.leading
                if len(row) == table.total_rows and SAMPLE_NAME.fullmatch(shown(row[left]).strip())
            ]
            if rows:
                if len(rows) == 1 and not positions:
                    self.across = rows[0]
                return
        if len(positions) == 1:
            self.column = positions[0]

    def remember(self, index: int, cells: Sequence[Cell], missing: frozenset[str]) -> None:
        if self.across is not None:
            code = shown(self.across[index]).strip()
        elif self.column is not None and self.column < len(cells):
            code = cell_text(cells[self.column]).strip()
        else:
            return
        if not is_missing(code, missing):
            self.codes[str(index)] = code


def table_metadata(table: Table | SheetTable) -> dict[str, object]:
    preamble = (
        {"row": r + 1, "column": c, "text": echo(t)} for r, c, t in table.preamble(20) if t.strip()
    )
    return {
        "total_rows": table.total_rows,
        "preamble_sample": list(islice(preamble, 20)),
        "first_column": table.left if isinstance(table, SheetTable) else 0,
    }


def header_rows(table: Table | SheetTable) -> dict[str, int | None]:
    return {
        "preamble_rows": table.header_index,
        "header_row": table.header_index + 1,
        "units_row": None if table.units is None else table.header_index + table.header_rows + 1,
    }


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
    _, repeat, scale = header_parts(name)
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
            **({"repeat": repeat} if repeat is not None else {}),
            **({"scale": scale} if scale is not None else {}),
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


def place_records(
    records: list[RawRecord],
    table: Table | SheetTable,
    find: Sequence[str],
    origin: datetime | None,
    project: bool,
) -> dict[str, int]:
    """Place each channel on the run clock and return its record count."""
    per_channel: dict[str, int] = {}
    for record in records:
        per_channel[record["column_name"]] = per_channel.get(record["column_name"], 0) + 1
        ts_utc = record["ts_utc"]
        if ts_utc is not None:
            record["time_hours"] = 0.0 if origin is None else elapsed_hours(ts_utc, origin)
        elif project and origin is not None:
            try:
                record["ts_utc"] = project_instant(record["time_hours"], origin)
            except OverflowError as exc:
                position = record["time_column_position"]
                raise cell_refusal(
                    TIME_NOT_NUMERIC,
                    "is too many hours after the run's origin to name a date",
                    row_index=record["row_index"],
                    column=find[position],
                    column_position=position,
                    text=record["time_raw"],
                    field="time_hours",
                    **table.where(record["row_index"], position),
                ) from exc
            record["time_source"] = "projected"
            record["raw_metadata"] = {"time_source": "projected"}
    return per_channel
