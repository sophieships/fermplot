"""Project selected measurements without extracting the source files in a run bundle."""

import csv
import json
from collections.abc import Iterator
from io import TextIOWrapper
from pathlib import Path
from typing import Any, Literal
from zipfile import ZipFile

from .workspace_bundle_csv import iter_assay_rows

_MAX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
_ASSAY_COLUMNS = (
    "sample_time_hours",
    "metric_code",
    "censoring",
    "unit",
    "value",
    "quality",
    "acquisition_id",
    "series_id",
    "ineligibility_reason",
)


def _load_manifest(bundle: ZipFile, component: Literal["timeseries", "assays"]) -> dict[str, Any]:
    if component not in ("timeseries", "assays"):
        raise ValueError("Select 'timeseries' or 'assays'")
    if sum(item.file_size for item in bundle.infolist()) > _MAX_UNCOMPRESSED_BYTES:
        raise ValueError("Run bundle exceeds 64 MiB")
    manifest = json.loads(bundle.read("manifest.json"))
    if manifest["bundle_format_version"] not in (4, 5) or (
        manifest["selection"]["resolution"] != "full"
    ):
        raise ValueError("Select a full-resolution v4 or v5 run bundle")
    if not manifest["components"][component]["included"]:
        raise ValueError(f"Include {component} when downloading the run bundle")
    return manifest


def _read_series_table(bundle: ZipFile) -> dict[str, dict[str, str]]:
    try:
        raw = bundle.open("series.csv")
    except KeyError as exc:
        raise ValueError("Run bundle is missing series.csv") from exc
    table: dict[str, dict[str, str]] = {}
    with raw:
        for row in csv.DictReader(TextIOWrapper(raw, encoding="utf-8", newline="")):
            key = row["series_key"]
            if key in table:
                raise ValueError(f"Duplicate series_key {key!r} in series.csv")
            table[key] = row
    return table


def series(path: str | Path) -> dict[str, dict[str, Any]]:
    """Read per-series metadata from a run bundle, parsing each descriptor once."""
    with ZipFile(path) as bundle:
        _load_manifest(bundle, "timeseries")
        return {
            key: {
                **row,
                "series_descriptor": json.loads(row["series_descriptor"]),
            }
            for key, row in _read_series_table(bundle).items()
        }


def readings(
    path: str | Path, component: Literal["timeseries", "assays"] = "timeseries"
) -> Iterator[dict[str, str]]:
    """Stream allowlisted CSV columns. Each download retains its own run identity and revision.

    A structured assay result has an empty ``value`` here. Its JSON is in the ``value_json``
    column of the v5 bundle's ``assays.csv``.
    """
    with ZipFile(path) as bundle:
        manifest = _load_manifest(bundle, component)
        header = {
            "run_id": manifest["run"]["id"],
            "data_revision": manifest["data_revision"],
            "generated_at": manifest["generated_at"],
        }
        if component == "timeseries":
            by_key = _read_series_table(bundle)
            with bundle.open("timeseries.csv") as raw:
                for row in csv.DictReader(TextIOWrapper(raw, encoding="utf-8", newline="")):
                    key = row["series_key"]
                    meta = by_key.get(key)
                    if meta is None:
                        raise ValueError(f"Unknown series_key {key!r} in timeseries.csv")
                    yield {
                        **header,
                        "series_key": key,
                        "time_hours": row["time_hours"],
                        "variable_code": row["variable_code"],
                        "unit": row["unit"],
                        "value": row["value"],
                        "quality": row["quality"],
                        "source_row_index": row["source_row_index"],
                        "acquisition_id": meta["acquisition_id"],
                        "series_id": meta["series_id"],
                        "ineligibility_reason": row["ineligibility_reason"],
                        "advisory": (
                            "check reading notes" if row.get("reading_notes", "") != "" else ""
                        ),
                    }
            return

        with bundle.open("assays.csv") as raw:
            for row in iter_assay_rows(raw, "assays.csv", manifest["bundle_format_version"]):
                yield {
                    **header,
                    **{key: row[key] for key in _ASSAY_COLUMNS},
                    "advisory": "",
                }
