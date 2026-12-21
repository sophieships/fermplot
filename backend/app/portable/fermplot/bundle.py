"""Project selected measurements without extracting the source files in a run bundle."""

import csv
import json
from collections.abc import Iterator
from io import TextIOWrapper
from pathlib import Path
from typing import Literal
from zipfile import ZipFile

_MEASUREMENTS = ("unit", "value", "quality", "acquisition_id", "series_id", "ineligibility_reason")
_COLUMNS = {
    "timeseries": ("time_hours", "variable_code", *_MEASUREMENTS),
    "assays": ("sample_time_hours", "metric_code", "censoring", *_MEASUREMENTS),
}


def readings(
    path: str | Path, component: Literal["timeseries", "assays"] = "timeseries"
) -> Iterator[dict[str, str]]:
    """Stream allowlisted CSV columns. Each download retains its own run identity and revision."""
    columns = _COLUMNS[component]
    with ZipFile(path) as bundle:
        if sum(item.file_size for item in bundle.infolist()) > 64 * 1024 * 1024:
            raise ValueError("Run bundle exceeds 64 MiB")
        manifest = json.loads(bundle.read("manifest.json"))
        if manifest["bundle_format_version"] != 3 or manifest["selection"]["resolution"] != "full":
            raise ValueError("Select a full-resolution v3 run bundle")
        if not manifest["components"][component]["included"]:
            raise ValueError(f"Include {component} when downloading the run bundle")
        with bundle.open(f"{component}.csv") as raw:
            for row in csv.DictReader(TextIOWrapper(raw, encoding="utf-8", newline="")):
                yield {
                    "run_id": manifest["run"]["id"],
                    "data_revision": manifest["data_revision"],
                    "generated_at": manifest["generated_at"],
                    **{key: row[key] for key in columns},
                    "advisory": "check reading notes" if row.get("reading_notes", "") != "" else "",
                }
