"""Local export checks using the same layout and analyzer readers as ingestion."""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from functools import cache
from pathlib import Path

from pydantic import BaseModel, ValidationError

from app.core import layout_profile as lp
from app.core.cedex_bio_ht import CedexBioHtReader
from app.core.nucleoview import NucleoViewReader
from app.core.vi_cell_xr import ViCellXrReader
from app.kernel.refusals import CodedError

from .check_tables import Summary, plain_assay, plain_timeseries

Report = dict[str, object]
_MAX_BYTES = 50 * 1024 * 1024


class _Profile(BaseModel):
    layout: lp.LayoutProfile


@cache
def _library(workbook: bool) -> dict[str, lp.Known[str]]:
    root = Path(lp.__file__).resolve().parents[2] / "profile_library"
    known = {}
    for path in sorted(root.glob("*/profile.json")):
        layout = _Profile.model_validate_json(path.read_bytes()).layout
        if isinstance(layout.container, lp.WorkbookContainer) != workbook:
            continue
        entry = json.loads(path.with_name("entry.json").read_bytes())
        example = lp.read_file(path.with_name(entry["skeleton"]).read_bytes(), layout)
        signature = lp.signature(layout, example.units, example.header_groups())
        key = path.parent.name
        known[key] = lp.Known(key, layout, lp.fingerprint_layout(signature))
    return known


def _analyzer(data: bytes, suffix: str) -> Report | None:
    first = data[:4096].split(b"\n", 1)[0]
    if suffix == ".txt" and b"#ARC-FILE#" in first:
        reader, name = CedexBioHtReader, "cedex_bio_ht"
    elif suffix == ".txt" and b"Vi-CELL XR" in first:
        reader, name = ViCellXrReader, "vi_cell_xr"
    elif suffix == ".csv" and b"Instrument type;NucleoView" in data:
        reader, name = NucleoViewReader, "nucleoview"
    else:
        return None

    keys = reader.keys(data)
    # Report keys without units are counters the reader cannot turn into measurements.
    analytes = {k.key: k.key if bool(k.unit) or reader is CedexBioHtReader else None for k in keys}
    if not any(analytes.values()):
        return {"status": "preview", "profile": name, "questions": ["analytes"]}
    options = reader.options.model_validate({"reader": name, "analytes": analytes})
    result = reader.read(data, options.interpretation("UTC"))
    summary = Summary("assay", name)
    for row in result.rows:
        summary.record(row.analyte, row.unit, None, row.measured_at)
    return summary.report(len(result.rows))


def _read(data: bytes, layout: lp.LayoutProfile, profile: str | None) -> Report:
    summary = Summary("assay" if layout.target == "samples" else "timeseries", profile)
    labels = layout.labels()
    keys = list(dict.fromkeys(labels.values()))
    if layout.positions("series_key"):
        keys = [key for key, _ in lp.list_series(data, layout)]
    rows = 0
    for key in keys or [None]:
        selected = lp.select_series(layout, key) if key is not None else layout
        if layout.target == "samples":
            result = lp.preview_samples(data, selected, "UTC", limit=lp.MAX_RECORDS)
        else:
            result = lp.execute(data, selected, timezone="UTC")
        if not result["success"]:
            return _refused(result["error_code"], result.get("error_context", {}))
        accounting = result["metadata"]["accounting"]
        if groups := accounting.get("omissions"):
            return {
                "status": "preview",
                "questions": ["omissions"],
                "omitted_readings": sum(group["count"] for group in groups),
                "cell": groups[0]["items"][0]["cell"],
            }
        count = accounting["rows_read"]
        # Side-by-side vessels share physical rows, unlike a series key in each row.
        rows = count if labels else rows + count
        for record in result["raw_records"]:
            summary.record(
                record["column_name"], record["unit_raw"], record["time_hours"], record["ts_utc"]
            )
        del result
    return summary.report(rows)


def _check(data: bytes, suffix: str) -> Report:
    workbook = suffix in lp.WORKBOOK_EXTENSIONS
    if not workbook and (report := _analyzer(data, suffix)) is not None:
        return report

    survey = lp.survey_workbook(data) if workbook else None
    known = _library(workbook)
    matches = lp.match(data, list(known.values()), survey=survey).exact
    if len(matches) > 1:
        return {"status": "preview", "profiles": list(matches), "questions": ["profile"]}
    if matches:
        key = next(iter(matches))
        layout = known[key].layout
        result = _read(data, layout, key)
        if isinstance(layout.container, lp.WorkbookContainer):
            result["sheet"] = layout.container.sheet
        return result

    if survey is not None:
        if len(survey.sheets) == 1 and (error := survey.sheets[0].refusal) is not None:
            raise error
        draft = lp.propose_workbook(data, survey)
        table, proposal = draft.table, draft.proposal
        selected = (
            None if any(q.kind == "table" for q in proposal.questions) else plain_timeseries(table)
        )
    else:
        line = data[:131072].partition(b"\n")[0].partition(b"\r")[0].lower()
        assay = b"sample_code" in line and b"analyte" in line
        standard = (
            line.removeprefix(b"\xef\xbb\xbf")
            .lstrip(b' "\t')
            .startswith((b"time (h)", b"time(h)", b"timestamp"))
        )
        table = lp.read_sheet(data, header_row=1 if standard or assay else None)
        if assay:
            return plain_assay(table)
        if (
            standard
            and isinstance(table.container, lp.DelimitedContainer)
            and table.container.delimiter in {"comma", "tab"}
            and (layout := plain_timeseries(table)) is not None
        ):
            return _read(data, layout, None)
        proposal = lp.propose_sheet(table)
        selected = None

    if selected is not None:
        result = _read(data, selected, None)
    elif proposal.questions:
        result = {
            "status": "preview",
            "rows": len(table.rows),
            "columns": len(table.header),
            "header_row": table.header_index + 1,
            "questions": [q.kind for q in proposal.questions],
        }
    else:
        result = _read(data, lp.answer(proposal, {}), None)
    if isinstance(table.container, lp.WorkbookContainer):
        result["sheet"] = table.container.sheet
    return result


def _refused(code: str, context: Mapping[str, object]) -> Report:
    row, position = context.get("row"), context.get("column_position")
    cell = context.get("cell")
    if cell is None and isinstance(row, int) and isinstance(position, int):
        cell = f"{lp.column_letters(position)}{row}"
    return {
        "status": "refused",
        "code": code,
        "row": row,
        "column": context.get("column"),
        "cell": cell,
    }


def _skeleton(data: bytes, workbook: bool, sheet: object, output: Path) -> str:
    from skeleton_reading import SkeletonRefused
    from skeleton_rewrite import skeletonize
    from skeleton_workbook import skeletonize_workbook

    try:
        if workbook:
            name = sheet if isinstance(sheet, str) else None
            scrubbed = skeletonize_workbook(data, sheet=name)
        else:
            scrubbed = skeletonize(data)
        with output.open("xb") as stream:
            stream.write(scrubbed.data)
    except (SkeletonRefused, UnicodeError):
        return "skeleton_refused"
    except FileExistsError:
        return "output_exists"
    except OSError:
        return "write_failed"
    return "written"


def _display(report: Report) -> None:
    for key, value in report.items():
        if value is None:
            continue
        if key == "channels" and isinstance(value, list):
            print("Channels")
            for channel in value:
                unit = f"  {channel['unit']!r}" if channel["unit"] else ""
                print(f"  {channel['name']!r}{unit}")
        elif key == "time_range" and isinstance(value, dict):
            for unit, bounds in value.items():
                if bounds:
                    print(f"Time range ({unit})", *bounds, sep="  ")
        elif isinstance(value, list):
            print(key.capitalize(), ", ".join(value))
        else:
            print(
                key.replace("_", " ").capitalize(),
                repr(value) if key in {"column", "cell", "sheet"} else value,
            )
    if report.get("skeleton") == "written":
        print("Review retained headers, units and labels before sharing.")


def run(path: Path, as_json: bool, skeleton: Path | None) -> bool:
    """Print only summary fields and coordinates. Reader exceptions contain source values."""
    suffix = path.suffix.lower()
    try:
        if suffix not in (*lp.DELIMITED_EXTENSIONS, *lp.WORKBOOK_EXTENSIONS):
            lp.admit_name(path.name, None)
            raise lp.LayoutRefusal(lp.LAYOUT_CONTAINER_MISMATCH, "Unsupported file type", {})
        with path.open("rb") as stream:
            data = stream.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES:
            raise lp.bound_refusal("bytes", _MAX_BYTES, len(data))
    except OSError:
        result = _refused("file_unreadable", {})
    except CodedError as error:
        result = _refused(error.code, error.context)
    else:
        try:
            result = _check(data, suffix)
        except CodedError as error:
            result = _refused(error.code, error.context)
        except ValidationError:
            result = _refused(lp.LAYOUT_PROFILE_INVALID, {})
        if skeleton is not None:
            result["skeleton"] = _skeleton(
                data, suffix in lp.WORKBOOK_EXTENSIONS, result.get("sheet"), skeleton
            )

    if as_json:
        json.dump(result, sys.stdout)
        print()
    else:
        _display(result)
    return result["status"] == "read" and result.get("skeleton", "written") == "written"
